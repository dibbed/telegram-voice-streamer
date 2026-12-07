"""Two real isolated worker processes, backup/restore and killed-worker restart.
No Telegram connection. Run ONLY on the disposable GitHub service profile.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from sqlalchemy.engine import make_url

CHAT = -990300001
SEED = -990300002
BASE_DB = "streamer_test"
COPY_DB = "streamer_test_b"
P = Path(__file__).resolve()
START = time.perf_counter()


def checked(worker=False):
    db = make_url(os.environ["DATABASE_URL"])
    if (os.getenv("RELIABILITY_AUDIT") != "1" or os.getenv("GITHUB_ACTIONS") != "true"
            or db.drivername != "postgresql+asyncpg" or db.host != "127.0.0.1"
            or db.port != 5432 or db.username != "ci" or db.password != "ci-disposable-only"
            or db.database not in ({BASE_DB, COPY_DB} if worker else {BASE_DB})
            or os.environ.get("REDIS_URL") != "redis://127.0.0.1:6379/15"):
        raise SystemExit("Refusing non-disposable CI environment")
    return db


async def worker(root, mode):
    checked(True)
    import psutil
    from app.config.settings import settings
    from app.database.engine import engine
    from app.repositories import playlist_repo as q
    from app.runtime import instance as runtime
    from app.utils.cache import get_redis
    from app.utils.redis_keys import instance_key

    runtime._REDIS_LEASE_TTL_SECONDS = 5
    runtime._REDIS_LEASE_RENEW_SECONDS = 0.5
    runtime._LEASE_SHUTDOWN_MARGIN_SECONDS = 1.5
    runtime._LEASE_IO_TIMEOUT_SECONDS = 0.5
    runtime._LEASE_RETRY_SECONDS = 0.2
    guard = runtime.InstanceRuntimeGuard(settings)
    guard.prepare_directories()
    guard.acquire_file_lock()
    try:
        await guard.acquire_distributed_leases()
        redis = await get_redis()
        assert await redis.ping()
        if mode == "restart":
            existing = await q.get_current(CHAT)
            assert existing and existing.title == "audit-a", "committed queue lost after worker SIGKILL"
            assert await q.acknowledge_head(CHAT, existing.id, playback={
                "source": "synthetic", "media_type": "audio", "title": existing.title,
                "duration_sec": 12, "seek_sec": 3, "is_paused": False,
            })
            assert await q.get_current(CHAT) is None
            from app.database.models import PlaybackState
            from app.database.engine import async_session
            async with async_session() as session:
                state = await session.get(PlaybackState, CHAT)
                assert state.title == "audit-a" and state.seek_sec == 3
        else:
            assert await q.get_current(CHAT) is None
            await q.add_to_queue(CHAT, title=settings.INSTANCE_ID)
        # Both workers use the same logical key; actual namespaces must differ.
        await redis.set(instance_key("audit:worker"), settings.INSTANCE_ID, ex=60)
        info = {
            "instance": settings.INSTANCE_ID, "database": checked(True).database,
            "pid": os.getpid(), "startup_ms": round((time.perf_counter() - START)*1000,3),
            "rss_mib": round(psutil.Process().memory_info().rss / 1048576,3),
            "mode": mode,
        }
        ready = root / "ready.json"
        ready.write_text(json.dumps(info), encoding="utf-8")
        if mode != "restart":
            for _ in range(300):
                if (root / "stop").exists():
                    break
                assert await redis.get(instance_key("audit:worker")) == settings.INSTANCE_ID
                item = await q.get_current(CHAT)
                assert item and item.title == settings.INSTANCE_ID
                await asyncio.sleep(.1)
            else:
                raise RuntimeError("parent did not finish")
        await redis.delete(instance_key("audit:worker"))
    finally:
        await guard.release()
        await engine.dispose()


async def seed():
    from app.database.engine import engine
    from app.repositories import playlist_repo as q
    assert await q.get_current(SEED) is None
    await q.add_to_queue(SEED, title="backup-sentinel")
    await engine.dispose()


def parent():
    db = checked()
    container = os.environ.get("POSTGRES_CONTAINER", "")
    if not re.fullmatch(r"[a-f0-9]{64}", container):
        raise SystemExit("Missing explicit disposable PostgreSQL service container")
    image = subprocess.check_output(
        ["docker", "inspect", "--format", "{{.Config.Image}}", container],
        text=True, timeout=5,
    ).strip()
    assert image == "postgres:16-alpine", "unexpected service image"
    prefix = ["docker", "exec", "-i", container]
    for executable in ("pg_dump", "psql"):
        version = subprocess.check_output(prefix + [executable, "--version"], text=True, timeout=5)
        assert "(PostgreSQL) 16." in version, version
    asyncio.run(seed())
    children = []
    with tempfile.TemporaryDirectory(prefix="streamer-isolated-") as directory:
        root = Path(directory)
        dump = root / "backup.sql"
        # Restore a real dump into a NEW database. Never replace the source.
        with dump.open("wb") as file:
            subprocess.run(prefix + ["pg_dump", "-U", "ci", "-d", BASE_DB, "--no-owner", "--no-acl"],
                           stdout=file, check=True, timeout=60)
        assert dump.stat().st_size > 0
        subprocess.run(prefix + ["psql", "-U", "ci", "-X", "-v", "ON_ERROR_STOP=1", "-d", "postgres", "-c",
                        "CREATE DATABASE streamer_test_b"], check=True, timeout=15)
        with dump.open("rb") as file:
            subprocess.run(prefix + ["psql", "-U", "ci", "-X", "-v", "ON_ERROR_STOP=1", "--single-transaction",
                            "-d", COPY_DB], stdin=file, check=True, timeout=60, stdout=subprocess.DEVNULL)
        restored = subprocess.check_output(prefix + ["psql", "-U", "ci", "-XAt", "-d", COPY_DB, "-c",
                         f"SELECT title FROM playlists WHERE chat_id={SEED}"], timeout=10).decode().strip()
        assert restored == "backup-sentinel", restored

        def spawn(name, database, mode="start"):
            work = root / name
            work.mkdir(exist_ok=True)
            (work / "ready.json").unlink(missing_ok=True)
            (work / "stop").unlink(missing_ok=True)
            child_env = dict(os.environ, INSTANCE_ID=name, INSTANCE_ROOT=str(work / "runtime"),
                             DATABASE_URL=db.set(database=database).render_as_string(hide_password=False))
            # Only known non-secret dummy test credentials are in this env.
            proc = subprocess.Popen([sys.executable, str(P), "worker", str(work), mode],
                                    env=child_env)
            children.append(proc)
            return proc, work

        def ready(proc, work):
            end = time.monotonic() + 15
            while time.monotonic() < end:
                if proc.poll() is not None and not (work / "ready.json").exists():
                    raise RuntimeError(f"worker exited: {proc.returncode}")
                try:
                    return json.loads((work / "ready.json").read_text(encoding="utf-8"))
                except (FileNotFoundError, json.JSONDecodeError):
                    time.sleep(.05)
            raise RuntimeError("worker readiness timeout")

        try:
            a, aw = spawn("audit-a", BASE_DB)
            b, bw = spawn("audit-b", COPY_DB)
            ia, ib = ready(a, aw), ready(b, bw)
            assert a.poll() is None and b.poll() is None
            assert ia["database"] != ib["database"]
            a.kill()
            a.wait(timeout=5)
            assert a.returncode != 0 and b.poll() is None
            # Deliberately shortened 5 s test TTL, not production restart timing.
            time.sleep(5.5)
            restart, rw = spawn("audit-a", BASE_DB, "restart")
            ir = ready(restart, rw)
            assert restart.wait(timeout=10) == 0 and b.poll() is None
            (bw / "stop").touch()
            assert b.wait(timeout=10) == 0
            result = {
                "telegram_connected": False,
                "concurrent_workers": [ia, ib],
                "independent_database_and_redis_namespaces": True,
                "backup_restore_sentinel_verified": True,
                "backup_size_bytes": dump.stat().st_size,
                "killed_worker_queue_survived": True,
                "restart_after_shortened_lease_ttl": ir,
                "confirmed_queue_and_playback_state_atomic": True,
                "surviving_worker_unaffected": True,
                "limitations": "Synthetic processes, not live calls; shortened lease TTL; one real dump/restore into a fresh disposable database."
            }
            Path("reports").mkdir(exist_ok=True)
            Path("reports/isolated-workers.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
            print(json.dumps(result, indent=2))
        finally:
            for proc in children:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(worker(Path(sys.argv[2]), sys.argv[3]))
    else:
        parent()
