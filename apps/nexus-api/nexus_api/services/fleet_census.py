"""How many agents and skills the platform operator's own fleet has registered.

The source of the MCP tool ``fleet_census`` (``nexus_api.mcp``). It counts what
two HTTP reads already list: ``GET /api/v1/agents/`` (the ``agents`` table) and
``GET /api/v1/skills/`` (the skill registry this process has loaded). Only
counts, closed states and one date come out: see ``schemas/fleet_census.py``.

Whose agents
============
The platform operator's, and nobody else's. Its agents sit under two
identifiers: ``PLATFORM_ORG_ID`` (what the worker credential and the seed
scripts register under) and its Janua organization (what a signed-in person's
token registers under; ``routers/evals.py`` meets the same split). Both are
counted, each in its own ``tenant_session`` with an explicit ``org_id`` filter,
so row-level security and the query both keep every other organization out. How
many rows were left out is not said.

Zero or unknown
===============
A failed read raises; it never answers 0. An empty skill registry raises too,
because Selva ships its core skills: none loaded means their folder could not
be read. Zero agents is an answer: the table was read and holds none.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from selva_permissions import get_platform_org_id
from selva_skills import SkillMetadata, SkillTier, get_skill_registry

from ..database import tenant_session
from ..models import Agent
from ..schemas.fleet_census import AgentsByState, FleetCensus, SkillsByAudience, SkillsByTier

CENSUS_TZ = ZoneInfo("America/Mexico_City")
OTHER_STATE = "other"


class FleetUnreadableError(RuntimeError):
    """The census cannot be taken. ``code`` is stable; the message carries no data."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _loaded_skills() -> list[SkillMetadata]:
    skills = get_skill_registry().list_skills()
    if not any(skill.tier is SkillTier.CORE for skill in skills):
        raise FleetUnreadableError("skills_unreadable", "the skill registry has no core skill")
    return skills


def _as_utc(moment: datetime) -> datetime:
    """SQLite returns stored instants without an offset; they are UTC."""
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


async def build_fleet_census(*, janua_org_id: str) -> FleetCensus:
    """Count the platform operator's fleet. ``janua_org_id`` is its Janua organization.

    Raises ``FleetUnreadableError`` when a source cannot be read.
    """
    platform_org_id = get_platform_org_id()
    if platform_org_id is None:
        raise FleetUnreadableError("platform_org_unset", "PLATFORM_ORG_ID is not set")
    skills = _loaded_skills()

    states: Counter[str] = Counter()
    changes: list[datetime] = []
    for org_id in dict.fromkeys((platform_org_id, janua_org_id)):
        async with tenant_session(org_id=org_id) as db:
            result = await db.execute(
                select(Agent.status, func.count(Agent.id), func.max(Agent.updated_at))
                .where(Agent.org_id == org_id)
                .group_by(Agent.status)
            )
            for state, count, changed_at in result.all():
                known = state in AgentsByState.model_fields
                states[state if known else OTHER_STATE] += count
                if changed_at is not None:
                    changes.append(_as_utc(changed_at))

    return FleetCensus(
        agents_total=states.total(),
        agents_by_state=AgentsByState(**states),
        agents_last_changed_on=max(changes).astimezone(CENSUS_TZ).date() if changes else None,
        skills_total=len(skills),
        skills_by_tier=SkillsByTier(**Counter(skill.tier.value for skill in skills)),
        skills_by_audience=SkillsByAudience(**Counter(skill.audience.value for skill in skills)),
        read_at=datetime.now(UTC).replace(microsecond=0),
    )
