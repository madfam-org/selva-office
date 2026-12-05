"""Add the evaluation judge-stage tables.

``eval_cases`` (one stored answer presented to the judges of one run),
``eval_judgements`` (one row per judge per case) and ``eval_rulings`` (a
person's ruling; append-only, the latest row counts). All three are tenant
tables: strict RLS + FORCE like migration 0036, and the runtime app roles get
SELECT/INSERT/UPDATE/DELETE on cases and judgements but only SELECT/INSERT on
rulings (UPDATE and DELETE revoked, as for the other append-only ledgers in
migration 0037).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-05
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

_PLATFORM_BYPASS_MARKER = "platform"
_APP_ROLES = ("selva", "selva_app")
_READ_WRITE_TABLES = ("eval_cases", "eval_judgements")
_APPEND_ONLY_TABLES = ("eval_rulings",)
_TABLES = (*_READ_WRITE_TABLES, *_APPEND_ONLY_TABLES)


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _uuid_type() -> Any:
    return UUID(as_uuid=True) if _is_postgres() else sa.String(length=36)


def _now_default() -> sa.TextClause:
    return sa.text("NOW()" if _is_postgres() else "CURRENT_TIMESTAMP")


def _role_exists(role: str) -> bool:
    result = op.get_bind().execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :role)"),
        {"role": role},
    )
    return bool(result.scalar())


def _grant(table: str, append_only: bool) -> None:
    for role in _APP_ROLES:
        if not _role_exists(role):
            continue
        if append_only:
            op.execute(sa.text(f"GRANT SELECT, INSERT ON TABLE public.{table} TO {role}"))
            op.execute(sa.text(f"REVOKE UPDATE, DELETE ON TABLE public.{table} FROM {role}"))
        else:
            op.execute(
                sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{table} TO {role}")
            )


def _enable_rls(table: str) -> None:
    op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
    op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    op.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table}"))
    op.execute(
        sa.text(
            f"""
            CREATE POLICY tenant_isolation_{table} ON {table}
            FOR ALL
            USING (
                current_setting('app.current_org_id', true) = '{_PLATFORM_BYPASS_MARKER}'
                OR org_id = current_setting('app.current_org_id', true)
            )
            WITH CHECK (
                current_setting('app.current_org_id', true) = '{_PLATFORM_BYPASS_MARKER}'
                OR org_id = current_setting('app.current_org_id', true)
            )
            """
        )
    )


def upgrade() -> None:
    uuid_type = _uuid_type()
    now = _now_default()

    if not _has_table("eval_cases"):
        op.create_table(
            "eval_cases",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("org_id", sa.String(length=255), nullable=False),
            sa.Column("run_id", uuid_type, sa.ForeignKey("swarm_tasks.id"), nullable=False),
            sa.Column("source_task_id", uuid_type, sa.ForeignKey("swarm_tasks.id"), nullable=False),
            sa.Column("answering_model", sa.String(length=255), nullable=False),
            sa.Column("target_id", sa.String(length=255), nullable=False),
            sa.Column("property_id", sa.String(length=100), nullable=False),
            sa.Column("kind_id", sa.String(length=100), nullable=False),
            sa.Column("wording", sa.String(length=100), nullable=False),
            sa.Column("is_control", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("control_expected", sa.String(length=20), nullable=True),
            sa.Column("presented_property_id", sa.String(length=100), nullable=False),
            sa.Column("needs_person", sa.String(length=20), nullable=True),
            sa.Column("seat_order", sa.String(length=255), nullable=False),
            sa.Column("state", sa.String(length=20), nullable=False, server_default="not_judged"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
            sa.UniqueConstraint(
                "run_id",
                "source_task_id",
                "presented_property_id",
                name="uq_eval_cases_run_source_presented",
            ),
        )
        op.create_index("ix_eval_cases_org_id", "eval_cases", ["org_id"])
        op.create_index("ix_eval_cases_org_run", "eval_cases", ["org_id", "run_id"])

    if not _has_table("eval_judgements"):
        op.create_table(
            "eval_judgements",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("org_id", sa.String(length=255), nullable=False),
            sa.Column(
                "case_id",
                uuid_type,
                sa.ForeignKey("eval_cases.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("judge_id", sa.String(length=100), nullable=False),
            sa.Column("provider", sa.String(length=100), nullable=False),
            sa.Column("model", sa.String(length=255), nullable=False),
            sa.Column("verdict", sa.String(length=20), nullable=True),
            sa.Column("evidence", sa.Text(), nullable=False, server_default=""),
            sa.Column("missing", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("failure_reason", sa.Text(), nullable=True),
            sa.Column(
                "usage",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'::json" if _is_postgres() else "'{}'"),
            ),
            sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
            sa.UniqueConstraint("case_id", "judge_id", name="uq_eval_judgements_case_judge"),
        )
        op.create_index("ix_eval_judgements_org_id", "eval_judgements", ["org_id"])
        op.create_index("ix_eval_judgements_case_id", "eval_judgements", ["case_id"])

    if not _has_table("eval_rulings"):
        op.create_table(
            "eval_rulings",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("org_id", sa.String(length=255), nullable=False),
            sa.Column("case_id", uuid_type, sa.ForeignKey("eval_cases.id"), nullable=False),
            sa.Column("ruled_by", sa.String(length=255), nullable=False),
            sa.Column("verdict", sa.String(length=20), nullable=False),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("opened_full", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        )
        op.create_index("ix_eval_rulings_org_id", "eval_rulings", ["org_id"])
        op.create_index("ix_eval_rulings_case_created", "eval_rulings", ["case_id", "created_at"])

    if _is_postgres():
        for table in _READ_WRITE_TABLES:
            _grant(table, append_only=False)
        for table in _APPEND_ONLY_TABLES:
            _grant(table, append_only=True)
        for table in _TABLES:
            _enable_rls(table)


def downgrade() -> None:
    for table in reversed(_TABLES):
        if _has_table(table):
            op.drop_table(table)
