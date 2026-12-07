"""Regression tests for local lifecycle bugs; all Telegram transports are mocked."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.config.settings import settings


@pytest.fixture
def transcode_paths(tmp_path, monkeypatch):
    from app.services import transcode_pool as pool
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    monkeypatch.setattr(settings, "DOWNLOADS_PATH", str(downloads))
    monkeypatch.setattr(settings, "MEDIA_CACHE_PATH", str(tmp_path / "cache"))
    monkeypatch.setattr(pool, "_pool_sem", None)
    source = downloads / "sample.wav"
    source.write_bytes(b"synthetic test source")
    return pool, source


@pytest.mark.asyncio
async def test_transcode_does_not_publish_partial_file_or_duplicate_writer(transcode_paths, monkeypatch):
    pool, source = transcode_paths
    started, finish = asyncio.Event(), asyncio.Event()
    spawned = []

    async def spawn(*cmd, **kwargs):
        output = Path(cmd[-1])
        spawned.append(output)
        output.write_bytes(b"partial")
        started.set()

        async def wait():
            await finish.wait()
            output.write_bytes(b"complete")
            return 0

        return SimpleNamespace(wait=wait, kill=MagicMock(), returncode=None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    first = asyncio.create_task(pool.pre_transcode(str(source)))
    await asyncio.wait_for(started.wait(), 2)
    second = asyncio.create_task(pool.pre_transcode(str(source)))
    try:
        await asyncio.sleep(0)
        assert not source.with_suffix(".tc.ogg").exists()
        assert not second.done()
        assert len(spawned) == 1
        finish.set()
        result_a, result_b = await asyncio.wait_for(asyncio.gather(first, second), 2)
        assert result_a == result_b
        assert Path(result_a).read_bytes() == b"complete"
        assert len(spawned) == 1
        assert not spawned[0].exists()
    finally:
        finish.set()
        await asyncio.gather(first, second, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_transcode_kills_and_reaps_child(transcode_paths, monkeypatch):
    pool, source = transcode_paths
    started, killed = asyncio.Event(), asyncio.Event()
    output_path = None
    waits = 0

    async def wait():
        nonlocal waits
        waits += 1
        await killed.wait()
        return -9

    async def spawn(*cmd, **kwargs):
        nonlocal output_path
        output_path = Path(cmd[-1])
        output_path.write_bytes(b"partial")
        started.set()
        return SimpleNamespace(wait=wait, kill=killed.set, returncode=None)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(pool.pre_transcode(str(source)))
    await asyncio.wait_for(started.wait(), 2)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    assert killed.is_set()
    assert waits >= 1
    assert not output_path.exists()
    assert not source.with_suffix(".tc.ogg").exists()


@pytest.mark.asyncio
async def test_helper_stop_waits_for_inflight_start(monkeypatch):
    from app.services import helper_pytgcalls_pool as pool
    from weakref import WeakValueDictionary
    monkeypatch.setattr(pool, "_POOL", {})
    monkeypatch.setattr(pool, "_HELPER_START_LOCKS", WeakValueDictionary())
    monkeypatch.setattr(pool, "_POOL_CLOSING", False)
    monkeypatch.setattr(pool, "_PYTGCALLS_AVAILABLE", True)
    started, complete = asyncio.Event(), asyncio.Event()
    client = SimpleNamespace(stop=AsyncMock())
    voice = SimpleNamespace(stop=AsyncMock())

    async def start(helper_id):
        started.set()
        await complete.wait()
        pool._POOL[helper_id] = pool._HelperRuntime(helper_id, client, voice)
        return voice

    monkeypatch.setattr(pool, "_start_helper_runtime", start)
    get_task = asyncio.create_task(pool.HelperPyTgCallsPool.get_for_helper(87))
    await asyncio.wait_for(started.wait(), 2)
    stop_task = asyncio.create_task(pool.HelperPyTgCallsPool.stop_helper(87))
    try:
        await asyncio.sleep(0)
        assert not stop_task.done()
        complete.set()
        await asyncio.wait_for(asyncio.gather(get_task, stop_task), 2)
        assert 87 not in pool._POOL
        client.stop.assert_awaited_once()
        voice.stop.assert_awaited_once()
    finally:
        complete.set()
        await asyncio.gather(get_task, stop_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_cancelled_helper_start_closes_both_resources(monkeypatch):
    from app.services import helper_pytgcalls_pool as pool
    started = asyncio.Event()

    async def start_voice():
        started.set()
        await asyncio.Future()

    client = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
    voice = SimpleNamespace(start=start_voice, stop=AsyncMock())
    monkeypatch.setattr(pool, "PyTgCalls", lambda _client: voice)
    monkeypatch.setattr(pool.HelperPoolService, "get_helper_session", AsyncMock(return_value="dummy-not-a-session"))
    monkeypatch.setattr(pool.HelperPoolService, "_get_helper_row", AsyncMock(return_value=None))
    monkeypatch.setattr(pool.HelperPoolService, "build_client", lambda *_args: client)
    task = asyncio.create_task(pool._start_helper_runtime(88))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    assert 88 not in pool._POOL
    client.stop.assert_awaited_once()
    voice.stop.assert_awaited_once()

@pytest.mark.asyncio
async def test_overlapping_advance_is_coalesced_and_stop_waits():
    from app.services.call_service import _serialize_transition, _transition_owners
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = []

    @_serialize_transition()
    async def advance(_call, chat_id):
        calls.append("advance")
        entered.set()
        await finish.wait()
        return True

    @_serialize_transition(wait=True)
    async def stop(_call, chat_id):
        calls.append("stop")
        return True

    chat = -990100000
    task = asyncio.create_task(advance(None, chat))
    await asyncio.wait_for(entered.wait(), 2)
    stop_task = asyncio.create_task(stop(None, chat))
    try:
        assert await advance(None, chat) is False
        await asyncio.sleep(0)
        assert not stop_task.done()
        finish.set()
        assert await asyncio.wait_for(task, 2)
        assert await asyncio.wait_for(stop_task, 2)
        assert calls == ["advance", "stop"]
        assert chat not in _transition_owners
    finally:
        finish.set()
        await asyncio.gather(task, stop_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_recovery_retries_transient_database_read(monkeypatch):
    from app.services import recovery_service as recovery
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[ConnectionError("offline"), result])
    session.__aenter__.return_value = session
    monkeypatch.setattr(recovery, "async_session", lambda: session)
    monkeypatch.setattr(recovery.asyncio, "sleep", AsyncMock())
    await recovery._run_recovery(None)
    assert session.execute.await_count == 2


@pytest.mark.asyncio
async def test_paused_seek_tracker_does_not_increase_position(monkeypatch):
    from app.services import seek_tracker as tracker
    from app.services.call_service import _active_calls
    chat = -990100001
    monkeypatch.setitem(_active_calls, chat, {"is_paused": True, "position_base_seconds": 37})
    monkeypatch.setattr(tracker, "SEEK_REDIS_INTERVAL", .01)
    recorded = asyncio.Event()

    async def save(chat_id, position):
        assert chat_id == chat
        assert position == 37
        recorded.set()

    monkeypatch.setattr(tracker, "flush_seek_to_redis", save)
    monkeypatch.setattr(tracker, "flush_seek_to_db", AsyncMock())
    await tracker.start_seek_tracker(chat, initial_seek=37)
    task = tracker._seek_tasks[chat]
    try:
        await asyncio.wait_for(recorded.wait(), 2)
    finally:
        tracker.stop_seek_tracker(chat)
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_runtime_requests_shutdown_before_redis_lease_expires(monkeypatch):
    from app.runtime import instance as runtime
    guard = runtime.InstanceRuntimeGuard(settings)
    guard._redis = SimpleNamespace(eval=AsyncMock(side_effect=ConnectionError("offline")))
    loop = asyncio.get_running_loop()
    guard._redis_valid_until = loop.time() + .10
    monkeypatch.setattr(runtime, "_REDIS_LEASE_RENEW_SECONDS", .01)
    monkeypatch.setattr(runtime, "_LEASE_RETRY_SECONDS", .01)
    monkeypatch.setattr(runtime, "_LEASE_IO_TIMEOUT_SECONDS", .01)
    monkeypatch.setattr(runtime, "_LEASE_SHUTDOWN_MARGIN_SECONDS", .04)
    shutdown = MagicMock()
    monkeypatch.setattr(guard, "_request_shutdown", shutdown)
    await asyncio.wait_for(guard._renew_redis_lease(), 1)
    shutdown.assert_called_once_with("redis renewal deadline exceeded")
    assert loop.time() < guard._redis_valid_until
    assert guard._redis.eval.await_count >= 1


@pytest.mark.asyncio
async def test_runtime_requests_shutdown_when_database_lease_is_lost(monkeypatch):
    from app.runtime import instance as runtime
    guard = runtime.InstanceRuntimeGuard(settings)
    guard._redis_valid_until = asyncio.get_running_loop().time() + 90
    monkeypatch.setattr(runtime, "_REDIS_LEASE_RENEW_SECONDS", .001)
    monkeypatch.setattr(guard, "_check_database_lease", AsyncMock(side_effect=ConnectionError("offline")))
    shutdown = MagicMock()
    monkeypatch.setattr(guard, "_request_shutdown", shutdown)
    await asyncio.wait_for(guard._renew_redis_lease(), 1)
    shutdown.assert_called_once_with("database lease check failed")
