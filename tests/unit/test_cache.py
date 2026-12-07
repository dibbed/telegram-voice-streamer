from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.utils.cache import acquire_lock, release_lock


@pytest.mark.asyncio
class TestCache:
    async def test_distributed_lock_acquire_release(self, redis_conn):
        token = await acquire_lock("test_lock_key", ttl_ms=5000)
        assert token is not None

        second = await acquire_lock("test_lock_key", ttl_ms=5000)
        assert second is None

        released = await release_lock("test_lock_key", token)
        assert released is True

        token2 = await acquire_lock("test_lock_key", ttl_ms=5000)
        assert token2 is not None
        await release_lock("test_lock_key", token2)

    async def test_concurrent_lock_ownership_and_stale_release(self, redis_conn):
        import asyncio
        from app.utils.redis_keys import lock_key

        key = "test:contended-lock"
        tokens = await asyncio.gather(*(acquire_lock(key, ttl_ms=5000) for _ in range(24)))
        owners = [token for token in tokens if token is not None]
        assert len(owners) == 1
        old = owners[0]
        assert await release_lock(key, old)
        new = await acquire_lock(key, ttl_ms=5000)
        assert new and new != old
        assert not await release_lock(key, old)
        assert await redis_conn.get(lock_key(key)) == new
        assert await release_lock(key, new)

    async def test_expired_lock_cannot_delete_replacement(self, redis_conn):
        import asyncio
        from app.utils.redis_keys import lock_key

        key = "test:expired-lock"
        old = await acquire_lock(key, ttl_ms=50)
        assert old
        for _ in range(100):
            if await redis_conn.get(lock_key(key)) is None:
                break
            await asyncio.sleep(0.02)
        else:
            pytest.fail("Lock did not expire")
        replacement = await acquire_lock(key, ttl_ms=5000)
        assert replacement and replacement != old
        assert not await release_lock(key, old)
        assert await redis_conn.get(lock_key(key)) == replacement
        assert await release_lock(key, replacement)

    async def test_cache_set_get(self, redis_conn):
        await redis_conn.set("test:key", "hello", ex=60)
        val = await redis_conn.get("test:key")
        assert val == "hello"

        await redis_conn.delete("test:key")
        val = await redis_conn.get("test:key")
        assert val is None

    async def test_release_lock_never_falls_back_to_get_then_delete(self):
        redis_client = SimpleNamespace(
            eval=AsyncMock(side_effect=NotImplementedError),
            get=AsyncMock(return_value="owner-token"),
            delete=AsyncMock(return_value=1),
        )
        with patch(
            "app.utils.cache.get_redis",
            AsyncMock(return_value=redis_client),
        ):
            released = await release_lock("ownership-safe", "owner-token")

        assert released is False
        redis_client.get.assert_not_awaited()
        redis_client.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_advisory_lock_tokens_cannot_release_new_owner_or_wrong_key(monkeypatch):
    from app.utils import cache
    import sys

    def connection():
        return SimpleNamespace(
            execute=AsyncMock(return_value=SimpleNamespace(scalar=lambda: True)),
            commit=AsyncMock(),
            close=AsyncMock(),
            invalidate=AsyncMock(),
        )

    first, second = connection(), connection()
    engine = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"),
        connect=AsyncMock(side_effect=[first, second]),
    )
    monkeypatch.setattr(sys.modules["app.database.engine"], "engine", engine)
    monkeypatch.setattr(cache, "_pg_advisory_connections", {})

    old_token = await cache._pg_advisory_acquire("same-key")
    assert old_token is not None
    assert await cache.release_lock("same-key", old_token)
    new_token = await cache._pg_advisory_acquire("same-key")
    assert new_token is not None and new_token != old_token
    assert not await cache.release_lock("same-key", old_token)
    assert not await cache.release_lock("other-key", new_token)
    second.close.assert_not_awaited()
    assert await cache.release_lock("same-key", new_token)
    second.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_advisory_lock_invalidates_connection_if_unlock_fails(monkeypatch):
    from app.utils import cache
    import sys

    conn = SimpleNamespace(
        execute=AsyncMock(side_effect=[SimpleNamespace(scalar=lambda: True), OSError("db lost")]),
        commit=AsyncMock(),
        close=AsyncMock(),
        invalidate=AsyncMock(),
    )
    engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"),
                             connect=AsyncMock(return_value=conn))
    monkeypatch.setattr(sys.modules["app.database.engine"], "engine", engine)
    monkeypatch.setattr(cache, "_pg_advisory_connections", {})
    token = await cache._pg_advisory_acquire("unlock-error")
    assert token is not None
    assert not await cache.release_lock("unlock-error", token)
    conn.invalidate.assert_awaited_once()
    conn.close.assert_awaited_once()
    assert not await cache.release_lock("unlock-error", token)


@pytest.mark.asyncio
async def test_advisory_lock_namespaces_are_distinct(monkeypatch):
    from app.utils import cache
    from app.config.settings import settings
    import sys

    conn = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar=lambda: True)),
        commit=AsyncMock(),
        close=AsyncMock(),
        invalidate=AsyncMock(),
    )
    engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"),
                             connect=AsyncMock(return_value=conn))
    monkeypatch.setattr(sys.modules["app.database.engine"], "engine", engine)
    monkeypatch.setattr(cache, "_pg_advisory_connections", {})
    ids = []
    for namespace in ("musicbot:instance-a:", "musicbot:instance-b:"):
        monkeypatch.setattr(settings, "REDIS_NAMESPACE", namespace)
        token = await cache._pg_advisory_acquire("raw-key")
        assert token is not None
        ids.append(conn.execute.await_args.args[1]["id"])
        assert await cache.release_lock("raw-key", token)
    assert ids[0] != ids[1]

@pytest.mark.asyncio
async def test_redis_outage_does_not_switch_lock_authority(monkeypatch):
    from app.config.settings import settings
    from app.utils import cache

    monkeypatch.setattr(settings, "DISTRIBUTED_LOCK_BACKEND", "redis", raising=False)
    redis_client = SimpleNamespace(set=AsyncMock(side_effect=OSError("redis down")))
    with (
        patch.object(cache, "get_redis", AsyncMock(return_value=redis_client)),
        patch.object(cache, "_pg_advisory_acquire", AsyncMock(return_value="pgadv:unsafe")) as pg,
    ):
        assert await cache.acquire_lock("credit:unsafe") is None
    pg.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_postgres_backend_never_uses_redis(monkeypatch):
    from app.config.settings import settings
    from app.utils import cache

    monkeypatch.setattr(settings, "DISTRIBUTED_LOCK_BACKEND", "postgresql", raising=False)
    with (
        patch.object(cache, "get_redis", AsyncMock()) as redis_client,
        patch.object(cache, "_pg_advisory_acquire", AsyncMock(return_value="pgadv:unique")) as pg,
    ):
        assert await cache.acquire_lock("credit:safe") == "pgadv:unique"
    pg.assert_awaited_once_with("credit:safe")
    redis_client.assert_not_awaited()
