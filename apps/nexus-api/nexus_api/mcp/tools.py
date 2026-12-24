"""The MCP tools, each with its own scope.

``inference_usage`` (RFC 0051 catalog: ``inference.usage(org, month)``) serves
exactly ``GET /api/v1/billing/inference-usage``: the same service
function (``services.inference_usage_report.build_inference_usage_report``),
the same org scoping (the org of the verified token; ``org`` may only name it)
and the same RLS-scoped session (``database.tenant_session``). Its
``outputSchema`` is that route's response model.

``fleet_census`` counts what ``GET /api/v1/agents/`` and ``GET /api/v1/skills/``
list for the platform operator's own fleet (``services.fleet_census``). It is
off unless ``SELVA_MCP_FLEET_CENSUS_ORG`` names the organization the reader is
bound to: with any other reader the tool does not exist.
"""

from __future__ import annotations

from typing import Any

from ..config import get_settings
from ..database import tenant_session
from ..schemas.fleet_census import FleetCensus
from ..schemas.inference_usage import InferenceUsageReport
from ..services.fleet_census import FleetUnreadableError, build_fleet_census
from ..services.inference_usage_report import (
    MONTH_PATTERN,
    InvalidMonthError,
    build_inference_usage_report,
)
from .registry import ToolContext, ToolError, ToolSpec, object_schema

#: Janua machine scope for Selva's COGS reads (RFC 0051 M2: one colon).
SELVA_COGS_READ_SCOPE = "selva-cogs:read"
#: Opens ``fleet_census`` and nothing else. In Janua's ``selva:`` namespace,
#: which is reserved: only a platform administrator can grant it.
SELVA_FLEET_READ_SCOPE = "selva:fleet-read"

INFERENCE_USAGE_DESCRIPTION = (
    "Inference usage of one organization in one civil month (America/Mexico_City), read "
    "from Selva's compute token ledger: request count and tokens by provider, model and "
    "caller class, and list_price_estimate_usd, the sum of each call's LIST-PRICE "
    "ESTIMATE in USD from a public provider price table. That figure is not cash, not "
    "an invoice and not COGS; do not convert it. funding is 'unattributed' (paid and "
    "credit-grant-funded calls are not told apart yet). The ledger stores total tokens "
    "only, so input/output are null. status 'empty' means no rows were recorded, which "
    "is not proof of zero usage; totals are then null. 'org' must be your client's own "
    "organization."
)


async def inference_usage(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    if arguments["org"] != context.org_id:
        raise ToolError("org_not_visible", "org is outside your client's organization")
    try:
        async with tenant_session(org_id=context.org_id) as db:
            report = await build_inference_usage_report(
                db, org_id=context.org_id, month=arguments["month"]
            )
    except InvalidMonthError as exc:
        raise ToolError(exc.code, exc.message) from exc
    return report.model_dump(mode="json")


INFERENCE_USAGE = ToolSpec(
    name="inference_usage",
    title="inference.usage",
    description=INFERENCE_USAGE_DESCRIPTION,
    input_schema=object_schema(
        {
            "org": {
                "type": "string",
                "maxLength": 255,
                "description": "Organization id; must be the org your machine client is bound to.",
            },
            "month": {
                "type": "string",
                "pattern": MONTH_PATTERN,
                "description": "Civil month YYYY-MM (America/Mexico_City); not in the future.",
            },
        },
        required=("org", "month"),
    ),
    output_schema=InferenceUsageReport.model_json_schema(mode="serialization"),
    scope=SELVA_COGS_READ_SCOPE,
    handler=inference_usage,
)

FLEET_CENSUS_DESCRIPTION = (
    "How many agents and skills the platform operator's own fleet has registered in Selva: "
    "agents by state, loaded skills by tier and by audience, the day an agent's record last "
    "changed, and when this was read. Counts and dates only: never a name, a prompt, an "
    "owner or another organization. Every state and kind is present, zero included; a source "
    "that cannot be read is an error, never 0. Skills are the definitions loaded by the API "
    "process that answers; they ship with a release, so they carry no date of their own."
)

FLEET_CENSUS_NOTE = (
    "fleet_census (only with its own scope) is the one exception to that scoping: it also counts "
    "what the platform operator registered under its internal identifier. It returns counts and "
    "one date of the operator's own agents and skills, never a name."
)


async def fleet_census(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        census = await build_fleet_census(janua_org_id=context.org_id)
    except FleetUnreadableError as exc:
        raise ToolError(exc.code, exc.message) from exc
    return census.model_dump(mode="json")


FLEET_CENSUS = ToolSpec(
    name="fleet_census",
    title="fleet.census",
    description=FLEET_CENSUS_DESCRIPTION,
    input_schema=object_schema(),
    output_schema=FleetCensus.model_json_schema(mode="serialization"),
    scope=SELVA_FLEET_READ_SCOPE,
    handler=fleet_census,
    note=FLEET_CENSUS_NOTE,
)

TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in (INFERENCE_USAGE, FLEET_CENSUS)}


def available_tools(org_id: str) -> dict[str, ToolSpec]:
    """The tools switched on for a reader bound to ``org_id``."""
    if get_settings().selva_mcp_fleet_census_org.strip().lower() == org_id:
        return TOOLS
    return {name: spec for name, spec in TOOLS.items() if spec is not FLEET_CENSUS}
