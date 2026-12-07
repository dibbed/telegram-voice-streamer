"""Streaming reliability watchdog (§A8).

Detects and cleans up:
- Orphan voice calls (in-memory state but no active pytgcalls session)
- Zombie FFmpeg processes (registered but process exited)
- Retained recovery state for disconnected calls
- Helper accounts stuck in cooldown past their cooldown_until

All functions are safe to call from the scheduler or manually.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from sqlalchemy import select

from app.database.engine import async_session
from app.database.models import HelperAccount
from app.services.call_service import _active_calls, _ffmpeg_processes
from app.utils.i18n import t

logger = logging.getLogger(__name__)


async def cleanup_orphan_calls(call_py) -> int:
    """Observe the assigned helper, not a global/bot voice client.

    Unknown probe results are not evidence of disconnection. Preserve the
    persisted playback row and release local resources only for confirmed
    missing calls. Rejoining is a separate recovery operation.
    """
    from app.services.call_service import _transition_owners
    from app.services.helper_pytgcalls_pool import HelperPyTgCallsPool

    cleaned = 0
    for chat_id, snapshot in list(_active_calls.items()):
        if chat_id in _transition_owners:
            continue
        helper_id = snapshot.get("helper_id")
        runtime = HelperPyTgCallsPool.peek_runtime(int(helper_id)) if helper_id is not None else None
        voice = runtime.call_py if runtime is not None else call_py if helper_id is None else None
        if voice is None:
            continue  # no authoritative transport observation
        try:
            active = getattr(voice, "active_calls", None)
            if active is None:
                calls = getattr(getattr(voice, "_binding", None), "calls", None)
                if not callable(calls):
                    continue
                active = await asyncio.wait_for(calls(), timeout=5)
            if chat_id in active:
                continue
        except Exception:
            continue
        if await _retire_orphan(None, chat_id, snapshot):
            cleaned += 1

    return cleaned


from app.services.call_service import _serialize_transition


@_serialize_transition()
async def _retire_orphan(_call_py, chat_id: int, snapshot: dict) -> bool:
    from app.services.call_service import _cancel_prefetch
    from app.services.helper_pool_service import HelperPoolService
    from app.services.seek_tracker import stop_seek_tracker
    from app.services.transcode_pool import _kill_and_reap

    if _active_calls.get(chat_id) is not snapshot:
        return False
    helper_id = snapshot.get("helper_id")
    if helper_id is not None:
        try:
            await HelperPoolService.release_helper_reservation(int(helper_id))
        except Exception:
            return False
    _active_calls.pop(chat_id, None)
    stop_seek_tracker(chat_id)
    _cancel_prefetch(chat_id)
    proc = _ffmpeg_processes.pop(chat_id, None)
    if proc is not None:
        await _kill_and_reap(proc)
    logger.info("Retired orphan call state for chat %s; persisted recovery state retained", chat_id)
    return True


async def cleanup_zombie_ffmpeg() -> int:
    """Kill FFmpeg processes in the registry that have already exited
    but were not reaped.  Returns count cleaned."""
    cleaned = 0
    for chat_id in list(_ffmpeg_processes.keys()):
        proc = _ffmpeg_processes.get(chat_id)
        if proc is None:
            continue
        if proc.returncode is not None:
            _ffmpeg_processes.pop(chat_id, None)
            cleaned += 1
            logger.info("Removed dead FFmpeg process for chat %s (rc=%s)", chat_id, proc.returncode)
        else:
            try:
                os.kill(proc.pid, 0)
            except (ProcessLookupError, OSError):
                _ffmpeg_processes.pop(chat_id, None)
                cleaned += 1
                logger.info("Removed zombie FFmpeg for chat %s (pid gone)", chat_id)
    return cleaned


async def cleanup_stale_playback_states() -> int:
    """Retain recoverable state until explicit stop or deterministic rejection.

    An old timestamp is not evidence that a session was intentionally stopped.
    Keep the historical return contract (number of deleted rows).
    """
    return 0


async def restore_cooled_down_helpers() -> int:
    """Reactivate helpers whose cooldown_until has passed."""
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        async with session.begin():
            stmt = (
                select(HelperAccount)
                .where(
                    HelperAccount.status.in_(("quarantined", "cooldown")),
                    HelperAccount.cooldown_until.isnot(None),
                    HelperAccount.cooldown_until <= now,
                )
            )
            result = await session.execute(stmt)
            helpers = list(result.scalars().all())

            for h in helpers:
                h.status = "active"
                h.cooldown_until = None

    if helpers:
        logger.info("Restored %d helpers from cooldown/quarantine", len(helpers))
    return len(helpers)


async def run_full_watchdog(call_py, bot=None) -> dict[str, int]:
    """Run all watchdog checks.  Called by scheduler."""
    results: dict[str, int] = {}

    results["orphan_calls"] = await cleanup_orphan_calls(call_py)
    results["zombie_ffmpeg"] = await cleanup_zombie_ffmpeg()
    results["stale_states"] = await cleanup_stale_playback_states()
    results["restored_helpers"] = await restore_cooled_down_helpers()

    total = sum(results.values())
    if total > 0:
        logger.info("Watchdog summary: %s", results)
        if bot is not None:
            try:
                from app.services.notification_service import NotificationService
                summary = t("fa", "gc.watchdog_summary",
                            orphans=results["orphan_calls"],
                            zombies=results["zombie_ffmpeg"],
                            stale=results["stale_states"],
                            restored=results["restored_helpers"])
                await NotificationService.send_to_log_channel(bot, summary)
            except Exception:
                logger.debug("Could not send watchdog summary to log channel")

    return results
