from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import aiosqlite

from app.config import settings

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = 1


def database_path() -> Path:
    path = settings.sqlite_path
    if path.is_absolute():
        return path
    candidate = ROOT / path
    if candidate.is_file():
        return candidate
    packaged = ROOT / "db" / path.name
    return packaged if packaged.is_file() else candidate


async def open_database(path: Path | None = None) -> aiosqlite.Connection:
    path = path or database_path()
    if not path.is_file():
        raise RuntimeError(f"SQLite data file not found: {path}")

    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    connection = await aiosqlite.connect(uri, uri=True)
    connection.row_factory = aiosqlite.Row
    await connection.create_function(
        "casefold",
        1,
        lambda value: value.casefold() if value is not None else "",
        deterministic=True,
    )
    await connection.execute("PRAGMA query_only = ON")
    async with connection.execute("PRAGMA user_version") as cursor:
        row = await cursor.fetchone()
    version = row[0] if row else None
    if version != SCHEMA_VERSION:
        await connection.close()
        raise RuntimeError(
            f"Unsupported SQLite schema version {version}; expected {SCHEMA_VERSION}"
        )
    return connection


def _payload(row: aiosqlite.Row) -> dict:
    return json.loads(row["payload"])


async def _payloads(
    connection: aiosqlite.Connection, sql: str, params: tuple = ()
) -> list[dict]:
    async with connection.execute(sql, params) as cursor:
        return [_payload(row) for row in await cursor.fetchall()]


async def islands(connection: aiosqlite.Connection) -> list[dict]:
    return await _payloads(connection, "SELECT payload FROM islands ORDER BY rowid")


async def island(connection: aiosqlite.Connection, island_id: str) -> dict | None:
    async with connection.execute(
        "SELECT payload FROM islands WHERE id = ?", (island_id,)
    ) as cursor:
        row = await cursor.fetchone()
    return _payload(row) if row else None


async def beaches(connection: aiosqlite.Connection) -> list[dict]:
    return await _payloads(
        connection, "SELECT payload FROM sites WHERE kind = 'beach' ORDER BY rowid"
    )


async def beach(connection: aiosqlite.Connection, beach_id: str) -> dict | None:
    async with connection.execute(
        "SELECT payload FROM sites WHERE kind = 'beach' AND id = ?", (beach_id,)
    ) as cursor:
        row = await cursor.fetchone()
    return _payload(row) if row else None


async def beach_sources(connection: aiosqlite.Connection) -> dict[str, dict[str, str]]:
    async with connection.execute(
        "SELECT id, name, url FROM beach_sources ORDER BY id"
    ) as cursor:
        rows = await cursor.fetchall()
    return {row["id"]: {"name": row["name"], "url": row["url"]} for row in rows}


async def protected_areas(connection: aiosqlite.Connection) -> list[dict]:
    return await _payloads(
        connection,
        "SELECT payload FROM sites WHERE kind = 'protected_area' ORDER BY rowid",
    )


async def local_datasets(connection: aiosqlite.Connection) -> list[dict]:
    return await _payloads(
        connection, "SELECT payload FROM local_datasets ORDER BY rowid"
    )


async def local_dataset(connection: aiosqlite.Connection, dataset_id: str) -> dict | None:
    async with connection.execute(
        "SELECT payload FROM local_datasets WHERE dataset_id = ?", (dataset_id,)
    ) as cursor:
        row = await cursor.fetchone()
    return _payload(row) if row else None


async def local_retrieved_at(
    connection: aiosqlite.Connection, dataset_ids: list[str] | None = None
) -> str | None:
    if dataset_ids:
        placeholders = ",".join("?" for _ in dataset_ids)
        sql = (
            "SELECT MAX(retrieved_at) FROM local_datasets "
            f"WHERE dataset_id IN ({placeholders}) AND retrieved_at IS NOT NULL"
        )
        async with connection.execute(sql, tuple(dataset_ids)) as cursor:
            row = await cursor.fetchone()
        if row and row[0]:
            return row[0]
    async with connection.execute(
        "SELECT MAX(retrieved_at) FROM local_datasets WHERE retrieved_at IS NOT NULL"
    ) as cursor:
        row = await cursor.fetchone()
    return row[0] if row else None


