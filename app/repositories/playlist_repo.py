from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from weakref import WeakValueDictionary

from sqlalchemy import delete, func, select, text, update

from app.database.engine import async_session
from app.database.models import Playlist, PlaybackState


_local_queue_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()


@asynccontextmanager
async def _queue_write(chat_id: int):
    """Serialize all mutations, including when a PostgreSQL queue has no rows.

    The advisory lock is transaction-scoped and database-local. SQLite is only
    supported for single-process development/testing; its local lock is not
    a distributed coordination mechanism.
    """
    async with async_session() as session:
        if session.get_bind().dialect.name == "postgresql":
            async with session.begin():
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": f"musicbot:playlist:{chat_id}"},
                )
                yield session
        else:
            lock = _local_queue_locks.setdefault(chat_id, asyncio.Lock())
            async with lock, session.begin():
                yield session


async def add_to_queue(
    chat_id: int,
    file_path: str | None = None,
    stream_url: str | None = None,
    title: str | None = None,
    duration: int = 0,
    media_type: str = "audio",
    added_by: int | None = None,
) -> Playlist:
    async with _queue_write(chat_id) as session:
        max_pos_stmt = select(func.coalesce(func.max(Playlist.position), -1)).where(
            Playlist.chat_id == chat_id
        )
        result = await session.execute(max_pos_stmt)
        max_pos = result.scalar_one()
        item = Playlist(
            chat_id=chat_id,
            position=max_pos + 1,
            file_path=file_path,
            stream_url=stream_url,
            title=title,
            duration_seconds=duration,
            media_type=media_type,
            added_by=added_by,
        )
        session.add(item)
        await session.flush()
        await session.refresh(item)
    return item


async def get_queue(chat_id: int) -> list[Playlist]:
    async with async_session() as session:
        stmt = (
            select(Playlist)
            .where(Playlist.chat_id == chat_id)
            .order_by(Playlist.position.asc(), Playlist.id.asc())
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())


async def get_current(chat_id: int) -> Playlist | None:
    async with async_session() as session:
        stmt = (
            select(Playlist)
            .where(Playlist.chat_id == chat_id)
            .order_by(Playlist.position.asc(), Playlist.id.asc())
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def remove_from_queue(chat_id: int, position: int) -> None:
    async with _queue_write(chat_id) as session:
        stmt = delete(Playlist).where(
            Playlist.chat_id == chat_id, Playlist.position == position
        )
        await session.execute(stmt)


async def clear_queue(chat_id: int) -> None:
    async with _queue_write(chat_id) as session:
        await session.execute(delete(Playlist).where(Playlist.chat_id == chat_id))


async def acknowledge_head(chat_id: int, expected_id: int, *, playback: dict | None = None) -> bool:
    """Consume only the exact waiting item observed by the caller.

    A concurrently removed/replaced head must never consume its successor.
    Caller acknowledges after the transport has accepted playback.
    """
    async with _queue_write(chat_id) as session:
        stmt = select(Playlist).where(Playlist.chat_id == chat_id).order_by(
            Playlist.position.asc(), Playlist.id.asc()
        ).limit(1)
        head = (await session.execute(stmt)).scalar_one_or_none()
        if head is None or head.id != expected_id:
            return False
        if playback is not None:
            state = await session.get(PlaybackState, chat_id)
            if state is None:
                session.add(PlaybackState(chat_id=chat_id, **playback))
            else:
                for key, value in playback.items():
                    setattr(state, key, value)
        position = head.position
        await session.delete(head)
        await session.flush()
        await session.execute(update(Playlist).where(
            Playlist.chat_id == chat_id, Playlist.position > position
        ).values(position=Playlist.position - 1))
        return True


async def advance_queue(chat_id: int) -> Playlist | None:
    async with _queue_write(chat_id) as session:
        current_stmt = (
            select(Playlist)
            .where(Playlist.chat_id == chat_id)
            .order_by(Playlist.position.asc(), Playlist.id.asc())
            .limit(1)
        )
        current = (await session.execute(current_stmt)).scalar_one_or_none()
        if current is None:
            return None
        await session.delete(current)
        await session.flush()
        await session.execute(
            update(Playlist)
            .where(Playlist.chat_id == chat_id)
            .values(position=Playlist.position - 1)
        )
        # Read the new head before releasing the transaction lock.
        next_item = (await session.execute(current_stmt)).scalar_one_or_none()
    return next_item


async def get_queue_length(chat_id: int) -> int:
    async with async_session() as session:
        stmt = select(func.count()).select_from(Playlist).where(
            Playlist.chat_id == chat_id
        )
        result = await session.execute(stmt)
        return result.scalar() or 0
