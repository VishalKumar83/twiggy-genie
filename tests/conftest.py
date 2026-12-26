import asyncio
import re
from uuid import uuid4

import asyncpg
import pytest
import uvicorn

from twiggy import app as web
from twiggy.config import ROOT, config
from twiggy.db import connect, local_database_url

config.llm.api_key = ""  # tests never call a real model
config.weather_url = ""  # nor the real weather


@pytest.fixture(scope="session")
async def db():
    """A new, empty database for this test run, on the local Postgres."""
    server = await asyncio.to_thread(local_database_url, ROOT / ".data" / "postgres")
    name = f"test_{uuid4().hex[:12]}"
    admin = await asyncpg.connect(server)
    await admin.execute(f"CREATE DATABASE {name}")
    database = await connect(re.sub(r"/postgres$", f"/{name}", server))
    yield database
    await database.close()
    await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    await admin.close()


@pytest.fixture(scope="session")
async def base_url(db):
    """The real web server, on a free port, using the test database."""
    web._db = db
    server = uvicorn.Server(uvicorn.Config(web.app, port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 (uvicorn offers no event to wait for)
        await asyncio.sleep(0.02)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    await task
