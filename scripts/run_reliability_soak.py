"""Explicit, bounded synthetic soak against disposable loopback services only.

No Telegram client. Run in a disposable Linux VM with a migrated streamer_test
database and a dedicated Redis DB 15. Output is incremental JSONL, not a claim
of completion until the final record is written.
"""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
from pathlib import Path
import tempfile
import time

from run_reliability_workload import checked_environment, run


async def soak(args):
    import psutil
    process = psutil.Process()
    started = time.monotonic()
    count = 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as log:
        def record(value):
            log.write(json.dumps(value) + "\n")
            log.flush()

        record({"type": "start", "seconds_requested": args.seconds, "telegram_connected": False})
        while time.monotonic() - started < args.seconds:
            with tempfile.TemporaryDirectory(prefix="streamer-soak-") as directory:
                result = await run(4, 8, 4, Path(directory), started_at=time.perf_counter())
            gc.collect()
            count += 1
            assert result["remaining_child_count"] == 0
            record({
                "type": "round", "round": count,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "rss_after_gc_mib": round(process.memory_info().rss / 1048576, 3),
                "result": result,
            })
            remaining = args.seconds - (time.monotonic() - started)
            if remaining > 0:
                await asyncio.sleep(min(args.interval, remaining))
        record({"type": "completed", "rounds": count, "elapsed_seconds": round(time.monotonic() - started, 3)})
        print(f"Completed {count} synthetic rounds; evidence: {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 10 <= args.seconds <= 259200:
        parser.error("--seconds must be between 10 and 259200")
    if not 1 <= args.interval <= 300:
        parser.error("--interval must be between 1 and 300 seconds")
    checked_environment()
    asyncio.run(soak(args))


if __name__ == "__main__":
    main()
