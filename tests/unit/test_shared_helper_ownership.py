"""Shared authority tests; no Telegram account or network client is started."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.helper_account_lease import HelperAccountLease, HelperOwnershipUnavailable


@pytest.mark.asyncio
async def test_shared_account_claim_conflicts_and_release(redis_conn, monkeypatch):
    from app.services import helper_account_lease as module

    # Both simulated deployments deliberately point at the same authority.
    # This fixture is isolated fakeredis in Unit CI and real Redis in service CI.
    monkeypatch.setattr(module.Redis, "from_url", lambda *a, **k: redis_conn)
    monkeypatch.setattr(redis_conn, "aclose", AsyncMock())
    first = await HelperAccountLease.acquire("redis://127.0.0.1:6379/15", 990000001)
    assert await redis_conn.ttl(first.key) == -1
    assert await first.verify()
    with pytest.raises(HelperOwnershipUnavailable):
        await HelperAccountLease.acquire("redis://127.0.0.1:6379/15", 990000001)
    other = await HelperAccountLease.acquire("redis://127.0.0.1:6379/15", 990000002)
    await other.close(disconnected=True)
    await first.close(disconnected=False)
    assert await redis_conn.get(first.key) == first.token
    with pytest.raises(HelperOwnershipUnavailable):
        await HelperAccountLease.acquire("redis://127.0.0.1:6379/15", 990000001)
    await redis_conn.delete(first.key)  # test-only: no real account exists
    second = await HelperAccountLease.acquire("redis://127.0.0.1:6379/15", 990000001)
    await first.close(disconnected=True)
    assert await second.verify()
    await second.close(disconnected=True)
    assert not await redis_conn.exists(second.key)


@pytest.mark.asyncio
async def test_helper_claim_is_required_before_voice_start(monkeypatch):
    from app.services import helper_pytgcalls_pool as pool
    from app.config.settings import settings

    monkeypatch.setattr(settings, "HELPER_COORDINATION_REDIS_URL", "redis://127.0.0.1:6379/15")
    monkeypatch.setattr(pool.HelperPoolService, "get_helper_session", AsyncMock(return_value="synthetic"))
    monkeypatch.setattr(pool.HelperPoolService, "_get_helper_row", AsyncMock(return_value=SimpleNamespace(tg_user_id=990000001)))
    client = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
    monkeypatch.setattr(pool.HelperPoolService, "build_client", lambda *_: client)
    monkeypatch.setattr(pool, "PyTgCalls", lambda _: SimpleNamespace(start=AsyncMock()))
    monkeypatch.setattr(HelperAccountLease, "acquire", AsyncMock(side_effect=HelperOwnershipUnavailable("occupied")))
    assert await pool._start_helper_runtime(990000001) is None
    client.start.assert_not_awaited()


@pytest.mark.asyncio
async def test_unverified_account_identity_cannot_claim(monkeypatch):
    from app.services import helper_account_lease as module
    connect = AsyncMock()
    monkeypatch.setattr(module.Redis, "from_url", connect)
    with pytest.raises(HelperOwnershipUnavailable):
        await HelperAccountLease.acquire("redis://127.0.0.1:6379/15", None)
    connect.assert_not_called()

@pytest.mark.asyncio
async def test_repeat_cannot_bypass_pending_ack(monkeypatch):
    from app.services import call_service as cs
    chat = -990100020
    monkeypatch.setattr(cs, "_resolve_call_py", AsyncMock(return_value=object()))
    monkeypatch.setattr(cs, "_active_calls", {chat: {"source": "synthetic", "pending_queue_ack": 12}})
    monkeypatch.setattr(cs, "_repeat_states", {chat: True})
    ack = AsyncMock(return_value=False)
    monkeypatch.setattr(cs, "_acknowledge_started_item", ack)
    resolver = AsyncMock()
    monkeypatch.setattr(cs, "resolve_media_source_for_playback", resolver)
    assert not await cs.CallService.play_next(None, chat)
    ack.assert_awaited_once_with(chat)
    resolver.assert_not_awaited()
