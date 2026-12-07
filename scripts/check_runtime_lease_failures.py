"""Real disposable-service lease failure probes; intercept shutdown signals."""
import asyncio
import json
from pathlib import Path
import time

from run_reliability_workload import checked_environment

checked_environment()


async def run():
    from redis.asyncio import Redis
    from sqlalchemy import text
    from app.config.settings import settings
    from app.database.engine import engine
    from app.runtime import instance as runtime
    from app.utils.cache import get_redis
    from app.utils.redis_keys import instance_key

    runtime._REDIS_LEASE_RENEW_SECONDS = .10
    runtime._LEASE_RETRY_SECONDS = .10
    runtime._LEASE_IO_TIMEOUT_SECONDS = .25
    redis = await get_redis()
    results = {}
    key = instance_key("runtime:owner")
    if await redis.exists(key):
        raise RuntimeError("Reserved audit lease already exists")

    # Terminate only the connection created by this guard against the
    # explicitly checked disposable database, never an arbitrary process.
    guard = runtime.InstanceRuntimeGuard(settings)
    reasons = []
    guard._request_shutdown = reasons.append
    try:
        await guard.acquire_distributed_leases()
        pid = guard._db_backend_pid
        async with engine.begin() as conn:
            assert (await conn.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})).scalar_one()
        await asyncio.wait_for(guard._redis_renew_task, 5)
        assert reasons == ["database lease check failed"], reasons
        results["postgres_backend_terminated_shutdown_requested"] = True
    finally:
        try:
            await guard._release_redis_lease()
        finally:
            await guard._release_database_lease()

    guard = runtime.InstanceRuntimeGuard(settings)
    reasons = []
    guard._request_shutdown = reasons.append
    try:
        await guard._acquire_redis_lease()
        # Compare-and-delete only our test owner key.
        assert await redis.eval(runtime._RELEASE_LEASE_SCRIPT, 1, key, guard._redis_token) == 1
        await asyncio.wait_for(guard._redis_renew_task, 5)
        assert reasons == ["redis ownership lost"], reasons
        results["real_redis_ownership_removed_shutdown_requested"] = True
    finally:
        await guard._release_redis_lease()

    # Real connection refusal, without taking down the service shared by
    # preceding CI checks. Shortened deadline is explicitly a test profile.
    offline = Redis.from_url("redis://127.0.0.1:1/15", socket_connect_timeout=.05, socket_timeout=.05)
    guard = runtime.InstanceRuntimeGuard(settings)
    guard._redis = offline
    reasons = []
    guard._request_shutdown = reasons.append
    runtime._LEASE_SHUTDOWN_MARGIN_SECONDS = .2
    loop = asyncio.get_running_loop()
    guard._redis_valid_until = loop.time() + .6
    started = time.perf_counter()
    try:
        await asyncio.wait_for(guard._renew_redis_lease(), 3)
        assert reasons == ["redis renewal deadline exceeded"], reasons
        results["redis_connection_refused_shutdown_requested"] = True
        results["shortened_test_deadline_elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
    finally:
        await offline.aclose()
        await engine.dispose()
        await redis.aclose()

    results["telegram_connected"] = False
    results["process_signal_intercepted"] = True
    results["scope"] = "disposable services; tests shutdown decision, not full worker crash or live playback recovery"
    Path("reports").mkdir(exist_ok=True)
    Path("reports/lease-failures.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    asyncio.run(run())
