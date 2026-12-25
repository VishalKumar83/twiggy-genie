"""Database access. SQL is written by hand with $1, $2 placeholders, so user input never becomes SQL."""

import json
import re
import ssl
from contextlib import asynccontextmanager

import asyncpg

from .config import ROOT, config
from .errors import AppError
from .schema import SCHEMA

# Raised for text Postgres cannot hold: a zero byte, or half of a character pair.
UNSTORABLE = (asyncpg.CharacterNotInRepertoireError, asyncpg.UntranslatableCharacterError)


class Queries:
    """Something that can run SQL: the connection pool, or one connection inside a transaction."""

    def __init__(self, runner):
        self._runner = runner

    async def query(self, sql: str, *params) -> list[dict]:
        try:
            return [dict(row) for row in await self._runner.fetch(sql, *params)]
        except asyncpg.DataError as error:
            if not isinstance(error, UNSTORABLE) and not isinstance(error.__cause__, UnicodeEncodeError):
                raise
            raise AppError("INVALID_INPUT", "The text contains characters that cannot be stored.") from error

    async def one(self, sql: str, *params) -> dict | None:
        rows = await self.query(sql, *params)
        return rows[0] if rows else None


class Db(Queries):
    @asynccontextmanager
    async def transaction(self):
        """Everything inside is saved together, or not at all if an error is raised."""
        async with self._runner.acquire() as connection, connection.transaction():
            yield Queries(connection)

    async def close(self) -> None:
        await self._runner.close()


async def _prepare(connection) -> None:
    """Read and write jsonb columns as normal Python lists and dicts."""
    await connection.set_type_codec("jsonb", schema="pg_catalog", encoder=json.dumps, decoder=json.loads)


async def connect(url: str) -> Db:
    options = {}
    if not re.search(r"@(localhost|127\.0\.0\.1)[:/]", url):
        # Encrypted always; the server's certificate is also verified when a CA certificate is given.
        options["ssl"] = ssl.create_default_context(cadata=config.database_ca) if config.database_ca else "require"
    url = re.sub(r"[?&](sslmode|channel_binding)=[^&]*", "", url)  # not understood by this driver
    if "?" not in url:
        url = url.replace("&", "?", 1)
    # Idle connections are dropped early, because a free-tier database closes them when it goes to sleep.
    pool = await asyncpg.create_pool(
        url, min_size=0, max_size=5, max_inactive_connection_lifetime=60, init=_prepare, **options
    )
    db = Db(pool)
    await _create_tables(db)
    return db


async def _create_tables(db: Db) -> None:
    """Creates and fills an empty database once, even when several servers start together."""
    ready = "SELECT to_regclass('group_links') IS NOT NULL AS yes"
    if (await db.one(ready))["yes"]:
        return
    async with db.transaction() as q:
        await q.query("SELECT pg_advisory_xact_lock(7421)")
        if (await q.one(ready))["yes"]:
            return
        for statement in SCHEMA:
            await q.query(statement)
        await _load_dataset(q)


async def _load_dataset(q: Queries) -> None:
    """Loads the supplied dataset, ids unchanged."""

    def load(name: str) -> list[dict]:
        return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))

    await q.query(
        """INSERT INTO restaurants SELECT * FROM jsonb_to_recordset($1::jsonb) AS r(
             id text, name text, city text, cuisine text, description text, lat double precision, lng double precision,
             rating double precision, open_hours text, is_open boolean, price_band int)""",
        load("restaurants.json"),
    )
    await q.query(
        """INSERT INTO dishes SELECT * FROM jsonb_to_recordset($1::jsonb) AS d(
             id text, restaurant_id text, name text, veg_type text, jain_friendly boolean, spice_level int,
             allergens jsonb, price int, prep_minutes int, rating double precision)""",
        load("dishes.json"),
    )


def local_database_url(folder) -> str:
    """Starts a private Postgres for development and tests. Its files live in `folder`."""
    try:
        import pixeltable_pgserver
    except ImportError as e:
        raise RuntimeError(
            "Set DATABASE_URL, or install the local database: pip install -r requirements-dev.txt"
        ) from e
    folder.mkdir(parents=True, exist_ok=True)
    return pixeltable_pgserver.get_server(folder).get_uri()


async def open_db() -> Db:
    """Postgres from DATABASE_URL, or the local one."""
    return await connect(config.database_url or local_database_url(ROOT / ".data" / "postgres"))
