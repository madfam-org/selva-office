"""Response shape of the fleet census (MCP tool ``fleet_census``).

Counts, states and dates only. Every object is closed (``extra="forbid"``) and
no field is free text, so a name, a prompt, an owner or an organization has no
field to leave through. ``tests/test_mcp_fleet_census.py`` walks the schema and
fails when that stops being true.

Every state and kind is always present, zero included: an absent key means a
different version of this shape, never «none».
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class AgentsByState(BaseModel):
    """Registered agents by lifecycle state (``selva_orchestrator.AgentStatus``)."""

    model_config = ConfigDict(extra="forbid")

    idle: int = Field(default=0, ge=0)
    working: int = Field(default=0, ge=0)
    waiting_approval: int = Field(default=0, ge=0)
    paused: int = Field(default=0, ge=0)
    error: int = Field(default=0, ge=0)
    other: int = Field(
        default=0, ge=0, description="Rows whose stored state is none of the above; never named."
    )


class SkillsByTier(BaseModel):
    """Loaded skills by tier (``selva_skills.SkillTier``)."""

    model_config = ConfigDict(extra="forbid")

    core: int = Field(default=0, ge=0)
    community: int = Field(
        default=0, ge=0, description="0 while community skills are switched off: none is loaded."
    )


class SkillsByAudience(BaseModel):
    """The same skills by audience (``selva_skills.SkillAudience``)."""

    model_config = ConfigDict(extra="forbid")

    platform: int = Field(default=0, ge=0)
    tenant: int = Field(default=0, ge=0)


class FleetCensus(BaseModel):
    """How many agents and skills the platform operator's own fleet has registered."""

    model_config = ConfigDict(extra="forbid")

    agents_total: int = Field(..., ge=0)
    agents_by_state: AgentsByState
    agents_last_changed_on: date | None = Field(
        ...,
        description=(
            "Day (America/Mexico_City) an agent's record was last created or updated; null with "
            "no agents. A finished task updates its agent's record. A removal leaves no date."
        ),
    )
    skills_total: int = Field(..., ge=0)
    skills_by_tier: SkillsByTier
    skills_by_audience: SkillsByAudience
    read_at: datetime = Field(..., description="When the registry was read, UTC.")
