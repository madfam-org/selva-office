# MADFAM Ecosystem Integration

Selva Office integrates with three sibling MADFAM platform services:
Janua (authentication), Dhanam (billing), and Enclii (deployment).

**North-star orchestration plan:** [AUTONOMOUS_OPERATIONS_PROGRAM.md](./AUTONOMOUS_OPERATIONS_PROGRAM.md)
(cross-service Phases 0–6). **Tulana → Selva → Phynd CRM** campaign path:
[TULANA_SKU_CAMPAIGN_ORCHESTRATION_2026-05-29.md](./TULANA_SKU_CAMPAIGN_ORCHESTRATION_2026-05-29.md)
(Program Phase 2).

## Janua Auth Setup

Janua is the MADFAM platform's OpenID Connect identity provider. Selva Office
delegates all authentication to Janua -- never implement custom auth logic.

### OIDC Client Configuration

Register an OIDC client in Janua for Selva Office:

| Setting | Value |
|---------|-------|
| Client ID | `selva-office` |
| Grant Types | `authorization_code`, `refresh_token` |
| Redirect URIs | `http://localhost:4301/api/auth/callback/janua` (dev) |
| Post-Logout URIs | `http://localhost:4301` (dev) |
| Scopes | `openid`, `profile`, `email` |

### Environment Variables

```bash
JANUA_ISSUER_URL=https://auth.example.com
JANUA_CLIENT_ID=selva-office
JANUA_CLIENT_SECRET=<from Janua admin console>
NEXT_PUBLIC_JANUA_ISSUER_URL=https://auth.example.com
```

### Next.js Middleware (Office UI)

The Office UI uses Next.js middleware at `apps/office-ui/src/middleware.ts` to
intercept requests and validate the Janua session cookie. Unauthenticated requests
to protected routes are redirected to the Janua login page.

Two settings that look alike are not the same:

- **Client** (`NEXT_PUBLIC_JANUA_CLIENT_ID`): who asks Janua to sign someone in. In
  production it is `autoswarm-office`, for the office and the admin console.
- **Audience** (`JANUA_AUDIENCE`, default `selva-office`): the `aud` a token must carry.
  It comes from the client's `audience` setting in Janua and must be the value
  nexus-api requires (its `JANUA_CLIENT_ID`).

The callback runs the same check before it stores a token. When it refuses one, the
login page says so and the office-ui log has a `Janua sign-in failed: session_refused`
line with the `iss` and `aud` received and expected, without the token.

### FastAPI Middleware (Nexus API)

The Nexus API validates Janua-issued JWTs on every protected endpoint via the
`get_current_user` dependency in `apps/nexus-api/nexus_api/auth.py`. The dependency:

1. Extracts the Bearer token from the `Authorization` header.
2. Fetches the Janua JWKS from `{JANUA_ISSUER_URL}/.well-known/jwks.json` (cached for 1 h; an unknown `kid` refetches it once, at most once per 60 s).
3. Picks the key by `kid` and validates the RS256 signature with PyJWT. `exp`, `iss` (`JANUA_ISSUER_URL`) and `aud` (`JANUA_CLIENT_ID`) are required, with a 30 s leeway.
4. Returns `sub`, `roles`, `org_id` and `email` from the payload.

