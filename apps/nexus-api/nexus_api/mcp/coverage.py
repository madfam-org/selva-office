"""The MCP-vs-API coverage contract (RFC 0051 standard §3).

Every route under ``GUARDED_PREFIXES`` (the API surfaces that read or write
the compute token ledger, usage, billing or provider spend, and the registry
of agents and skills) is listed here by
``"<METHOD> <path>"`` as COVERED by a tool or EXEMPTED with a reason.
``tests/test_mcp_coverage.py`` walks the live FastAPI app and fails when a
route is neither (a new endpoint cannot ship undecided), when an entry names a
route that no longer exists, or when a covered entry names a tool that does
not exist.
"""

from __future__ import annotations

GUARDED_PREFIXES: tuple[str, ...] = (
    "/api/v1/billing",
    "/api/v1/metrics",
    "/api/v1/convergence",
    "/api/v1/providers",
    "/api/v1/agents",
    "/api/v1/skills",
)

WRITE = "writes the ledger or billing state; Phase A is read-only (RFC 0051 §5)"
MONEY = "starts a customer payment or billing session (money movement, RFC 0051 §5)"
WEBHOOK = "signed inbound webhook from the billing service, not a read"
REVENUE = "revenue-side (what tenants are billed or subscribe to), not a cost input; Dhanam owns it"
BUDGET = "per-day token-budget gate, not a monthly usage read; inference_usage is the COGS read"
OPS = "trailing-window operations dashboard; the monthly ledger read is inference_usage"
ROW_LEVEL = "row-level per-task list for its own consumer; the monthly aggregate is inference_usage"
PLATFORM_ADMIN = (
    "MADFAM-private provider balances and credit grants (platform administrators only); "
    "not exposed to machine clients in Phase A"
)
FLEET_WRITE = "changes the registry of agents or skills; the MCP is read-only (RFC 0051 §5)"
FLEET_ROW = "names or describes one agent or skill; the MCP returns counts only"
SKILL_HUB = "a third party's public catalogue, not a skill registered here"
SKILL_OPS = "process state of the skill loader or refiner, not a registered skill"

#: ``fleet_census`` returns the two lists reduced to counts, never a row of them.
COVERED: dict[str, str] = {
    "GET /api/v1/billing/inference-usage": "inference_usage",
    "GET /api/v1/agents/": "fleet_census",
    "GET /api/v1/skills/": "fleet_census",
}

EXEMPTED: dict[str, str] = {
    "GET /api/v1/billing/status": REVENUE,
    "GET /api/v1/billing/usage": BUDGET,
    "GET /api/v1/billing/tokens": BUDGET,
    "POST /api/v1/billing/portal": MONEY,
    "GET /api/v1/billing/agent-hours": REVENUE,
    "GET /api/v1/billing/tiers": REVENUE,
    "POST /api/v1/billing/checkout": MONEY,
    "POST /api/v1/billing/webhooks/dhanam": WEBHOOK,
    "POST /api/v1/billing/record": WRITE,
    "POST /api/v1/billing/check-budget": BUDGET,
    "GET /api/v1/metrics/dashboard": OPS,
    "GET /api/v1/metrics/roi": OPS,
    "GET /api/v1/convergence/ai-tasks": ROW_LEVEL,
    "GET /api/v1/providers/balance": PLATFORM_ADMIN,
    "GET /api/v1/providers/grants": PLATFORM_ADMIN,
    "POST /api/v1/agents/": FLEET_WRITE,
    "GET /api/v1/agents/{agent_id}": FLEET_ROW,
    "PUT /api/v1/agents/{agent_id}": FLEET_WRITE,
    "DELETE /api/v1/agents/{agent_id}": FLEET_WRITE,
    "POST /api/v1/agents/{agent_id}/assign": FLEET_WRITE,
    "PATCH /api/v1/agents/{agent_id}/stats": FLEET_WRITE,
    "POST /api/v1/skills/community/enable": FLEET_WRITE,
    "POST /api/v1/skills/community/disable": FLEET_WRITE,
    "GET /api/v1/skills/community/status": SKILL_OPS,
    "GET /api/v1/skills/compact": FLEET_ROW,
    "GET /api/v1/skills/md/{skill_name}": FLEET_ROW,
    "GET /api/v1/skills/md/{skill_name}/refs/{ref_path:path}": FLEET_ROW,
    "GET /api/v1/skills/refiner/metrics": SKILL_OPS,
    "GET /api/v1/skills/hub/": SKILL_HUB,
    "GET /api/v1/skills/hub/search": SKILL_HUB,
    "POST /api/v1/skills/hub/install": FLEET_WRITE,
}