def _taxa_clauses(
    *,
    island: str | None,
    endemic: bool | None,
    endemism: str | None,
    establishment_means: str | None,
    status: str | None,
    dataset: str | None,
    kingdom: str | None,
    query: str | None,
) -> tuple[list[str], list[object]]:
    clauses: list[str] = []
    params: list[object] = []
    if island:
        clauses.append("instr(';' || COALESCE(islands, '') || ';', ?) > 0")
        params.append(f";{island};")
    if endemic is not None:
        operator = "<>" if endemic else "="
        clauses.append(f"trim(COALESCE(endemism, '')) {operator} ''")
    if endemism:
        clauses.append("casefold(trim(COALESCE(endemism, ''))) = ?")
        params.append(endemism.casefold())
    if establishment_means:
        clauses.append("casefold(trim(COALESCE(establishment_means, ''))) = ?")
        params.append(establishment_means.casefold())
    if status:
        clauses.append("upper(COALESCE(national_status, '')) = upper(?)")
        params.append(status)
    if dataset:
        clauses.append("dataset_id = ?")
        params.append(dataset)
    if kingdom:
        clauses.append("casefold(COALESCE(kingdom, '')) = ?")
        params.append(kingdom.casefold())
    if query:
        clauses.append(
            "instr(casefold(COALESCE(verbatim_name, '') || ' ' || "
            "COALESCE(scientific_name, '') || ' ' || COALESCE(accepted_name, '') || ' ' || "
            "COALESCE(family, '') || ' ' || COALESCE(vernacular_pt, '') || ' ' || "
            "COALESCE(vernacular_kea, '') || ' ' || COALESCE(source_section, '')), ?) > 0"
        )
        params.append(query.casefold())
    return clauses, params


async def checklist_page(
    connection: aiosqlite.Connection,
    *,
    island: str | None,
    endemic: bool | None,
    status: str | None,
    dataset: str | None,
    kingdom: str | None,
    query: str | None,
    limit: int,
    offset: int,
    endemism: str | None = None,
    establishment_means: str | None = None,
) -> tuple[int, list[dict], list[str]]:
    clauses, params = _taxa_clauses(
        island=island,
        endemic=endemic,
        endemism=endemism,
        establishment_means=establishment_means,
        status=status,
        dataset=dataset,
        kingdom=kingdom,
        query=query,
    )

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    bound = tuple(params)
    async with connection.execute(f"SELECT COUNT(*) FROM local_taxa{where}", bound) as cursor:
        row = await cursor.fetchone()
        total = row[0] if row else 0
    async with connection.execute(
        f"SELECT payload FROM local_taxa{where} ORDER BY rowid LIMIT ? OFFSET ?",
        (*bound, limit, offset),
    ) as cursor:
        rows = [_payload(row) for row in await cursor.fetchall()]
    async with connection.execute(
        f"SELECT DISTINCT dataset_id FROM local_taxa{where} ORDER BY dataset_id", bound
    ) as cursor:
        sources = [row[0] for row in await cursor.fetchall()]
    return total, rows, sources


async def all_taxa(
    connection: aiosqlite.Connection, *, endemic: bool | None = None
) -> list[dict]:
    where = " WHERE trim(COALESCE(endemism, '')) <> ''" if endemic else ""
    return await _payloads(
        connection, f"SELECT payload FROM local_taxa{where} ORDER BY rowid"
    )


async def checklist_status_rows(connection: aiosqlite.Connection) -> list[dict]:
    return await _payloads(
        connection,
        "SELECT payload FROM local_taxa WHERE national_status IS NOT NULL ORDER BY rowid",
    )


async def measurement_page(
    connection: aiosqlite.Connection,
    *,
    island: str | None,
    species: str | None,
    type_: str | None,
    year: str | None,
    dataset: str | None,
    include_totals: bool,
    limit: int,
    offset: int,
) -> tuple[int, list[dict], list[str]]:
    clauses: list[str] = []
    params: list[object] = []
    if island:
        clauses.append("island_id = ?")
        params.append(island)
    if species:
        clauses.append("casefold(COALESCE(scientific_name, '')) = ?")
        params.append(species.casefold())
    if type_:
        clauses.append("measurement_type = ?")
        params.append(type_)
    if year:
        clauses.append("substr(COALESCE(event_date, ''), 1, ?) = ?")
        params.extend((len(year), year))
    if dataset:
        clauses.append("dataset_id = ?")
        params.append(dataset)
    if not include_totals:
        clauses.append("is_total = 0")

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    bound = tuple(params)
    async with connection.execute(
        f"SELECT COUNT(*) FROM local_measurements{where}", bound
    ) as cursor:
        row = await cursor.fetchone()
        total = row[0] if row else 0
    async with connection.execute(
        f"SELECT payload FROM local_measurements{where} ORDER BY rowid LIMIT ? OFFSET ?",
        (*bound, limit, offset),
    ) as cursor:
        rows = [_payload(row) for row in await cursor.fetchall()]
    async with connection.execute(
        f"SELECT DISTINCT dataset_id FROM local_measurements{where} ORDER BY dataset_id",
        bound,
    ) as cursor:
        sources = [row[0] for row in await cursor.fetchall()]
    return total, rows, sources


