"""``alembic`` waits for a database it cannot reach yet, and only for that."""

from __future__ import annotations

import asyncio
import os
import socket
import sys
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from sqlalchemy.engine import make_url

from nexus_api import migration_wait
from nexus_api.migration_wait import connect_when_ready

_NEXUS_API = Path(__file__).resolve().parents[1]
_JOB = _NEXUS_API.parents[1] / "infra/k8s/production/migrate-job.yaml"
_PG_URL = os.environ.get("SELVA_RLS_TEST_DATABASE_URL", "")


class _Engine:
    """Raises each error in turn, then connects."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.attempts = 0

    async def connect(self) -> Any:
        self.attempts += 1
        if self.errors:
            raise self.errors.pop(0)
        return "connection"


@pytest.fixture(autouse=True)
def _short_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(migration_wait, "RETRY_INTERVAL_SECONDS", 0.01)


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError(111, "refused"),
        TimeoutError(),
        socket.gaierror(-3, "try again"),
        asyncpg.ConnectionDoesNotExistError("closed in the middle of the handshake"),
        asyncpg.CannotConnectNowError("the database system is starting up"),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_waits_while_the_database_is_not_ready(error: Exception) -> None:
    engine = _Engine(error, error)
    assert await connect_when_ready(engine, 5) == "connection"  # type: ignore[arg-type]
    assert engine.attempts == 3


async def test_a_wrong_password_fails_at_once() -> None:
    engine = _Engine(asyncpg.InvalidPasswordError("no"))
    with pytest.raises(asyncpg.InvalidPasswordError):
        await connect_when_ready(engine, 5)  # type: ignore[arg-type]
    assert engine.attempts == 1


async def test_no_wait_is_one_attempt() -> None:
    engine = _Engine(ConnectionRefusedError(111, "refused"))
    with pytest.raises(ConnectionRefusedError):
        await connect_when_ready(engine, 0)  # type: ignore[arg-type]
    assert engine.attempts == 1


async def test_gives_up_with_the_connection_error() -> None:
    engine = _Engine(*[ConnectionRefusedError(111, "refused")] * 1000)
    with pytest.raises(ConnectionRefusedError):
        await connect_when_ready(engine, 0.1)  # type: ignore[arg-type]
    assert 1 < engine.attempts < 1000


def test_the_job_can_wait_on_every_attempt_before_its_deadline() -> None:
    spec = yaml.safe_load(_JOB.read_text())["spec"]
    env = {e["name"]: e.get("value") for e in spec["template"]["spec"]["containers"][0]["env"]}
    waits = float(env["MIGRATION_DB_WAIT_SECONDS"]) * (spec["backoffLimit"] + 1)
    assert 0 < waits <= spec["activeDeadlineSeconds"] - 180


@pytest.mark.skipif(not _PG_URL, reason="SELVA_RLS_TEST_DATABASE_URL not set")
async def test_alembic_connects_once_the_port_opens() -> None:
    """The real command, against a port that refuses it for the first seconds."""
    target = make_url(_PG_URL).set(drivername="postgresql+asyncpg")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]

    async def forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        up_reader, up_writer = await asyncio.open_connection(target.host, target.port or 5432)

        async def pipe(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            while data := await source.read(65536):
                sink.write(data)
                await sink.drain()
            sink.close()

        await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))

    url = target.set(host="127.0.0.1", port=port).render_as_string(hide_password=False)
    alembic = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "current",
        cwd=_NEXUS_API,
        env={
            **os.environ,
            "ENVIRONMENT": "development",
            "DATABASE_URL": url,
            "MIGRATION_DB_WAIT_SECONDS": "60",
        },
        stderr=asyncio.subprocess.PIPE,
    )
    assert alembic.stderr is not None
    log = b""
    while b"not reachable yet" not in log:
        line = await asyncio.wait_for(alembic.stderr.readline(), 60)
        assert line, log.decode()
        log += line
    server = await asyncio.start_server(forward, "127.0.0.1", port)
    try:
        log += await asyncio.wait_for(alembic.stderr.read(), 60)
        assert await alembic.wait() == 0, log.decode()[-4000:]
    finally:
        server.close()
    assert b"Database reachable after" in log
