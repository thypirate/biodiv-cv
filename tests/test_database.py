import asyncio
import json
import sqlite3

import pytest
from redis.exceptions import ConnectionError

from app import database, redis_db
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


def test_checklist_search_matches_a_kriolu_name(tmp_path):
    """No bundled dataset has a Kriolu name yet, so use a small test database."""
    path = tmp_path / "seed.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE local_taxa (payload TEXT, dataset_id TEXT, verbatim_name TEXT, "
        "scientific_name TEXT, accepted_name TEXT, family TEXT, vernacular_pt TEXT, "
        "vernacular_kea TEXT, islands TEXT, endemism TEXT, national_status TEXT, "
        "kingdom TEXT, source_section TEXT)"
    )
    payload = {"scientific_name": "Passer iagoensis", "vernacular_kea": "Pardal"}
    connection.execute(
        "INSERT INTO local_taxa (payload, dataset_id, verbatim_name, scientific_name, "
        "vernacular_kea) VALUES (?, ?, ?, ?, ?)",
        (json.dumps(payload), "test", "Passer iagoensis", "Passer iagoensis", "Pardal"),
    )
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()

    async def check():
        db = await open_database(path)
        try:
            total, rows, _ = await database.checklist_page(
                db,
                island=None,
                endemic=None,
                status=None,
                dataset=None,
                kingdom=None,
                query="pardal",
                limit=50,
                offset=0,
            )
        finally:
            await db.close()
        return total, rows

    total, rows = asyncio.run(check())

    assert total == 1
    assert rows[0]["vernacular_kea"] == "Pardal"


def test_measurement_types_aggregates_in_sql(tmp_path):
    path = tmp_path / "seed.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE local_measurements (measurement_type TEXT, measurement_unit TEXT, "
        "dataset_id TEXT)"
    )
    rows = [
        ("nest_count", "nests", "ine-2016"),
        ("nest_count", "nests", "turtle-foundation"),
        ("nest_count", None, "ine-2016"),
        ("species_count", "species", "ine-2016"),
    ]
    connection.executemany("INSERT INTO local_measurements VALUES (?, ?, ?)", rows)
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()

    async def check():
        db = await open_database(path)
        try:
            return await database.measurement_types(db)
        finally:
            await db.close()

    assert asyncio.run(check()) == [
        {
            "measurement_type": "nest_count",
            "count": 3,
            "units": ["nests"],
            "datasets": ["ine-2016", "turtle-foundation"],
        },
        {
            "measurement_type": "species_count",
            "count": 1,
            "units": ["species"],
            "datasets": ["ine-2016"],
        },
    ]


def test_island_checklist_species_matches_whole_island_ids(tmp_path):
    path = tmp_path / "seed.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE local_taxa (scientific_name TEXT, gbif_usage_key INTEGER, "
        "dataset_id TEXT, islands TEXT)"
    )
    connection.executemany(
        "INSERT INTO local_taxa VALUES (?, ?, ?, ?)",
        [
            ("passer iagoensis", 1, "list-a", "sal;boa-vista"),
            ("Passer iagoensis", 1, "list-b", "boa-vista"),
            ("Apus alexandri", 2, "list-a", "sao-vicente"),
            ("Passer iagoensis", 1, "list-c", "boa-vista-north"),
        ],
    )
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()

    async def check():
        db = await open_database(path)
        try:
            return await database.island_checklist_species(db, "boa-vista")
        finally:
            await db.close()

    assert asyncio.run(check()) == [
        {
            "scientific_name": "Passer iagoensis",
            "gbif_usage_key": 1,
            "measurement_count": 0,
            "datasets": ["list-a", "list-b"],
        }
    ]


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
