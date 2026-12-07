"""Long-lived PyTgCalls instances bound to helper Telegram user sessions.

Playback and voice-control operations must use helper user MTProto sessions.
Bot accounts cannot create or join group calls (``BOT_METHOD_INVALID``).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any
from weakref import WeakValueDictionary

from sqlalchemy import select

from app.config.settings import settings
from app.services.helper_account_lease import HelperAccountLease
from app.database.engine import async_session
from app.database.models import HelperChatBinding
from app.services.helper_pool_service import HelperPoolService
from app.utils.diagnostic_logging import safe_exc_name

logger = logging.getLogger(__name__)

_PYTGCALLS_AVAILABLE = False
try:
    from pytgcalls import PyTgCalls  # noqa: F401

    _PYTGCALLS_AVAILABLE = True
except ImportError:
    PyTgCalls = None  # type: ignore[misc, assignment]


@dataclass
class _HelperRuntime:
    """Started helper Pyrogram client and PyTgCalls wrapper."""

    helper_id: int
    client: Any
    call_py: Any
    stream_end_registered: bool = False
    account_lease: HelperAccountLease | None = None


_POOL: dict[int, _HelperRuntime] = {}
_POOL_LOCK = asyncio.Lock()
_HELPER_START_LOCKS: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
_POOL_CLOSING = False
_POOL_SHUTDOWN_LOCK = asyncio.Lock()


def pytgcalls_available() -> bool:
    """Return whether the PyTgCalls package is importable."""
    return _PYTGCALLS_AVAILABLE


def call_py_is_bot_session(call_py: Any | None) -> bool:
    """Return True when *call_py* is bound to a Telegram bot account."""
    if call_py is None:
        return False
    app = getattr(call_py, "_app", None) or getattr(call_py, "client", None)
    if app is None:
        return False
    if getattr(app, "bot_token", None):
        bot_token = getattr(app, "bot_token", None)
        if isinstance(bot_token, str) and bot_token:
            return True
    me = getattr(app, "me", None)
    if me is not None:
        is_bot = getattr(me, "is_bot", None)
        if isinstance(is_bot, bool):
            return is_bot
    return False


async def _lookup_helper_id(chat_id: int) -> int | None:
    """Resolve helper id from in-memory active call state or chat binding."""
    from app.services.call_service import CallService

    active = CallService.get_active_calls().get(chat_id) or {}
    helper_id = active.get("helper_id")
    if helper_id is not None:
        return int(helper_id)

    async with async_session() as session:
        stmt = select(HelperChatBinding.helper_account_id).where(
            HelperChatBinding.chat_id == chat_id
        )
        result = await session.execute(stmt)
        bound = result.scalar_one_or_none()
    return int(bound) if bound is not None else None


def register_stream_end_handler(call_py: Any) -> None:
    """Wire pytgcalls stream-end events to ``CallService.play_next``."""
    if getattr(call_py, "_stream_end_registered", False):
        return

    from app.services import CallService

    async def _on_end(_client: Any, update: Any) -> None:
        chat_id = getattr(update, "chat_id", None)
        if chat_id is None:
            chat_id = getattr(update, "id", None)
        if chat_id is None:
            return
        try:
            active = CallService.get_active_calls().get(chat_id)
            if not active:
                return  # delayed event after stop must not restart a queue
            if active.get("helper_id") is not None:
                runtime = HelperPyTgCallsPool.peek_runtime(int(active["helper_id"]))
                if runtime is None or runtime.call_py is not call_py:
                    return
            # One transition path owns repeat and pending queue acknowledgments.
            await CallService.play_next(None, chat_id)
        except Exception:
            logger.exception("on_stream_end error for chat %s", chat_id)

    try:
        from pytgcalls import filters as fl

        @call_py.on_update(fl.stream_end())
        async def _stream_end_v2(_client: Any, update: Any) -> None:
            await _on_end(_client, update)

        call_py._stream_end_registered = True  # noqa: SLF001
        logger.info("Registered stream_end via fl.stream_end() (py-tgcalls 2.3+)")
        return
    except (ImportError, AttributeError, TypeError):
        pass

    try:
        @call_py.on_stream_end()
        async def _stream_end_v1(_client: Any, update: Any) -> None:
            await _on_end(_client, update)

        call_py._stream_end_registered = True  # noqa: SLF001
        logger.info("Registered stream_end via on_stream_end (pytgcalls v1)")
    except (AttributeError, TypeError):
        logger.warning("Could not register stream_end for helper PyTgCalls")


class HelperPyTgCallsPool:
    """Pool of per-helper PyTgCalls engines used for voice playback."""

    @staticmethod
    async def get_for_chat(
        chat_id: int,
        *,
        helper_id: int | None = None,
    ) -> Any | None:
        """Return a started PyTgCalls instance for *chat_id*'s helper."""
        hid = helper_id if helper_id is not None else await _lookup_helper_id(chat_id)
        if hid is None:
            return None
        return await HelperPyTgCallsPool.get_for_helper(int(hid))

    @staticmethod
    async def get_for_helper(helper_id: int) -> Any | None:
        """Return a started PyTgCalls instance for *helper_id*."""
        if not _PYTGCALLS_AVAILABLE or _POOL_CLOSING:
            return None
        start_lock = _HELPER_START_LOCKS.setdefault(helper_id, asyncio.Lock())
        async with start_lock:
            if _POOL_CLOSING:
                return None
            runtime = _POOL.get(helper_id)
            if runtime is not None:
                if settings.HELPER_COORDINATION_REDIS_URL and runtime.account_lease is None:
                    logger.error("Shared helper ownership required but missing")
                    return None
                if runtime.account_lease is not None and not await runtime.account_lease.verify():
                    logger.error("Shared helper ownership could not be verified")
                    return None
                return runtime.call_py
            return await _start_helper_runtime(helper_id)

    @staticmethod
    async def stop_helper(helper_id: int) -> None:
        """Wait for an in-flight start, then remove and stop that runtime."""
        lock = _HELPER_START_LOCKS.setdefault(helper_id, asyncio.Lock())
        async with lock:
            async with _POOL_LOCK:
                runtime = _POOL.pop(helper_id, None)
            if runtime is not None:
                await _stop_runtime(runtime)

    @staticmethod
    async def stop_all() -> None:
        """Drain pooled and starting helpers without allowing new starts."""
        global _POOL_CLOSING
        async with _POOL_SHUTDOWN_LOCK:
            _POOL_CLOSING = True
            try:
                helper_ids = set(_POOL) | set(_HELPER_START_LOCKS)
                for helper_id in helper_ids:
                    await HelperPyTgCallsPool.stop_helper(helper_id)
            finally:
                _POOL_CLOSING = False

    @staticmethod
    def peek_runtime(helper_id: int) -> _HelperRuntime | None:
        """Observe the current runtime without starting a Telegram client."""
        return _POOL.get(helper_id)

    @staticmethod
    def active_helper_ids() -> list[int]:
        """Return helper ids with a started pooled runtime."""
        return list(_POOL.keys())

    @staticmethod
    async def get_client_for_helper(helper_id: int) -> Any | None:
        """Return the started helper Pyrogram client for *helper_id*."""
        if await HelperPyTgCallsPool.get_for_helper(helper_id) is None:
            return None
        runtime = _POOL.get(helper_id)
        return runtime.client if runtime is not None else None


