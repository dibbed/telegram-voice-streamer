from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field

from app.config.settings import Settings


@dataclass
class OperationalEndpoints:
    config: Settings
    runtime_guard: object | None = None
    ready: bool = False
    _servers: list[asyncio.AbstractServer] = field(default_factory=list)

    async def start(self) -> None:
        try:
            if self.config.HEALTH_PORT:
                self._servers.append(
                    await asyncio.start_server(
                        self._handle_health,
                        self.config.HEALTH_HOST,
                        self.config.HEALTH_PORT,
                        limit=8192,
                    )
                )
            if self.config.METRICS_PORT:
                self._servers.append(
                    await asyncio.start_server(
                        self._handle_metrics,
                        self.config.METRICS_HOST,
                        self.config.METRICS_PORT,
                        limit=8192,
                    )
                )
        except Exception:
            await self.stop()
            raise

    async def stop(self) -> None:
        servers, self._servers = self._servers, []
        for server in servers:
            server.close()
        if servers:
            await asyncio.gather(
                *(server.wait_closed() for server in servers),
                return_exceptions=True,
            )

    @staticmethod
    async def _accept_request(reader: asyncio.StreamReader | None, writer: asyncio.StreamWriter) -> bool:
        # None is used only by direct in-process handler tests.
        if reader is None:
            return True
        try:
            headers = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=3)
            request_line = headers.split(b"\r\n", 1)[0].split()
            if len(headers) <= 8192 and len(request_line) == 3 and request_line[0] == b"GET":
                return True
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            pass
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return False

    async def _handle_health(
        self,
        _reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        if not await self._accept_request(_reader, writer):
            return
        ready = self.ready and not bool(getattr(self.runtime_guard, "lease_lost", False))
        if ready:
            try:
                from app.database.engine import engine
                from app.utils.cache import get_redis
                from sqlalchemy import text

                async def db_ping():
                    async with engine.connect() as conn:
                        await conn.execute(text("SELECT 1"))

                async def redis_ping():
                    redis = await get_redis()
                    if not await redis.ping():
                        raise RuntimeError("Redis unavailable")

                async with asyncio.timeout(2):
                    async with asyncio.TaskGroup() as group:
                        group.create_task(db_ping())
                        group.create_task(redis_ping())
            except Exception:
                ready = False
        payload = json.dumps(
            {"status": "ok" if ready else "not_ready", "instance_id": self.config.INSTANCE_ID},
            separators=(",", ":"),
        ).encode("utf-8")
        await self._write_response(writer, "application/json", payload, status=200 if ready else 503)

    async def _handle_metrics(
        self,
        _reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        if not await self._accept_request(_reader, writer):
            return
        instance_id = self.config.INSTANCE_ID.replace("\\", "\\\\").replace('"', '\\"')
        import psutil
        from app.services.call_service import _active_calls, _ffmpeg_processes
        from app.services.helper_pytgcalls_pool import HelperPyTgCallsPool

        gauges = {
            "musicbot_up": ("Whether this bot instance process is running.", 1),
            "musicbot_runtime_ready": ("Local startup completed and runtime lease not reported lost.",
                int(self.ready and not bool(getattr(self.runtime_guard, "lease_lost", False)))),
            "musicbot_active_calls": ("Number of locally tracked calls.", len(_active_calls)),
            "musicbot_queue_ack_pending": ("Streams accepted but queue acknowledgment still pending.",
                sum(item.get("pending_queue_ack") is not None for item in _active_calls.values())),
            "musicbot_helpers_active": ("Number of pooled helper runtimes.", len(HelperPyTgCallsPool.active_helper_ids())),
            "musicbot_ffmpeg_registered": ("Number of explicitly registered FFmpeg processes.", len(_ffmpeg_processes)),
            "musicbot_process_resident_memory_bytes": ("Current Python process resident memory, excludes children.",
                psutil.Process(os.getpid()).memory_info().rss),
        }
        payload = "".join(
            f"# HELP {name} {description}\n# TYPE {name} gauge\n"
            f'{name}{{instance_id="{instance_id}"}} {value}\n'
            for name, (description, value) in gauges.items()
        ).encode("utf-8")
        await self._write_response(writer, "text/plain; version=0.0.4", payload)

    @staticmethod
    async def _write_response(
        writer: asyncio.StreamWriter,
        content_type: str,
        payload: bytes,
        *,
        status: int = 200,
    ) -> None:
        response = b"HTTP/1.1 200 OK\r\n" if status == 200 else b"HTTP/1.1 503 Service Unavailable\r\n"
        writer.write(
            response
            + f"Content-Type: {content_type}\r\n".encode("ascii")
            + f"Content-Length: {len(payload)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + payload
        )
        try:
            await asyncio.wait_for(writer.drain(), timeout=3)
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=3)
            except (OSError, asyncio.TimeoutError):
                pass
