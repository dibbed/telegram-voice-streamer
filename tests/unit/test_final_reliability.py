"""Offline regression checks for repeat, HTTP and helper shutdown."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_repeat_replays_without_consuming_queue(monkeypatch, fail):
    from app.services import call_service as cs, media_capability_service
    from app.utils import voice_stack

    chat = -990100025
    voice = object()
    source = "https://example.com/audio"
    monkeypatch.setattr(cs, "_active_calls", {chat: {"source": source, "media_type": "audio"}})
    monkeypatch.setattr(cs, "_repeat_states", {chat: True})
    monkeypatch.setattr(cs, "_resolve_call_py", AsyncMock(return_value=voice))
    monkeypatch.setattr(cs, "_acknowledge_started_item", AsyncMock(return_value=True))
    monkeypatch.setattr(media_capability_service, "is_media_feature_allowed", AsyncMock(return_value=True))
    monkeypatch.setattr(cs, "resolve_media_source_for_playback", AsyncMock(return_value=source))
    monkeypatch.setattr(cs, "_reset_playback_speed_state", MagicMock())
    monkeypatch.setattr(cs, "_set_position_anchor", MagicMock())
    stream = object()
    monkeypatch.setattr(voice_stack, "build_audio_stream", MagicMock(return_value=stream))
    change = AsyncMock(side_effect=ConnectionError("offline") if fail else None)
    monkeypatch.setattr(voice_stack, "vc_change_stream", change)
    peek = AsyncMock()
    monkeypatch.setattr(cs.playlist_repo, "get_current", peek)
    assert await cs.CallService.play_next(None, chat) is (not fail)
    change.assert_awaited_once_with(voice, chat, stream)
    peek.assert_not_awaited()


@pytest.mark.asyncio
async def test_real_http_request_read_before_response_close():
    from app.runtime.http_endpoints import OperationalEndpoints
    endpoint = OperationalEndpoints(SimpleNamespace(INSTANCE_ID="offline-test"))
    server = await asyncio.start_server(endpoint._handle_health, "127.0.0.1", 0, limit=8192)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        try:
            writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\n")
            await writer.drain()
            await asyncio.sleep(.01)
            writer.write(b"Connection: close\r\n\r\n")
            await writer.drain()
            raw = await asyncio.wait_for(reader.read(), 5)
            assert raw.startswith(b"HTTP/1.1 503")
            assert b'"status":"not_ready"' in raw
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_shared_claim_requires_verified_voice_and_client_shutdown(fail):
    from app.services import helper_pytgcalls_pool as pool

    class FakeVoice:
        def __init__(self):
            self.active = {-1: object(), -2: object()}
            self.left = []
            self.leave_call = AsyncMock(side_effect=self._leave)

        @property
        async def calls(self):
            return dict(self.active)

        async def _leave(self, chat):
            if fail:
                raise ConnectionError("offline")
            self.left.append(chat)
            self.active.pop(chat)

    voice = FakeVoice()
    client = SimpleNamespace(stop=AsyncMock(), is_connected=False)
    lease = SimpleNamespace(close=AsyncMock())
    runtime = pool._HelperRuntime(1, client, voice, account_lease=lease)
    await pool._stop_runtime(runtime)
    lease.close.assert_awaited_once_with(disconnected=not fail)
    client.stop.assert_awaited_once()
    if not fail:
        assert voice.left == [-1, -2]
        assert not voice.active


@pytest.mark.asyncio
async def test_uncertain_voice_api_does_not_release_claim():
    from app.services import helper_pytgcalls_pool as pool
    lease = SimpleNamespace(close=AsyncMock())
    client = SimpleNamespace(stop=AsyncMock(), is_connected=False)
    await pool._stop_runtime(pool._HelperRuntime(1, client, object(), account_lease=lease))
    lease.close.assert_awaited_once_with(disconnected=False)


@pytest.mark.asyncio
async def test_failed_ownership_verification_does_not_expose_client(monkeypatch):
    from app.services import helper_pytgcalls_pool as pool
    runtime = pool._HelperRuntime(1, object(), object())
    monkeypatch.setattr(pool, "_POOL", {1: runtime})
    monkeypatch.setattr(pool.HelperPyTgCallsPool, "get_for_helper", AsyncMock(return_value=None))
    assert await pool.HelperPyTgCallsPool.get_client_for_helper(1) is None

@pytest.mark.asyncio
async def test_shared_ownership_cannot_fall_back_to_unverified_voice(monkeypatch):
    from app.config.settings import settings
    from app.services.call_service import _resolve_call_py
    from app.services.helper_pytgcalls_pool import HelperPyTgCallsPool

    monkeypatch.setattr(HelperPyTgCallsPool, "get_for_chat", AsyncMock(return_value=None))
    fallback = SimpleNamespace()
    monkeypatch.setattr(settings, "HELPER_COORDINATION_REDIS_URL", "")
    assert await _resolve_call_py(-991, fallback=fallback) is fallback
    monkeypatch.setattr(settings, "HELPER_COORDINATION_REDIS_URL", "redis://127.0.0.1:6379/15")
    assert await _resolve_call_py(-991, fallback=fallback) is None


@pytest.mark.asyncio
async def test_cached_voice_requires_shared_claim_when_enabled(monkeypatch):
    from app.config.settings import settings
    from app.services import helper_pytgcalls_pool as pool
    from weakref import WeakValueDictionary

    monkeypatch.setattr(settings, "HELPER_COORDINATION_REDIS_URL", "redis://127.0.0.1:6379/15")
    monkeypatch.setattr(pool, "_POOL", {1: pool._HelperRuntime(1, object(), object())})
    monkeypatch.setattr(pool, "_HELPER_START_LOCKS", WeakValueDictionary())
    monkeypatch.setattr(pool, "_POOL_CLOSING", False)
    monkeypatch.setattr(pool, "_PYTGCALLS_AVAILABLE", True)
    assert await pool.HelperPyTgCallsPool.get_for_helper(1) is None