async def _start_helper_runtime(helper_id: int) -> Any | None:
    """Start a helper Pyrogram client and wrap it with PyTgCalls."""
    if PyTgCalls is None:
        return None

    session_str = await HelperPoolService.get_helper_session(helper_id)
    if session_str is None:
        logger.warning("helper PyTgCalls start failed helper_id=%s reason=no_session", helper_id)
        return None

    helper = await HelperPoolService._get_helper_row(helper_id)
    client = HelperPoolService.build_client(
        f"helper_vc_{helper_id}",
        session_str,
        helper,
    )
    call_py = None
    lease = None
    try:
        if settings.HELPER_COORDINATION_REDIS_URL:
            user_id = getattr(helper, "tg_user_id", None)
            lease = await HelperAccountLease.acquire(settings.HELPER_COORDINATION_REDIS_URL, user_id)
        call_py = PyTgCalls(client)
        await client.start()
        if lease is not None:
            if getattr(getattr(client, "me", None), "id", None) != user_id:
                raise RuntimeError("Helper identity differs from registered account")
            if not await lease.verify():
                raise RuntimeError("Shared helper ownership lost during startup")
            lease.start_monitor()
        await call_py.start()
        register_stream_end_handler(call_py)
        runtime = _HelperRuntime(
            helper_id=helper_id,
            client=client,
            call_py=call_py,
            stream_end_registered=True,
            account_lease=lease,
        )
        async with _POOL_LOCK:
            _POOL[helper_id] = runtime
    except asyncio.CancelledError:
        voice_stopped = await _safe_stop_call_py(call_py)
        disconnected = await _safe_stop_client(client)
        if lease is not None:
            await lease.close(disconnected=voice_stopped and disconnected)
        raise
    except Exception as exc:
        logger.warning(
            "helper PyTgCalls start failed helper_id=%s exc=%s",
            helper_id,
            safe_exc_name(exc),
        )
        voice_stopped = await _safe_stop_call_py(call_py)
        disconnected = await _safe_stop_client(client)
        if lease is not None:
            await lease.close(disconnected=voice_stopped and disconnected)
        return None

    logger.info("helper PyTgCalls started helper_id=%s", helper_id)
    return call_py


async def _stop_runtime(runtime: _HelperRuntime) -> None:
    """Stop a pooled helper runtime."""
    voice_stopped = await _safe_stop_call_py(runtime.call_py)
    disconnected = await _safe_stop_client(runtime.client)
    if runtime.account_lease is not None:
        await runtime.account_lease.close(disconnected=voice_stopped and disconnected)
    logger.info("helper PyTgCalls stopped helper_id=%s", runtime.helper_id)


async def _safe_stop_call_py(call_py: Any) -> bool:
    """Verify shutdown using public voice-stack APIs; retain uncertain claims."""
    if call_py is None:
        return True
    stop = getattr(call_py, "stop", None)
    if callable(stop):
        try:
            result = stop()
            if asyncio.iscoroutine(result):
                await asyncio.wait_for(result, timeout=10)
            return True
        except Exception:
            logger.warning("Helper voice engine stop failed")
            return False

    # PyTgCalls 3.x exposes an async calls property and leave_call, not stop().
    # No private binding calls or closing the group's voice chat are required.
    leave = getattr(call_py, "leave_call", None)
    if not callable(leave):
        return False

    async def drain():
        active = await call_py.calls
        for chat_id in active:
            await leave(chat_id)
        return not bool(await call_py.calls)

    try:
        return await asyncio.wait_for(drain(), timeout=10)
    except Exception:
        logger.warning("Helper voice calls could not be verified stopped")
        return False


async def _safe_stop_client(client: Any) -> bool:
    stop = getattr(client, "stop", None)
    if not callable(stop):
        return False
    try:
        result = stop()
        if asyncio.iscoroutine(result):
            await asyncio.wait_for(result, timeout=10)
        return getattr(client, "is_connected", None) is not True
    except Exception:
        logger.debug("helper Pyrogram client stop failed")
        return getattr(client, "is_connected", None) is False
