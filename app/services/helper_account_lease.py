"""Opt-in cross-deployment voice-helper ownership using one shared Redis authority.

Persistent claims intentionally do not expire. After an abrupt crash, an operator
must verify the old process and account session are stopped before reclaiming.
This favors exclusivity over automatic failover. All cooperating deployments
must share this authority; separate Redis servers cannot coordinate.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import WatchError

logger = logging.getLogger(__name__)
CHECK_INTERVAL = 5
IO_TIMEOUT = 3


class HelperOwnershipUnavailable(RuntimeError):
    """The account is held elsewhere or its authority is unavailable."""


@dataclass
class HelperAccountLease:
    redis: Redis
    key: str
    token: str
    task: asyncio.Task | None = None

    @classmethod
    async def acquire(cls, url: str, user_id: int) -> HelperAccountLease:
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise HelperOwnershipUnavailable("Verified Telegram user ID required")
        client = Redis.from_url(url, decode_responses=True, socket_timeout=IO_TIMEOUT,
                                socket_connect_timeout=IO_TIMEOUT)
        lease = cls(client, f"telegram-voice-streamer:helper-owner:v1:{user_id}", uuid.uuid4().hex)
        try:
            if not await asyncio.wait_for(client.set(lease.key, lease.token, nx=True), IO_TIMEOUT):
                raise HelperOwnershipUnavailable("Helper owned by another voice runtime")
        except BaseException:
            # If SET timed out after being applied, keep the claim rather than
            # guessing whether the remote command completed.
            await client.aclose()
            raise
        return lease

    async def verify(self) -> bool:
        try:
            return await asyncio.wait_for(self.redis.get(self.key), IO_TIMEOUT) == self.token
        except Exception:
            return False

    def start_monitor(self) -> None:
        self.task = asyncio.create_task(self._monitor(), name="shared-helper-ownership")

    async def _monitor(self) -> None:
        while True:
            await asyncio.sleep(CHECK_INTERVAL)
            if not await self.verify():
                # No automatic claim recreation or backend fallback.
                logger.critical("Shared helper ownership uncertain; requesting runtime shutdown")
                os.kill(os.getpid(), signal.SIGTERM)
                return

    async def _release_owned(self) -> None:
        # Atomic compare-and-delete; never delete a successor's claim.
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                await pipe.watch(self.key)
                if await pipe.get(self.key) != self.token:
                    return
                pipe.multi()
                pipe.delete(self.key)
                await pipe.execute()
        except WatchError:
            return

    async def close(self, *, disconnected: bool) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        try:
            if disconnected:
                await asyncio.wait_for(self._release_owned(), IO_TIMEOUT)
            else:
                logger.warning("Helper disconnect uncertain; retaining shared ownership claim")
        except Exception:
            logger.warning("Shared helper claim release unconfirmed; verify ownership before reuse")
        finally:
            await self.redis.aclose()