async def all_measurements(connection: aiosqlite.Connection) -> list[dict]:
    """Every bundled measurement, for the analytics aggregates."""
    return await _payloads(
        connection, "SELECT payload FROM local_measurements ORDER BY rowid"
    )


async def measurement_types(connection: aiosqlite.Connection) -> list[dict]:
    """Counts per measurement type, with the units and datasets each one uses."""
    async with connection.execute(
        "SELECT measurement_type, COUNT(*) AS count, "
        "GROUP_CONCAT(DISTINCT measurement_unit) AS units, "
        "GROUP_CONCAT(DISTINCT dataset_id) AS datasets "
        "FROM local_measurements "
        "GROUP BY measurement_type ORDER BY count DESC, measurement_type"
    ) as cursor:
        rows = await cursor.fetchall()
    return [
        {
            "measurement_type": row["measurement_type"],
            "count": row["count"],
            "units": sorted(u for u in (row["units"] or "").split(",") if u),
            "datasets": sorted(d for d in (row["datasets"] or "").split(",") if d),
        }
        for row in rows
    ]


async def measurement(connection: aiosqlite.Connection, measurement_id: str) -> dict | None:
    async with connection.execute(
        "SELECT payload FROM local_measurements WHERE measurement_id = ?", (measurement_id,)
    ) as cursor:
        row = await cursor.fetchone()
    return _payload(row) if row else None


async def local_source_counts(
    connection: aiosqlite.Connection, dataset_id: str | None = None
) -> tuple[dict[str, int], dict[str, int]]:
    where = " WHERE dataset_id = ?" if dataset_id else ""
    params = (dataset_id,) if dataset_id else ()
    async with connection.execute(
        f"SELECT dataset_id, COUNT(*) FROM local_taxa{where} GROUP BY dataset_id", params
    ) as cursor:
        taxa = {row[0]: row[1] for row in await cursor.fetchall()}
    async with connection.execute(
        f"SELECT dataset_id, COUNT(*) FROM local_measurements{where} GROUP BY dataset_id",
        params,
    ) as cursor:
        measurements = {row[0]: row[1] for row in await cursor.fetchall()}
    return taxa, measurements


async def place_species(
    connection: aiosqlite.Connection,
    *,
    island_id: str | None = None,
    location_id: str | None = None,
) -> list[dict]:
    """Species named in bundled measurements for an island or a protected area.

    Membership comes from the measurement's own ``island_id`` or ``location_id``,
    never from a bounding box.
    """
    clauses = ["scientific_name IS NOT NULL"]
    params: list[object] = []
    if island_id:
        clauses.append("island_id = ?")
        params.append(island_id)
    if location_id:
        clauses.append("location_id = ?")
        params.append(location_id)
    sql = (
        "SELECT MIN(scientific_name) AS scientific_name, "
        "MIN(gbif_usage_key) AS gbif_usage_key, COUNT(*) AS measurement_count, "
        "GROUP_CONCAT(DISTINCT dataset_id) AS datasets "
        "FROM local_measurements WHERE "
        + " AND ".join(clauses)
        + " GROUP BY casefold(scientific_name) "
        "ORDER BY measurement_count DESC, scientific_name"
    )
    async with connection.execute(sql, tuple(params)) as cursor:
        rows = await cursor.fetchall()
    return [
        {
            "scientific_name": row["scientific_name"],
            "gbif_usage_key": row["gbif_usage_key"],
            "measurement_count": row["measurement_count"],
            "datasets": sorted(d for d in (row["datasets"] or "").split(",") if d),
        }
        for row in rows
    ]


async def island_checklist_species(
    connection: aiosqlite.Connection, island_id: str
) -> list[dict]:
    """Taxa a bundled checklist states for one island, grouped by name."""
    async with connection.execute(
        "SELECT MIN(scientific_name) AS scientific_name, "
        "MIN(gbif_usage_key) AS gbif_usage_key, "
        "GROUP_CONCAT(DISTINCT dataset_id) AS datasets "
        "FROM local_taxa "
        "WHERE instr(';' || COALESCE(islands, '') || ';', ?) > 0 "
        "GROUP BY casefold(scientific_name)",
        (f";{island_id};",),
    ) as cursor:
        rows = await cursor.fetchall()
    return [
        {
            "scientific_name": row["scientific_name"],
            "gbif_usage_key": row["gbif_usage_key"],
            "measurement_count": 0,
            "datasets": sorted(d for d in (row["datasets"] or "").split(",") if d),
        }
        for row in rows
    ]


async def national_taxa(connection: aiosqlite.Connection, gbif_key: int) -> list[dict]:
    return await _payloads(
        connection,
        "SELECT payload FROM local_taxa "
        "WHERE gbif_usage_key = ? AND national_status IS NOT NULL ORDER BY rowid",
        (gbif_key,),
    )