The exact contract is in [SECURITY.md](../SECURITY.md#janua-jwt-verification-nexus-api). Janua's side is [docs/reference/ISSUER_AND_JWKS.md](https://github.com/madfam-org/janua/blob/main/docs/reference/ISSUER_AND_JWKS.md).

### Machine tokens

A service that calls Selva with its own Janua client (`client_credentials`,
audience `selva-office`) reaches the routes that name its scope, and no others:

| Scope | Route | Service |
|-------|-------|---------|
| `selva:infer` | `POST /v1/chat/completions`, `POST /v1/embeddings` | inference gateway |
| `selva:read` | `GET /api/v1/convergence/ai-tasks` | nexus-api |
| `selva-cogs:read` | `POST /mcp` | nexus-api |

To admit machine tokens on another route, name the scope on every use of the
dependency in that route, `Security(get_current_user, scopes=["..."])`, and add
the route to `_MACHINE_ROUTES` in `apps/nexus-api/tests/test_machine_token_scopes.py`.

### JWT Claims

Janua tokens include these claims used by Selva:

| Claim | Usage |
|-------|-------|
| `sub` | User identifier, used as the primary key for user-scoped data |
| `email` | Display and notification purposes |
| `roles` | Array of roles; `admin` grants full access to all endpoints |
| `org_id` | Organization identifier for multi-tenant data isolation |

For the full Janua API surface, read the `llms-full.txt` file in the Janua repository.

## Dhanam Billing

Dhanam is the MADFAM platform's billing and subscription management service.
**All Stripe and point-of-sale flows route through Dhanam** — Selva never
accepts direct Stripe webhooks in production when `BILLING_VIA_DHANAM=true`
(default). Dhanam normalizes provider events and pushes tier/subscription
updates to Selva.

### SDK Installation

The Nexus API communicates with Dhanam via its Python SDK or direct HTTP calls:

```bash
# In apps/nexus-api
uv add dhanam-sdk
```

For the Office UI billing dashboard:

```bash
# In apps/office-ui
pnpm add @dhanam/billing-sdk
```

### Configuration

```bash
DHANAM_API_URL=https://billing.example.com
DHANAM_WEBHOOK_SECRET=<from Dhanam dashboard>
BILLING_VIA_DHANAM=true  # default; set false only for break-glass direct Stripe
```

### Endpoints Used

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/v1/subscriptions/{org_id}` | GET | Fetch current subscription tier and status |
| `/v1/usage/{org_id}` | GET | Retrieve compute token usage for the billing period |
| `/v1/subscriptions/{org_id}/upgrade` | POST | Initiate a tier upgrade (redirects to Dhanam checkout) |
| `/v1/webhooks` | POST | Receive billing events (payment success, subscription change) |

### Subscription Tiers

| Tier | Max Agents | Max Departments | Daily Compute Tokens | Max Concurrent Tasks |
|------|-----------|----------------|---------------------|---------------------|
| starter | 5 | 2 | 500 | 2 |
| professional | 20 | 8 | 5000 | 10 |
| enterprise | unlimited | unlimited | 50000 | 50 |

### Webhook Verification

Dhanam signs webhook payloads with HMAC-SHA256 using `DHANAM_WEBHOOK_SECRET`. The
billing router at `apps/nexus-api/nexus_api/routers/billing.py` verifies this signature
before processing any webhook event. Processing is delegated to
`apps/nexus-api/nexus_api/services/billing_sync.py`.

| Dhanam event `type` | Selva action |
|---------------------|--------------|
| `subscription.created` / `subscription.updated` | Update `tenant_configs` tier/status; cache daily limit in Redis |
| `subscription.cancelled` / `subscription.deleted` | Mark subscription `cancelled` |
| `invoice.paid` | Clear overage counter; emit `billing.invoice_paid` |
| `invoice.payment_failed` | Mark `past_due`; emit `billing.payment_failed` |

Payload `data` must include `org_id` and normalized `tier` (Dhanam resolves Stripe
price IDs — do not configure `STRIPE_PRICE_TO_TIER_MAP` in Selva when billing via Dhanam).

**Legacy break-glass:** `/api/v1/stripe/webhook` remains for emergencies when
`BILLING_VIA_DHANAM=false` and `STRIPE_WEBHOOK_SECRET` is set.

For the full Dhanam API surface, read the `llms-full.txt` file in the Dhanam repository.

## Enclii Deployment

Enclii is the MADFAM platform's deployment orchestration layer. It watches for
container image pushes to GHCR and manages ArgoCD-based rollouts.

### Configuration File

The `.enclii.yml` at the project root defines three services:

| Service | Dockerfile | Port | Domain |
|---------|-----------|------|--------|
| `nexus-api` | `infra/docker/Dockerfile.nexus-api` | 4300 | `api.selva.town` |
| `office-ui` | `infra/docker/Dockerfile.office-ui` | 3000 | `selva.town` |
| `colyseus` | `infra/docker/Dockerfile.colyseus` | 4303 | `ws.selva.town` |

### Deployment Pipeline

1. CI passes on the `main` branch.
2. The `deploy-enclii.yml` GitHub Actions workflow builds and pushes Docker images
   to `ghcr.io/madfam-org/selva-*`.
3. The workflow POSTs a lifecycle callback to `https://api.enclii.dev/v1/callbacks/lifecycle-event`
   with the commit SHA and image tags.
4. Enclii receives the callback and updates the ArgoCD Application manifests in the
   MADFAM infrastructure repository.
5. ArgoCD detects the manifest change and performs a rolling update across the
   Kubernetes cluster.

### Health Checks

Each service exposes health and readiness endpoints that Enclii and Kubernetes use
for zero-downtime deployments:

| Service | Health | Readiness | Detail |
|---------|--------|-----------|--------|
| nexus-api | `GET /api/v1/health/health` | `GET /api/v1/health/ready` | `GET /api/v1/health/detail` |
| office-ui | `GET /api/health` | `GET /api/health` | -- |
| colyseus | `GET /health` | `GET /health` | -- |
| gateway | `GET /health` on :4304 | `GET /health` on :4304 | Heartbeat metrics in JSON body |

Health endpoints are exempt from rate limiting. On every other route nexus-api allows
`RATE_LIMIT_PER_MINUTE` requests (60 by default) to each signed-in account, whatever
address or token it uses. Requests without a valid sign-in, guest and demo accounts, and
the worker token count for the client address.

### Autoscaling

All services are configured with horizontal pod autoscaling in `.enclii.yml`:

- **nexus-api**: 2-6 replicas, target 70% CPU
- **office-ui**: 2-8 replicas, target 70% CPU
- **colyseus**: 1 replica (stateful WebSocket connections; scale via Colyseus rooms)

### Secrets

Secrets are managed via Kubernetes SealedSecrets. The template is at
`infra/k8s/production/sealed-secret-template.yaml`. Required secrets:

- `database-url` -- PostgreSQL connection string
- `redis-url` -- Redis connection string
- `janua-client-secret` -- Janua OIDC client secret
- `dhanam-webhook-secret` -- Dhanam webhook HMAC key
- `anthropic-api-key` -- Anthropic API key for Claude inference
- `openrouter-api-key` -- OpenRouter API key for model routing

For the full Enclii API surface, read the `llms-full.txt` file in the Enclii repository.

## Tulana campaign orchestration (Phase 2)

Selva imports and ranks Tulana SKU campaign packs, generates proof-backed drafts,
schedules social posts for approval and sends feedback to Tulana. New CRM handoffs
are unavailable.
Contract: [TULANA_SKU_CAMPAIGN_ORCHESTRATION_2026-05-29.md](./TULANA_SKU_CAMPAIGN_ORCHESTRATION_2026-05-29.md).

### REST API

| Endpoint | Auth | Purpose |
|----------|------|---------|
| `POST /api/v1/campaigns/import-tulana-pack` | Bearer (Janua JWT) | Validate packs and rank SKUs. Only an explicit `planning_mode` of `review_only` requests drafts. Scheduling is separate. |
| `POST /api/v1/campaigns/crm-handoff` | Bearer, non-guest | A valid new request returns 422. A complete historical queue receipt can replay with 201. |
| `POST /api/v1/campaigns/schedule-social` | Bearer (organization member) | Queue Tulana social cadence posts (`scheduled_actions`); each waits for approval |
| `POST /api/v1/campaigns/tulana-feedback` | Bearer | Push campaign outcomes to Tulana buyer-signal API |
| `GET /api/v1/scheduled-actions/` | Bearer | List org scheduled social rows (filter `?status=pending`) |
| `PATCH /api/v1/scheduled-actions/{id}/hitl` | Bearer (organization administrator) | Approve or deny a queued post |
| `POST /api/v1/schedules/` | Bearer (organization administrator) | Create a recurring post (see below) |
| `GET /api/v1/schedules/` | Bearer (organization administrator) | List the organization's schedules |
| `PATCH /api/v1/schedules/{id}/hitl` | Bearer (organization administrator) | Approve or deny a schedule |
| `DELETE /api/v1/schedules/{id}` | Bearer (organization administrator) | Cancel a schedule |

### CRM handoff limits

The request can include an audience, a list and draft variants. It cannot bind an
individual recipient and an assigned agent from the organization. Each email
needs human approval. Keep existing tasks and outbox entries on hold for
separate review. The new gate does not cancel or retry them.

- A fresh request that passes authentication, schema and pack checks returns
  HTTP 422 with `detail[0].loc` equal to `["body"]` and `detail[0].type` equal to
  `crm_handoff_unavailable`. It creates no task, outbox entry, import or receipt.
  Other 422 responses can indicate an invalid pack or malformed input.
- A matching idempotency key can replay an earlier complete `queued` receipt
  within its cache lifetime (24 hours by default). The key is scoped to the
  organization, HTTP method and path. No request hash binds it to the draft.
  A typed request with edited copy can return that 201 before pack checks.
  The receipt only records an earlier queue entry. It cannot confirm this
  draft, an import, human approval or delivery.
- Keep live verification off. The endpoint has no read-only lookup. Do not
  resubmit a draft to inspect history or use a prior receipt to signal a new
  campaign outcome. OpenAPI path presence alone cannot establish this hold.

### Recurring schedules and approval

- The worker sends approved posts only. A one-off or campaign post is approved
  one by one. A recurring schedule is approved once, and that approval covers
  every later run.
- There is no edit route. To change a schedule, cancel it and create another; the
  new one starts `pending`.
- Denying or cancelling a schedule also stops the posts it has queued and not
  sent, such as one waiting to be retried.
- `cron_expr` has five fields and is read in UTC. It takes ranges, steps, lists
  and English month and weekday names (`0 9-17/2 * * MON-FRI`). When both day
  fields are restricted, a day that satisfies either one matches. Anything the
  worker could not run is refused with a 422 (`selva_workflows.cron`, used by
  both sides).
- `action` is `social_post`, the only action the worker runs.
- The social queue rejects email. The worker marks legacy email rows failed
  without sending them. The [CRM handoff limits](#crm-handoff-limits) apply
  independently.
- Posts go out from accounts configured in the worker's environment and picked
  with `payload.persona_id`; they are not separate per organization.

### Office UI

Open **Campaigns** from the HUD (left controls) or Dashboard panel. Tabs: Import,
Campaign Tasks, Scheduled Posts, Recurring Posts, Handoff & Feedback, Authorize.

- **Handoff & Feedback** keeps draft editing, social scheduling and Tulana
  feedback available. It explains the CRM hold and offers no CRM submission.
- Both post tabs show the text, platform, account and destination before anyone
  approves. `components/campaigns/post.ts` reads a payload with the rules of the
  worker's `_build_tool_kwargs`: change both together.
- `lib/cron.ts` puts a cron expression in words and lists its next runs. It reads
  expressions with the rules of `selva_workflows.cron`: change both together.
- Only organization administrators see Approve and Deny. The API decides: the
  dashboard asks for the list of schedules, and a 403 means "not an
  administrator".
- **Authorize** is a different approval: campaign emails from PhyndCRM, for Selva
  platform administrators.

Implementation: `apps/nexus-api/nexus_api/routers/campaigns.py`,
`routers/scheduled_actions.py`, `schemas/tulana_campaign.py`,
`services/tulana_campaign.py`, `services/scheduled_actions.py`,
`apps/office-ui/src/components/campaigns/`, worker `graphs/campaign.py`,
`jobs/social_post_executor.py`, `jobs/schedule_materializer.py`.
Tests: `apps/nexus-api/tests/test_tulana_campaign_import.py`,
`test_scheduled_actions_router.py`, `test_schedules_api.py`,
`test_schedules_worker_postgres.py`, `apps/workers/tests/test_campaign_graph.py`,
`test_schedule_materializer.py`, `test_social_post_executor.py`; in
`apps/office-ui/src`, `components/__tests__/CampaignDashboard.handoff.test.tsx`,
`components/__tests__/CampaignDashboard.schedules.test.tsx`,
`components/__tests__/PostContent.test.tsx`, `lib/__tests__/cron.test.ts`.

Tulana webhook outcomes (pricing apply) use existing `TULANA_API_URL` +
`tulana_selva_webhook_secret` settings — see `services/pricing_apply.py`.
