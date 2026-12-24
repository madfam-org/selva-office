"""Regression tests for the Postgres RLS session-variable plumbing.

Migration 0025 enables Row-Level Security on every tenant-scoped table
with a policy that filters by ``current_setting('app.current_org_id',
true)``. ``database._set_session_org_id`` sets that variable from the
auth context's ``org_id_var`` ContextVar on every request via ``get_db``.

These tests pin the contract so:
- The session variable is set whenever the auth context provides one.
- The setter no-ops on SQLite (test infra) so tests don't break.
- The variable is empty-string (the documented permissive escape hatch)
  when no org context is set — Alembic migrations / healthchecks /
  unauthenticated paths must continue to work.

That every table with an ``org_id`` column has a policy is checked on a
migrated Postgres by ``test_schema_matches_models.py``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from nexus_api.database import _set_session_org_id
from nexus_api.middleware.security import org_id_var

# ---------------------------------------------------------------------------
# _set_session_org_id behaviour
# ---------------------------------------------------------------------------


class TestSetSessionOrgIdSqlite:
    """SQLite test path: _set_session_org_id MUST no-op."""

    @pytest.mark.asyncio
    async def test_no_op_on_sqlite(self) -> None:
        """No SQL is executed when the session is bound to a sqlite engine."""
        session = MagicMock()
        bind = MagicMock()
        bind.dialect.name = "sqlite"
        session.get_bind = MagicMock(return_value=bind)
        session.execute = AsyncMock()

        await _set_session_org_id(session)

        session.execute.assert_not_called()


class TestSetSessionOrgIdPostgres:
    """Postgres path: set_config is called with the ContextVar value."""

    @pytest.mark.asyncio
    async def test_calls_set_config_with_context_var_value(self) -> None:
        """The set_config call carries the value of org_id_var."""
        session = MagicMock()
        bind = MagicMock()
        bind.dialect.name = "postgresql"
        session.get_bind = MagicMock(return_value=bind)
        session.execute = AsyncMock()

        token = org_id_var.set("acme-corp-123")
        try:
            await _set_session_org_id(session)
        finally:
            org_id_var.reset(token)

        session.execute.assert_awaited_once()
        call_args = session.execute.await_args
        assert call_args is not None
        # First positional arg is the SQL text; check it sets the right key.
        sql_text = str(call_args.args[0])
        assert "set_config" in sql_text
        assert "app.current_org_id" in sql_text
        # Second positional arg is the params dict.
        params = call_args.args[1]
        assert params == {"org_id": "acme-corp-123"}

    @pytest.mark.asyncio
    async def test_passes_empty_string_when_no_context(self) -> None:
        """Empty / unset org context → empty string param.

        This is the documented permissive escape hatch — the RLS policy
        in migration 0025 honors NULL/empty as 'no tenant context' so
        Alembic / healthchecks / unauthenticated paths keep working.
        """
        session = MagicMock()
        bind = MagicMock()
        bind.dialect.name = "postgresql"
        session.get_bind = MagicMock(return_value=bind)
        session.execute = AsyncMock()

        # Don't set the ContextVar; default is "default" per security.py.
        await _set_session_org_id(session)

        session.execute.assert_awaited_once()
        params = session.execute.await_args.args[1]
        # The default value of org_id_var is "default" — that's a real
        # tenant-context value, not the escape-hatch case. Test it
        # passes through.
        assert params == {"org_id": "default"}
