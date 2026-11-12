import asyncio
import sqlite3

import pytest
from redis.exceptions import ConnectionError

from app import redis_db
from app.database import open_database


def test_runtime_sqlite_connection_is_read_only():
    async def check():
        connection = await open_database()
        try:
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                await connection.execute("DELETE FROM islands")
        finally:
            await connection.close()

    asyncio.run(check())


def test_redis_is_required_outside_test_mode(monkeypatch):
    class UnavailableRedis:
        async def ping(self):
            raise ConnectionError("unavailable")

        async def aclose(self):
            return None

    monkeypatch.setattr(redis_db.settings, "testing", False)
    monkeypatch.setattr(redis_db, "Redis", lambda **_: UnavailableRedis())

    with pytest.raises(RuntimeError, match="Required Redis is unavailable"):
        asyncio.run(redis_db.init_redis())

    assert redis_db.redis is None
