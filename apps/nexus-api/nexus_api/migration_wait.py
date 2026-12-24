"""Wait for the database before Alembic runs.

A new pod can be refused for its first seconds, until the cluster's network
policy knows its address. The migration Job connects right away, so it can lose
that race. Every retry of the Job is a new pod with a new address that starts the
race again, so the wait has to happen inside the pod.
"""

from __future__ import annotations

import asyncio
import logging
import time

import asyncpg
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

# Under "alembic" so alembic.ini's ``fileConfig`` keeps it on, at INFO.
logger = logging.getLogger("alembic.wait")

RETRY_INTERVAL_SECONDS = 2.0

# Refused, unreachable, timed out or not resolved yet (all ``OSError``), dropped
# during the handshake, or a server still starting. Anything else, such as a
# wrong password, does not fix itself and is raised at once.
_NOT_READY = (OSError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError)


async def connect_when_ready(engine: AsyncEngine, wait_seconds: float) -> AsyncConnection:
    """Open a connection, retrying for up to ``wait_seconds``.

    The caller closes it. With ``wait_seconds`` at 0 there is one attempt. When
    the time runs out, the last connection error is raised unchanged.
    """
    started = time.monotonic()
    attempts = 0
    while True:
        attempts += 1
        try:
            connection = await engine.connect()
        except _NOT_READY as exc:
            waited = time.monotonic() - started
            if waited + RETRY_INTERVAL_SECONDS > wait_seconds:
                raise
            if attempts == 1:
                logger.info(
                    "Database not reachable yet (%s), retrying for up to %.0fs",
                    type(exc).__name__,
                    wait_seconds,
                )
            await asyncio.sleep(RETRY_INTERVAL_SECONDS)
        else:
            if attempts > 1:
                logger.info(
                    "Database reachable after %.1fs (%d attempts)",
                    time.monotonic() - started,
                    attempts,
                )
            return connection
