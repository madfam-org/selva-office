"""Selva's native MCP: read-only COGS tools for agents (RFC 0051 Phase A).

``POST /mcp`` on the API host (``https://api.selva.town/mcp``), Streamable
HTTP, JSON-RPC 2.0, stateless (no sessions, no SSE stream: every request gets
one JSON answer). The route answers 404 until the owner enables
``SELVA_MCP_ENABLED`` and sets the single ``SELVA_MCP_READ_CLIENT`` binding.

Who may call
============
The Janua token must carry canonical machine claims (``client_credentials``,
``service_account`` and matching ``sub`` and ``client_id``), exact Selva API
audience (``JANUA_CLIENT_ID``) and scope ``selva-cogs:read``. The signed
``client_id``, ``org_id`` and ``tenant_id`` must match the approved
``client_id@organization_uuid`` binding. The tool's ``org`` argument may only
name that organization. People (Phase B, RFC 8707) are refused.

No back door
============
``inference_usage`` runs the function behind ``GET
/api/v1/billing/inference-usage`` (``services.inference_usage_report``) in an
RLS-scoped ``tenant_session`` for the token's org. There are no write tools.
``coverage.py`` lists every billing / usage / provider route as covered or
exempted with a reason; ``tests/test_mcp_coverage.py`` fails on a new route
that is neither.

Modules: ``protocol`` (JSON-RPC / MCP), ``registry`` (tool specs, argument
checks), ``tools`` (the tool), ``router`` (HTTP, auth, rate limit, audit
line), ``coverage`` (the contract).
"""
