"""Bounded reliability workload; real local PostgreSQL/Redis and synthetic FFmpeg.

This is NOT a Telegram client, streaming-throughput benchmark, or production SLA.
Requires a fresh disposable migrated database and a dedicated Redis database.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import wave

STARTED = time.perf_counter()


def checked_environment() -> None:
    from sqlalchemy.engine import make_url

    db = make_url(os.environ.get("DATABASE_URL", ""))
    redis = urlsplit(os.environ.get("REDIS_URL", ""))
    if (
        os.environ.get("RELIABILITY_AUDIT") != "1"
        or db.drivername != "postgresql+asyncpg"
        or db.host not in {"127.0.0.1", "localhost"}
        or db.database != "streamer_test"
        or redis.scheme != "redis"
        or redis.hostname not in {"127.0.0.1", "localhost"}
        or redis.path != "/15"
        or os.environ.get("INSTANCE_ID", "") != "reliability-ci"
    ):
        raise SystemExit("Refusing to run: use only the explicit disposable CI database and Redis DB 15.")


def summary(values: list[float]) -> dict:
    ordered = sorted(values)
    if not ordered:
        return {"count": 0}
    return {
        "count": len(ordered),
        "mean_ms": round(statistics.mean(ordered), 3),
        "p50_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[max(0, math.ceil(len(ordered) * .95) - 1)], 3),
        "max_ms": round(ordered[-1], 3),
    }


async def run(chats: int, tracks: int, transcodes: int, media_root: Path, *, started_at: float = STARTED) -> dict:
    import psutil
    from sqlalchemy import text
    from app.config.settings import settings
    from app.database.engine import engine
    from app.repositories import playlist_repo as queue
    from app.services.transcode_pool import pre_transcode
    from app.utils import cache

    settings.DOWNLOADS_PATH = str(media_root)
    settings.MEDIA_CACHE_PATH = str(media_root / "cache")
    process = psutil.Process()
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT 1"))).scalar_one() == 1
    redis = await cache.get_redis()
    assert await redis.ping()
    startup_ms = (time.perf_counter() - started_at) * 1000
    chat_ids = [-990000000 - n for n in range(chats)]
    # Only IDs reserved by this harness; never flush an entire DB.
    for chat_id in chat_ids:
        if await queue.get_queue_length(chat_id):
            raise RuntimeError("Reserved test queue already populated; refusing to mutate it.")
    add_times, advance_times, media_times = [], [], []
    observed_rss = []
    observed_cpu = []
    observed_children = []
    done = asyncio.Event()
    tracked_children = {}
    process.cpu_percent(None)
    initial_cpu = process.cpu_times()

    async def sample():
        while not done.is_set():
            try:
                children = process.children(recursive=True)
                observed_children.append(len(children))
                rss = process.memory_info().rss
                cpu = process.cpu_percent(None)
                for child in children:
                    try:
                        key = (child.pid, child.create_time())
                        tracked = tracked_children.setdefault(key, child)
                        rss += child.memory_info().rss
                        cpu += tracked.cpu_percent(None)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                observed_rss.append(rss)
                observed_cpu.append(cpu)
            except psutil.Error:
                pass
            await asyncio.sleep(.05)

    async def add(chat_id, n):
        started = time.perf_counter()
        await queue.add_to_queue(chat_id, title=f"synthetic-{n}", file_path=str(media_root / "sample.wav"))
        add_times.append((time.perf_counter() - started) * 1000)

    async def drain(chat_id):
        rows = await queue.get_queue(chat_id)
        assert len(rows) == tracks, (chat_id, len(rows), tracks)
        assert [row.position for row in rows] == list(range(tracks))
        assert len({row.title for row in rows}) == tracks
        # Simulated playback: no Telegram API or media transport.
        expected = [row.id for row in rows[1:]]
        actual = []
        for _ in range(tracks):
            started = time.perf_counter()
            next_item = await queue.advance_queue(chat_id)
            advance_times.append((time.perf_counter() - started) * 1000)
            if next_item is not None:
                actual.append(next_item.id)
            await asyncio.sleep(.001)
        assert actual == expected
        assert await queue.get_queue_length(chat_id) == 0

    async def transcode(n):
        src = media_root / f"synthetic-{n}.wav"
        with wave.open(str(src), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            # Finite, local generated audio. No source download or Telegram.
            w.writeframes(b"\x00\x00" * 48000 * 2)
        started = time.perf_counter()
        output = await pre_transcode(str(src))
        media_times.append((time.perf_counter() - started) * 1000)
        assert output != str(src) and Path(output).stat().st_size > 0
        # Prove a readable Opus artifact, not only a file extension.
        probe = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
            "stream=codec_name", "-of", "csv=p=0", output,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(probe.communicate(), 10)
        assert probe.returncode == 0 and stdout.strip() == b"opus"

    sampler = asyncio.create_task(sample())
    clock = time.perf_counter()
    try:
        # Exercise the repository directly, WITHOUT a Redis lock masking an
        # empty-queue race. Independent database sessions contend per chat.
        # Batches bound total pending database tasks.
        jobs = [(chat, n) for chat in chat_ids for n in range(tracks)]
        for i in range(0, len(jobs), 32):
            await asyncio.gather(*(add(chat, n) for chat, n in jobs[i:i + 32]))
        await asyncio.gather(
            *(drain(chat) for chat in chat_ids),
            *(transcode(n) for n in range(transcodes)),
        )

        key = "reliability:audit:contention"
        tokens = await asyncio.gather(*(cache.acquire_lock(key, ttl_ms=5000) for _ in range(24)))
        owners = [token for token in tokens if token is not None]
        assert len(owners) == 1
        assert await cache.release_lock(key, owners[0])

        # Verify rollback releases a held PostgreSQL transaction lock on cancel.
        entered = asyncio.Event()

        async def hold():
            async with queue._queue_write(chat_ids[0]):
                entered.set()
                await asyncio.Future()

        holder = asyncio.create_task(hold())
        await asyncio.wait_for(entered.wait(), 5)
        holder.cancel()
        try:
            await holder
        except asyncio.CancelledError:
            pass
        await asyncio.wait_for(queue.add_to_queue(chat_ids[0], title="post-cancellation"), 5)
        await queue.clear_queue(chat_ids[0])
    finally:
        done.set()
        await sampler
        for chat in chat_ids:
            await queue.clear_queue(chat)
        await engine.dispose()
        await redis.aclose()

    elapsed = time.perf_counter() - clock
    final_cpu = process.cpu_times()
    return {
        "scenario": "simulated playback queue + real disposable PostgreSQL/Redis + real synthetic FFmpeg",
        "telegram_connected": False,
        "instance": os.environ["INSTANCE_ID"],
        "platform": platform.platform(),
        "logical_cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "chat_count": chats,
        "tracks_per_chat": tracks,
        "synthetic_transcodes": transcodes,
        "startup_to_db_and_redis_ready_ms": round(startup_ms, 3),
        "elapsed_seconds": round(elapsed, 3),
        "queue_append": summary(add_times),
        "queue_advance": summary(advance_times),
        "synthetic_ffmpeg_transcode": summary(media_times),
        "sample_interval_ms": 50,
        "peak_instance_process_tree_rss_mib": round(max(observed_rss, default=0) / 1048576, 3),
        "peak_sampled_process_tree_cpu_percent": round(max(observed_cpu, default=0), 2),
        "python_process_cpu_seconds": round(final_cpu.user + final_cpu.system - initial_cpu.user - initial_cpu.system, 3),
        "peak_observed_child_count": max(observed_children, default=0),
        "remaining_child_count": len(process.children(recursive=True)),
        "invariants": {
            "unique_positions_and_titles": True,
            "ordered_drains_without_loss": True,
            "redis_single_owner": True,
            "postgres_cancel_releases_transaction_lock": True,
            "synthetic_opus_valid": True,
        },
        "limitations": "One process plus child processes; sampled RSS/CPU exclude PostgreSQL and Redis service containers. Startup measures imports and service readiness, not bot login. No real playback or co-located multi-instance capacity claim.",
    }


async def repeated(chats: int, tracks: int, transcodes: int, rounds: int, root: Path) -> dict:
    import gc
    import psutil
    process = psutil.Process()
    results, rss = [], []
    for index in range(rounds):
        media = root / str(index)
        media.mkdir()
        result = await run(chats, tracks, transcodes, media, started_at=time.perf_counter())
        assert result["remaining_child_count"] == 0
        results.append(result)
        gc.collect()
        rss.append(round(process.memory_info().rss / 1048576, 3))
    return {
        "scenario": "repeated synthetic workload in one Python process",
        "telegram_connected": False,
        "rounds": results,
        "post_gc_rss_mib": rss,
        "rss_delta_first_to_last_mib": round(rss[-1] - rss[0], 3),
        "limitations": "Short bounded repeated workload; each readiness time measures a warm round, not process startup. Not a long-duration leak test or live streaming soak.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chats", type=int, default=8, choices=range(1, 17))
    parser.add_argument("--tracks", type=int, default=12, choices=range(2, 25))
    parser.add_argument("--transcodes", type=int, default=8, choices=range(1, 17))
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    checked_environment()
    with tempfile.TemporaryDirectory(prefix="streamer-audit-") as directory:
        if args.rounds == 1:
            result = asyncio.run(run(args.chats, args.tracks, args.transcodes, Path(directory)))
            assert result["remaining_child_count"] == 0
        else:
            result = asyncio.run(repeated(args.chats, args.tracks, args.transcodes, args.rounds, Path(directory)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
