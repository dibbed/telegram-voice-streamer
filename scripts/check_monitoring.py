"""Probe actual local monitoring HTTP endpoints; no Telegram client."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from run_reliability_workload import checked_environment

checked_environment()


async def probe(server):
    port = server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), 5)
        return int(data.split(b" ", 2)[1]), data.split(b"\r\n\r\n", 1)[1]
    finally:
        writer.close()
        await writer.wait_closed()


async def run():
    from redis.asyncio import Redis
    from app.config.settings import settings
    from app.database.engine import engine
    from app.runtime.http_endpoints import OperationalEndpoints
    from app.utils import cache

    guard = SimpleNamespace(lease_lost=False)
    endpoints = OperationalEndpoints(settings, runtime_guard=guard)
    health = await asyncio.start_server(endpoints._handle_health, "127.0.0.1", 0)
    metrics = await asyncio.start_server(endpoints._handle_metrics, "127.0.0.1", 0)
    redis = await cache.get_redis()
    offline = Redis.from_url("redis://127.0.0.1:1/15", socket_timeout=.1, socket_connect_timeout=.1)
    results = {}
    try:
        status, _ = await probe(health)
        assert status == 503
        results["startup_not_ready"] = status
        endpoints.ready = True
        status, body = await probe(health)
        assert status == 200 and json.loads(body)["status"] == "ok"
        results["both_services_ready"] = status
        with patch.object(cache, "_redis", offline):
            status, _ = await probe(health)
            assert status == 503
        results["redis_connection_refused"] = status
        guard.lease_lost = True
        status, _ = await probe(health)
        assert status == 503
        results["lease_lost"] = status
        status, body = await probe(metrics)
        assert status == 200 and b"musicbot_runtime_ready" in body and b"musicbot_queue_ack_pending" in body
        results["metrics"] = status
        results["telegram_connected"] = False
        Path("reports/monitoring.json").write_text(json.dumps(results, indent=2)+"\n")
        print(json.dumps(results, indent=2))
    finally:
        for server in (health, metrics):
            server.close()
            await server.wait_closed()
        await offline.aclose()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
