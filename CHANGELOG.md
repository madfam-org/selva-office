# Changelog

All notable changes to **Selva Office** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- **Invite guests from the office** — an organization's owner or administrator
  opens "Invite guests" in the office, the ⌘K palette or the simplified view to
  create an invitation link, copy it, see which ones still work and revoke one.
  A link has an end date, a number of guests and a length of visit. The entry
  points show only to people Janua lets manage invitations.
- **A guest page that says what is wrong** — `/guest` asks for an invitation
  when there is none, says when a link has ended, offers to try again when it
  could not be checked, lets a guest back in while their visit is open, and does
  not spend an invitation on someone who is already signed in. A guest's session
  now lasts as long as the visit instead of always four hours.
- **Fleet census on the MCP, off by default** — the read-only tool `fleet_census`
  on `POST /mcp` answers how many agents and skills the platform operator's own
  fleet has registered: counts by state, tier and audience, and one date, never a
  name. It has its own scope (`selva:fleet-read`) and its own switch
  (`SELVA_MCP_FLEET_CENSUS_ORG`). The coverage contract now also guards every
  `/api/v1/agents` and `/api/v1/skills` route.
- **Recurring schedules, open to organization administrators** — the
  `/api/v1/schedules` routes, closed until now, let an administrator create,
  list, approve and cancel the schedules of their own organization. A schedule
  starts `pending` and is approved once with the new
  `PATCH /api/v1/schedules/{id}/hitl`; the approval covers every later run.
  Denying or cancelling it also stops the posts it has queued and not sent.
  Migration 0047 adds `org_id`, `hitl_status` and who decided and when. The API
  accepts only `social_post`, the one action the worker runs. See
  `docs/INTEGRATION.md` → Recurring schedules and approval.
- **Recurring posts in the Campaigns dashboard** — a tab where an organization
  administrator creates, lists, approves, denies and cancels schedules. It says
  in words when each one repeats, lists its next runs in UTC and in the reader's
  own time, counts the posts of the next 30 days, and names who created and who
  approved it. Other people see why the tab is closed to them.
- **One cron parser for the API and the worker** (`selva_workflows.cron`) —
  ranges with steps (`9-17/2`) and month and weekday names (`MON-FRI`) now work,
  a day matches when either restricted day field does, as in standard cron, and
  the API answers 422 to an expression the worker could not run.
- **A tenant's own Anthropic account in a task exception, off** — the tenant
  policy book gains `extra_provider_accounts`, an explicit allow-list of extra
  accounts (`anthropic-<suffix>`) a task exception may name in
  `allowed_providers`; unlisted or malformed names are refused at load and the
  floor stays. Production declares `anthropic-tenant-e6cb` (org-config entry,
  `PROVIDER_GRANTS_REQUIRED_FOR`, optional key from the new ExternalSecret
  `selva-anthropic-tenant-e6cb`, deleted in staging) and lists it; no exception
  names it, no key exists, so nothing routes to it. See
  `docs/PROVIDER_CREDIT_GRANTS.md` → A tenant's own account.
- **Infra self-healing agent, v1 (RFC 0047), off by default** — Alertmanager
  receiver `POST /api/v1/infra/autoheal/alertmanager` (bearer, not in the
  OpenAPI schema) queues allowlisted alert groups as incidents (dedup by
  `groupKey`, cooldown, flap and daily limits, kill switch). A worker job
  (`jobs/infra_autoheal.py`) diagnoses one incident at a time with read-only
  Enclii tools and deterministic signatures, then a bounded model loop on the
  funded Anthropic credentials (`anthropic-ops` first) under per-incident and
  daily caps; with no funded credential it reports «sin presupuesto» from
  evidence alone. The report (evidence, remedy, Enclii plan hash) goes to
  Telegram through angelia Courier. v1 never writes to production. Package:
  `packages/autoheal` (`selva_autoheal`).
- **Several Anthropic accounts as distinct providers** — an extra account is
  declared in the org config as `anthropic-<suffix>` with `adapter: anthropic`
  (native Messages adapter) and its own key env var. It registers only when
  its key is set and its name is in `PROVIDER_GRANTS_REQUIRED_FOR`, spends only
  under its own grant (grant `key_env` must match), is priced like `anthropic`,
  is recorded under its own name in the USD ledger, and is reachable only by
  routing that names it. Production declares `anthropic-ops`
  (`ANTHROPIC_API_KEY_OPS`, optional). The built-in `anthropic` provider is
  unchanged. See `docs/PROVIDER_CREDIT_GRANTS.md` → Several accounts for one vendor.
- **impeccable for every UI/UX task** — the MADFAM standing rule that
  [impeccable](https://github.com/pbakaus/impeccable) (Apache-2.0) is used for
  all UI/UX work now holds inside Selva. `packages/skills/vendor/impeccable/`
  vendors `skill-v4.7.0` verbatim (npm `impeccable@4.7.0`, engine `0.1.16`,
  pinned with sha256/sha512 in `impeccable.pin.json`); `scripts/vendor-impeccable.py`
  renders the `impeccable` core skill, checks drift in CI and fetches the engine.
  UI/UX tasks (payload `ui_ux` / `impeccable_command`, UI vocabulary, or changed
  UI files) load the skill plus the named command's reference. New read-only tool
  `impeccable_detect` runs the pinned detector with telemetry forced off; the
  coding graph's new `ui_audit` node runs it after tests, feeds primary findings
  back into one more implement round, has the review justify the rest, and shows
  the result at the push gate and in the task result
  (`SELVA_IMPECCABLE_ENFORCEMENT=warn|block`, default `warn`). The workers image
  bakes the verified engine at `/opt/impeccable/bin/impeccable`.
- **Janua machine tokens for the phygital tools** — Yantra4D and Pravara-MES
  calls can carry short-lived Janua `client_credentials` tokens. With
  `SELVA_YANTRA4D_CLIENT_ID` / `SELVA_YANTRA4D_CLIENT_SECRET` (scope
  `yantra4d:render`) or `SELVA_PRAVARA_CLIENT_ID` / `SELVA_PRAVARA_CLIENT_SECRET`
  (scope `pravara-mes:read`) set, the tools mint a token at `JANUA_ISSUER_URL` +
  `/api/v1/oauth/token`, reuse it until 60 seconds before it expires, and fail
  closed with the reason when Janua issues none. Without client credentials
  they use the static-token variables as before; Cotiza keeps its static token.
- **Phygital tools are platform-only** — `generate_parametric_model`,
  `run_dfm_analysis` and `generate_quote` act with Selva's own service
  identity, which is not scoped to one tenant, so tenant swarms can no longer
  see or execute them.
- **`docs/WAVE1_OPERATOR_RUNBOOK.md`** — step-by-step Wave 1 operator guide (OTel,
  Sentry, Run 4b, DR drill, gate bundle).
- **`POST /api/v1/health/sentry-probe`** — worker-token-gated synthetic Sentry
  capture for Phase 0 wiring proof.
- **Wave 1 scripts** — `run-wave1-gates.sh`, `verify-sentry-capture.sh`,
  `verify-prod-observability.sh`, `bootstrap-prod-observability.sh`; enhanced
  `verify-staging-observability.sh` (`--check-all`, `--namespace`).
- **`docs/dr-drills/TEMPLATE.md`** — placeholder-free DR evidence template.
- **`docs/FULL_REMEDIATION_PLAN_2026-06-22.md`** — master remediation index
  sequencing Waves 0–3, live prod snapshot, Phase 0 exit checklist, and
  4-week calendar. Cross-linked from ROADMAP, OPERATOR_BACKLOG, PHASE_0,
  and `llms.txt`.
- **`docs/COMMERCIAL_GA_STRATEGY_AND_IMPLEMENTATION_2026-06-22.md`** — commercial
  GA strategy: competitive positioning, unfair advantages, six monetization
  wedges (A–F), CGA gate tracker, wave-mapped implementation plan, GTM
  sequencing, and leadership scorecard.

### Changed
- **Janua machine tokens are matched to a scope per route** — a
  `client_credentials` token is taken by the routes that name its scope:
  `selva:infer` on the inference gateway's `/v1`, `selva:read` on the
  convergence feed, `selva-cogs:read` on `/mcp`. A service that needs another
  route asks for a scope on it. People's sessions and the worker credential are
  unchanged. See `docs/INTEGRATION.md` → Machine tokens.
- **The post queue refuses email** — `payload.platform: email` never worked in
  `scheduled_actions`: every row failed, because the worker and the email tool
  disagree on the arguments. Rather than start sending from a queue that does not
  know who agreed to receive email or opted out, the scheduled-action, campaign
  and recurring-schedule routes now answer 422, and the worker marks an email row
  queued earlier as failed without trying it. The campaign graph skips the
  schedule for `auto_schedule_platform: email`. Campaign email goes through
  PhyndCRM. A new test compares what each remaining platform sends with the
  parameters the real posting tool declares, and CI now runs the executor's tests.
- **Every queued social post waits for approval by an organization
  administrator** — one-off and campaign posts start `pending` and the worker
  sends approved rows only. The server sets the approval state: on creation,
  `hitl_status` accepts only `pending` and `require_hitl` only `true`. Queuing a
  post needs an account that belongs to an organization. Migration 0047 gives
  every waiting post an approval state.
- **The office takes a ticket or a guest's token** — the live office's token path
  is for guests and the demo, as the app already uses it. Everyone else joins
  with a single-use ticket from `POST /api/v1/realtime/tickets`.

### Removed
- **Four agent tools that could not work** — `hitl_get_my_bucket_state`,
  `hitl_get_effective_tier`, `hitl_recent_decisions` and `hitl_why_asked` read
  the approval dashboards, which only platform administrators may open, so every
  call was refused. No agent or skill used them. The dashboards are unchanged.

### Security
- **`js-yaml` 4.3.3 and `ws` 8.23.2** — both were held at releases with HIGH
  advisories published on 2026-12-30: CVE-2026-162278 (`js-yaml`), and
  CVE-2026-162252 and CVE-2026-162253 (`ws`). Each could be used to exhaust or
  crash the process that reads the input.
- **One rule for who may call a nexus-api route.** A webhook whose secret is unset
  answers 503, including the PhyndCRM events (`PHYND_CRM_WEBHOOK_SECRET`), the
  Signal channel (`SIGNAL_WEBHOOK_SECRET` plus `SIGNAL_ALLOWED_NUMBERS`) and the
  WhatsApp handshake. `/playbooks` and `POST /gateway/api/complete` are for
  platform administrators. `GET /health/dlq-stats` gives the count to anyone and
  the entries to the worker token. `tests/test_open_routes.py` fails when a route
  is added without a sign-in check, and CI runs the tests of these routes.

### Fixed
- **The health pages of the office and the admin app tell the truth about the
  API** — `/api/health` on both asked nexus-api for an address it never served,
  so they reported a healthy API as "degraded" and "unreachable". They now ask
  `/api/v1/health/health`, like the pods and the smoke tests.
- **The office and the admin app leave search engines** — `app.selva.town` and
  `admin.selva.town` now send `X-Robots-Tag: noindex, nofollow` on every
  response, redirects and static files included; `selva.town` never does. Their
  `robots.txt` lets search crawlers in to read that header and closes nine AI
  crawlers. The admin one used to be redirected to the sign-in page.
- **A revoked invitation stays revoked in the list** — a list read before the
  change and answered after it no longer replaces the newer one, which showed the
  link as open again. The same goes for a link just created.
- **Forge Sight and Cotiza open again from the Atrium** — their buttons pointed
  at domains that no longer resolve (`forgesight.quest`, `cotiza.mx`). They now
  use `forgesight.app` and `cotiza.studio`, and a test keeps the old domains out
  of the catalogue. Cotiza refuses to be shown inside another page, so use its
  «Public site» link on `/atrium`.
- **Admin console: a way out of the wrong account** — a signed-in person
  without the admin role got a bare line of text, and single sign-on reused the
  same account on every retry. They now see a page (still status 403) that names
  the account and offers another one through Janua's account chooser
  (`/api/auth/sso?switch=1` sends `prompt=select_account`). The sign-in page has
  the same link.
- **API request limit per person** — nexus-api counts `RATE_LIMIT_PER_MINUTE`
  for each signed-in account instead of for the address it comes from, because
  browsers reach the API through the office-ui server. Requests without a valid
  sign-in, guest and demo accounts and the worker token still count for the
  address. Counting uses the signing keys already in memory and never waits for
  Janua.
- **Inference calls show in the activity feed** — the gateway's event for each
  call went to an address the events API redirects, and was not saved. It is now
  filed under the organization that made the call, sent without holding up other
  requests, and an event that is not saved leaves a warning. The dashboard's
  error rate leaves these events out. Billing never used them.
- **Office panels no longer cover each other** — the Atrium bar is now a
  full-height bar on the left edge, and the roster, the chat, the top controls
  and the simple view start after it. Avatar, Calendar, the status buttons, Ops
  Feed, Metrics, Campaigns and the call buttons moved into the HUD's own grid.
  Every floating panel measures from the same edges (`.office-shell` in
  `globals.css`). On an upright phone the Atrium waits behind a tab; on a phone
  held sideways the chat starts closed.
- **An organization's office shows its own agents** — the office room now signs
  in to nexus-api with `WORKER_API_TOKEN`, as the gateway does, reads the
  department list as the page the API sends, and adds the departments an
  organization made itself to the five every office has. They appear in the
  lists; the map draws an agent only where it has a zone for the department. The
  staging room calls the staging API. `COLYSEUS_SERVICE_TOKEN`, which no
  manifest set, is gone.
- **Saving office chat is a choice of its own** — `CHAT_HISTORY_ENABLED=true` on
  the office room; it is off by default and in production.
- **`rotate-secret.sh` restarts every service that reads the key** — the list
  used names the Deployments do not have and left some out. A test compares it
  with the manifests.
- **Skill Marketplace showed an empty box** — it read the API's page
  (`{ entries, total }`) as if it were the list, so it showed neither skills nor
  the message that there are none.
- **The outbound voice button no longer covers other controls** — it was pinned
  to the top right corner of `/office`, over Skills, New Task and Game View in
  the simple view and over Avatar and Approvals in the game view, so they could
  not be clicked. It now sits in each view's own row of controls, says the choice
  in words ("Voice: Co-branded") instead of its internal code, and shows the new
  choice right after a change.
- **Signing in to the office** — every real sign-in went back to the login page
  without a word. The office used an older Janua client and required that client's
  id as the token's audience, which is not what Janua puts there nor what nexus-api
  accepts. It now signs in with the registered client, `autoswarm-office`, and
  checks for the audience nexus-api requires (`selva-office`). The callback checks
  a token before storing it, the login page says why a sign-in failed, and the
  reason reaches the server log in production.
- **The office is live for signed-in people** — the approval queue, the
  operations feed and the shared office asked for a session token that a real
  sign-in keeps from scripts, so they never connected. The browser now asks for a
  ticket (`POST /api/v1/realtime/tickets`) that opens one connection, once, within
  30 seconds, and takes a new one to reconnect. The session cookie stays
  unreadable. Guests, the demo and workers connect as before. Colyseus must use
  the same Redis database as nexus-api; `COLYSEUS_TENANT_ORG_ID` is no longer read.
- **One office per organization** — who is joining decides the room, its agents
  and the name others see. Closing one office no longer ends agent updates in the
  others. Chat is saved for an organization's office only, and the server ignores
  messages it cannot read.
- **People see their own name in the office**, from Janua, instead of
  "Tactician", and the pricing page no longer asks someone signed in to sign in.
- **The demo stays a demo** — someone signed in who opens `/demo` is told so and
  offered their own office. A script cannot replace their session, so the demo
  would have opened their real office under its own name.
- **Public pages arrive with their text** — `/`, `/login`, `/demo` and `/guest`
  reached the browser empty, so crawlers and link previews that do not run
  JavaScript saw nothing. The page view tracker and two pages read the address
  with `useSearchParams()`, which leaves everything around it out of a
  prerendered page. The tracker now sits alone, and the pages read the address
  in the browser. A name typed before the page is interactive is kept. The build
  fails if one of these pages loses its heading or text again
  (`apps/office-ui/scripts/check-server-html.mjs`).
- **Page views are counted** — office-ui looked for PostHog on `window`, where
  the npm package never puts it, so no page view was ever sent. It now sends one
  per navigation. Nothing is sent without `NEXT_PUBLIC_POSTHOG_KEY`, which the
  production image does not set.
- **Administrators see the admin controls** — the Atrium launchpad and
  dock looked for the administrator flag in a cookie that a real sign-in keeps
  from scripts, so no signed-in administrator ever saw a link to an admin
  console, and the Dragon Eggs page refused everyone. The browser now asks the
  server (`GET /api/session`), and Dragon Eggs follows its own API's answer.
  Nothing shows while the answer is pending or when it fails. Admin consoles
  open in a new tab, because their sign-in cannot run inside an Atrium window,
  and the dock's label stays open while the pointer crosses to its admin link.
- **The Atrium offers its platforms** — when the plan lookup was refused,
  the page repeated it without end and never showed its buttons. It now asks
  once.
- **A saved day or night theme is kept** — the office opened on the clock's theme
  whatever the operator had chosen: a saved `day` turned to night in the evening
  and a saved `night` turned to day in the morning. `ThemeProvider` now works out
  the theme from the choice and the clock instead of storing it apart, and no
  longer paints night for an instant when the page loads by day. A test compares
  it with the inline script at every hour and with every saved mode.
- **Opt-outs stop marketing email** — `send_marketing_email` asks PhyndCRM before
  each send and does not send to a person who opted out, withdrew consent or has
  not confirmed a sign-up, nor when PhyndCRM cannot be asked. An approval does
  not override it. The unsubscribe link is now signed for its recipient. A CRM
  task whose email was not sent ends as failed with the reason, instead of
  reporting it sent and logging it in PhyndCRM.
- **A change always rebuilds the services that ship it** — the production build
  looked at four of the fourteen Python packages, missed two of the Node ones,
  and ignored `pnpm-lock.yaml` and the other root files of the Node images, so a
  change to only the agent tools, or a dependency fix made only in the lockfile,
  waited until something else rebuilt the service. The rules now cover them, and
  a test checks the workflow's own step against the Dockerfiles, the uv
  workspace and the `package.json` dependencies.
- **A cancelled or failed deploy's changes go out with the next one** — each
  production build compared with the previous commit only, so the changes of a
  run cancelled in the queue were skipped. It now compares with the last deploy
  that finished, and builds every service when it cannot find one.
- **Labels on solid accent buttons read in both themes** — `bg-indigo-600
  text-white` in the office UI is the page ink on the green accent, 2.38:1 at
  night and 3.05:1 by day. Those labels now use `text-accent-fg`, and hover uses
  the new alias `--accent-hover` (`accent-400` at night, `accent-700` by day), so
  every solid accent button is at least 4.5:1 at rest and on hover. The pill
  buttons no longer fade on hover, which took them to 4.24:1 by day.
  `text-contrast.test.ts` computes the ratios from `globals.css`.
- **A task saved while Redis is down now runs once Redis is back** — tasks from
  A2A calls, invoice requests and gateway waves were saved as `pending` with no
  queue message, and the worker loop meant to pick them up could not see them:
  it named no organization, so row security hid every task. They now keep their
  message in `swarm_task_outbox` like every other dispatch, and the worker
  publishes it. That loop is removed, because a task-board card is also
  `pending` and must never run. A task published late is now marked `queued`.
  Tasks already `pending` without a message are left as they are. See
  `docs/RUNBOOK.md` → Tasks Saved While Redis Was Down.
- **Small text in the office reads at 4.5:1 or more in both themes** — grey
  labels, placeholders, labels on red and green buttons, green text by day and
  the tinted chips, toasts and diffs fell as low as 1.1:1. Text, tints and fills
  now take separate values from the theme: status hues get a dark text step and a
  pale tint by day, `text-slate-500` is the faintest grey that reads, and the new
  `text-solid-fg` is the label for a solid status fill. `data-theme="night"` on
  an element pins a surface that stays dark by day. `PixelButton` keeps its label
  colour, which its text size used to remove. The admin app looks the same.
  `text-contrast.test.ts` measures every class string of the office and
  `packages/ui`.
- **Campaigns dashboard: long posts and old waiting posts** — Handoff & Feedback
  cut a post to the platform's limit without room for the disclosure line, so it
  failed when sent. It now says how much to shorten and queues nothing. Scheduled
  Posts also shows posts still in the queue that are older than the latest 50.
- **Queued posts show what they say before anyone approves them** — the
  Scheduled Posts tab showed the platform and time only. It now shows the text,
  account and destination as the worker sends them, and offers Approve and Deny
  only to organization administrators, the people the API accepts. A failed load
  or a refused decision says so instead of showing an empty list or nothing.
- **Office pages no longer fail hydration now and then** — the root layout
  imported the theme's inline script from a `'use client'` module, so the server
  sent a reference to a JavaScript chunk instead of the text. When the chunk was
  not there yet, React threw error 418 and rendered the whole page again. The
  script now lives in `lib/theme-init.ts`, and a test stops server files from
  importing plain values from client modules.
- **Office pages reach API routes that end in a slash** — Next removes the slash
  from `/api/v1/schedules/` and similar routes, and the browser cannot follow
  the redirect that comes back. The proxy now asks again with the slash, always
  at its own fixed address.
- **A deploy no longer depends on the migration job's retries to reach the
  database** — the database can refuse a new pod for its first seconds, and
  the `nexus-api-migrate` job connected right away, so its first attempt could
  fail and use up one of its two retries. `alembic` now retries the connection
  inside the pod for up to `MIGRATION_DB_WAIT_SECONDS` (120 in the job, 0
  elsewhere). A wrong password or a missing database still fails at once.
- **Deleting an artifact, creating a tenant identity and invoice webhooks keep
  their activity event** — the event was written after the change had been
  committed, when row-level security no longer knows the organization, so it was
  refused and the request answered 500 although the change was saved. A webhook
  sender then retried a delivery that could not succeed. The change and its event
  are now one commit, in the artifact and tenant-identity routes and in the
  Dhanam and direct Stripe webhooks.
- **The direct Stripe webhook accepts the events it handles** — the installed
  `stripe` library no longer returns dicts, so every handled event answered 500.
  This path is off while `BILLING_VIA_DHANAM` is true.
- **One bad schedule no longer stops the others** — the worker handles each
  schedule in its own savepoint, and logs and skips one it cannot read or queue.
- **Approving or denying a command, and posting a decision, save under row-level
  security** — each writes rows of an organization the caller's token does not
  name, which the strict policies refuse on the request's own session, so the
  routes answered 500. `/api/v1/command-approvals/{id}/approve` and `/deny` now
  save the resolution first, then the decision and the event in sessions of
  their own organization; `POST /api/v1/hitl/decisions` writes as the
  organization its body names.
- **A key that is not expected yet no longer marks Selva as Degraded** — the
  ExternalSecret `selva-anthropic-tenant-e6cb` fails to sync by design until the
  tenant's key exists, which held the Argo CD Application at Degraded since
  2026-12-11 and would have hidden a real failure. It now carries
  `argocd.argoproj.io/ignore-healthcheck`, to be removed when the account is
  switched on (`docs/PROVIDER_CREDIT_GRANTS.md`).
- **The `command_approval_requests` table exists** — no migration ever created
  it, so command approval requests were never stored and the
  `/api/v1/command-approvals` routes answered 500. Migration 0046 creates it,
  with `status` stored as the enum's value in a VARCHAR.
- **Human-approval decisions can be stored on Postgres** — `HitlDecision.outcome`
  and `HitlConfidence.tier` wrote the enum member's name (`APPROVED_CLEAN`)
  while the database enums hold the values (`approved_clean`), so every insert
  failed. The models now write the values. CI also compares the models' tables,
  columns and enums with a database built by `alembic upgrade head`.
- **The human-approval dashboards show every organization's rows to platform
  administrators** — `GET /api/v1/hitl/confidence` and `/api/v1/hitl/decisions`
  read in a session scoped to the organization in the caller's token, so
  row-level security left them empty for an administrator signed in under
  another one. They now read as `platform`. Who may call them does not change.
- **The `schedules` table exists** — no migration ever created it, so the
  worker's schedule materializer failed every minute with `relation "schedules"
  does not exist`. Migration 0045 creates it. `Schedule.action` is now stored as
  the enum's value (`social_post`) in a VARCHAR, which is what the materializer
  filters on; the model's previous mapping stored the member name.
- **`enclii.yaml` hostnames** — each one uses `name:`, the key Enclii reads, and
  the service documents are named like the Kubernetes Services that answer them
  (`nexus-api`, not `selva-nexus-api`). Image names do not change.
- **A2A task routes take a verified caller and an intake switch** —
  `tasks/send`, `tasks/sendSubscribe` and `tasks/{id}` now require a verified
  bearer token (`auth.require_a2a_caller`; guest and demo accounts refused)
  and `A2A_INBOUND_ENABLED=true`, which defaults to off and answers 503. The
  AgentCard stays public. `create_a2a_router` now refuses to mount task
  handlers without `task_dependencies` unless the host passes
  `allow_anonymous_tasks=True`, so intake cannot be mounted without a caller
  check by accident.
- **oauthlib 4.0.1 and postcss-selector-parser 6.1.6; six scan exceptions
  removed** — oauthlib 3.3.1 → 4.0.1 fixes CVE-2026-49264, CVE-2026-49265,
  CVE-2026-49272 and CVE-2026-118669. tweepy 4.17.0 (`selva-tools[x]`, in no
  image) still declares `oauthlib<4`, so the floor is a uv override.
  postcss-selector-parser 6.1.2 → 6.1.6 (Tailwind 3, build-time) fixes
  CVE-2026-104844 and CVE-2026-144684. The braces advisory (CVE-2026-93687) was
  withdrawn on 2026-10-23. `.trivyignore` keeps only the orjson entries.
- **npm advisories CI's scan does not report** — vite 7.3.8, vitest 4.1.12,
  undici 7.30.1, hono 4.13.26, @hono/node-server 2.1.6, fast-uri 3.1.9,
  qs 6.16.1, ip-address 10.7.4, postcss-selector-parser 7.1.8, glob 13.0.7,
  semver 6.3.2 and 7.8.6, terser 5.51.3 and @babel/core 7.29.7. jsdom 24 and 25
  → 29.1.1, the test DOM, which brings parse5 8.1.1. The pnpm overrides
  involved now set a floor instead of an exact version. Still open, all medium:
  minimatch 9 and 10 and one glob 13 advisory, fixed only in majors their
  parents do not accept (`AGENTS.md` → Dependency notes).
- **dnspython 2.9.0; oauthlib device-grant advisory recorded** — dnspython
  2.8.0 → 2.9.0 (CVE-2026-114605), with a `dnspython>=2.9.0` uv constraint so
  it cannot regress; it is reached only through `atproto`
  (`selva-tools[bluesky]`). oauthlib CVE-2026-49272 (GHSA-3jp2-3mrg-2vxc)
  joins the oauthlib block in `.trivyignore`: it is fixed only in 4.0.0, which
  tweepy 4.17.0 still caps out, and it lies in the server-side device-code
  token endpoint, which nothing here hosts. Expires 2026-12-31 like its
  siblings. (#349)
- **Staging jobs skip while staging is retired** — staging was retired on
  2026-10-18. `staging-deploy.yml` already runs only while the repository
  variable `STAGING_ENABLED` is `true`; its header and skip notice now say so.
  The scheduled voice-mode smoke (whose default target is staging) now uses
  the same switch; a manual dispatch still runs.
- **Python packages with patched medium and low advisories** — langgraph
  1.2.14, langgraph-sdk 0.4.6, langgraph-checkpoint-postgres 3.1.3,
  opentelemetry-api 1.45.2 and pygments 2.20.0, each with a uv constraint so
  it cannot regress. They bring langgraph-checkpoint 4.3.0, langchain-core
  1.4.7 and the matching OpenTelemetry SDK and exporter. Checkpoints written by
  the previous versions load and resume on these, and the reverse, so a
  rollback can pick up paused tasks.
- **Voice-mode smoke no longer passes with failed checks** — its step piped
  the script into `tee` without `pipefail`, so the job took `tee`'s exit
  status and stayed green while every check failed (since 2026-10-18 every
  check hit a 502).
- **Staging smoke names a down host** — `scripts/verify-campaign-path.sh` reads the
  OpenAPI status code. A non-200 answer (since 2026-10-18 every staging host
  answers a Cloudflare 502) now fails once with the HTTP code and "host down
  or unreachable (not a sync lag)" instead of six "route missing — image may
  not have synced yet" lines and Python JSON tracebacks.
- **Phygital tools call real service routes** — `generate_parametric_model`
  renders an existing Yantra4D project through `POST /api/render`, and
  `run_dfm_analysis` runs Yantra4D's thickness and overhang analyses
  (`POST /api/projects/<slug>/analyze/{thickness,overhang}`) and says they use
  the project's latest render. `create_work_order`, which posted to a route
  Pravara-MES does not serve, is replaced by the read-only PLATFORM tool
  `get_production_order_status` (`GET /v1/orders/:id`): production orders reach
  Pravara-MES when a person orders a Cotiza quote. Every phygital request
  carries the service token and none is sent without one; Pravara reads use
  `PRAVARA_MES_API_TOKEN`, then `SELVA_PRAVARA_SERVICE_TOKEN`, then
  `SELVA_SERVICE_TOKEN`. The called routes are vendored with their source
  commits in `packages/tools/tests/fixtures/phygital_routes.json` and checked
  by tests.
- **Cotiza quote path** — `generate_quote` without a `project_slug` now posts
  to `POST /quotes/from-yantra4d`, the path Cotiza serves (its Nest controller
  is `quotes` and the API sets no global prefix), instead of
  `/api/v1/quotes/from-yantra4d`.
- **`inventory_check` reads the Pravara-MES inventory route** — it calls
  `GET /v1/inventory` with the SKU as `search` and keeps exact SKU matches,
  sends the Pravara service token, sends nothing without one, and is now
  PLATFORM-audience. It previously called `/api/v1/inventory/check`, which
  Pravara-MES does not serve. The `warehouse` parameter is gone: Pravara-MES
  inventory has no warehouse dimension. Shared token helpers live in
  `selva_tools/builtins/service_auth.py`.
- **Wave 0 CI security** — bump `pyjwt` (≥2.13.0), `python-multipart`
  (≥0.0.30), and `starlette` (≥1.3.1) to clear Trivy CVE gates on `main`.
- **Prod health probes** — consent-ledger grant probe uses `current_user`
  by default (fixes 503 when legacy `selva` role absent); set
  `COLYSEUS_URL` in prod configmap and staging nexus-api patch for internal
  Colyseus health; extend `./scripts/verify-doc-truth.sh` with both checks.
- **Commercial GA CI restoration** — regenerated shared wire types, restored
  Ruff compliance, fixed workflow Python runner/safe-eval regressions, and
  pinned patched `fast-uri` / `picomatch` transitive versions for the Trivy
  filesystem scan. Evidence:
  `docs/SESSION_2026-06-05_COMMERCIAL_GA_CI_RESTORATION.md`.
- **Commercial GA Wave 0 correctness** — gateway auto-dispatch now carries
  tenant headers and uses API-supported graph types; Colyseus service-token
  agent sync carries tenant context; streaming inference applies budget
  preflight and safe pre-token fallback; campaign email scheduling no longer
  uses `campaign@example.com`; approvals return/consume `agent_name`; memory
  store async count/vector compatibility is fixed.
- **CI Wave 0 scope** — CI now uses `pgvector/pgvector:pg16`, enables the
  `vector` extension, runs Wave 0 Python regressions, and documents non-PR
  suites with owners in `docs/CI_TEST_SCOPE.md`.
- **Staging Argo reconcile** — `scripts/reconcile-staging-argocd.sh` prunes backup
  stack excluded from overlay and syncs via Enclii; `DHANAM_WEBHOOK_SECRET` is
  optional in staging nexus-api patch so rollouts do not block before Dhanam wiring.
- **`scripts/verify-campaign-path.sh`** — OpenAPI path checks + GET auth probes
  (bare POST no longer false-passes on CSRF 403). Staging deploy smoke polls
  until Phase 2.5 routes appear.

### Added
- **[Commercial GA Remediation Plan](docs/COMMERCIAL_GA_REMEDIATION_PLAN_2026-06-04.md)** —
  platform-wide no-go gates, Wave 0 correctness hardening, evidence checklist,
  and implementation waves toward full commercial GA.
- **`scripts/verify-campaign-loop.sh`** — authenticated Phase 2 API loop soak
  (fixture at `scripts/fixtures/staging-smoke-pack.json`); skips when
  `AUTH_TOKEN` / `STAGING_CAMPAIGN_TEST_TOKEN` unset.
- **`prepare_social_post_schedule_payload`** — `POST /api/v1/schedules/` with
  `action=social_post` auto-injects JWT `org_id` and validates platform fields
  for the worker schedule materializer.
- **`scripts/verify-campaign-path.sh`** — auth-gate smoke for Phase 2 campaign
  routes (wired into `verify-phase0-gates.sh --staging`).
- **Phase 2.7 Campaign Dashboard** — office-ui modal at `/office` → **Campaigns**
  (HUD + Dashboard panel): Tulana JSON import, campaign task lane, scheduled
  social HITL approve/deny, CRM handoff, Tulana feedback push, GA readiness badges.
  Components: `apps/office-ui/src/components/campaigns/`.
- **Schedule materializer** — worker job `schedule_materializer.py` bridges
  `schedules` cron rows (`action=social_post`) → `scheduled_actions` queue
  (runs every 60s alongside `social_post_executor`).
- **Campaign graph auto-schedule** — `schedule_social` node after `draft_copy`
  enqueues HITL-gated social cadence via `POST /api/v1/campaigns/schedule-social`
  (disable with `auto_schedule_social: false` in task payload).
- **Phase 2.5 scheduled social enqueue** — `ScheduledActionRow` model,
  `POST /api/v1/scheduled-actions`, batch + HITL approve, and
  `POST /api/v1/campaigns/schedule-social` for Tulana cadence posting.
- **k6 load-test workflow** — `.github/workflows/load-test.yml` (`workflow_dispatch`).
- **`scripts/verify-dhanam-billing-path.sh`** — staging/prod Dhanam-first checks.
- **Phase 1.2 tier enforcement** — `resolve_org_daily_limit()` reads Redis cache then
  `tenant_configs.subscription_tier`; dispatch blocks `past_due`/`cancelled` subscriptions.
- **`POST /api/v1/campaigns/tulana-feedback`** — pushes campaign outcomes to Tulana
  buyer-signal API (Phase 2.6).
- **Dhanam-first billing sync** — `billing_sync.py` handles
  Dhanam-normalized subscription/invoice events; `POST /api/v1/billing/webhooks/dhanam`
  fail-closed without `DHANAM_WEBHOOK_SECRET`; direct Stripe webhook returns 503 when
  `BILLING_VIA_DHANAM=true` (default).
- **`POST /api/v1/campaigns/crm-handoff`** — HITL-gated Phynd CRM staging for
  approved Tulana campaign drafts (Phase 2.4).
- **`campaign` worker graph** — Tulana SKU planning lane + draft generation with
  `do_not_claim` guardrail scrubbing (Phase 2.2–2.3).
- **Phase 0 observability k8s wiring** — optional `selva-observability-secrets`
  env refs on all 6 Deployments + `observability-secrets-template.yaml` +
  `./scripts/verify-phase0-gates.sh`.
- **OTel gRPC exporter deps** on nexus-api and workers (activates when endpoint set).
- **Office UI Sentry release/source-map wiring** — `@sentry/nextjs`
  instrumentation, Docker BuildKit secret upload path, and staging/prod
  workflow build args for `selva-office-ui` releases.
- **Deterministic OTel trace verifier** — `scripts/verify-observability-trace.sh`
  now dispatches with a generated W3C trace ID and can poll direct
  Tempo/Grafana datasource proxy endpoints for that exact trace.
- **Strict Dhanam price-tier verifier** — `scripts/verify-dhanam-price-tier-map.sh`
  now validates canonical `starter` / `professional` / `enterprise` coverage
  from `infra/pricing/selva-tiers.json`, checks `PRODUCT_WEBHOOK_URLS`, and
  supports `--require-map`, `--require-webhook`, and `--require-all`.
- **Run 4b staging-load guardrail** — `infra/k8s/overlays/staging-load` pins
  `nexus-api` replicas/HPA to 2 for the load-test window, and
  `scripts/verify-staging-load-run4b-preflight.sh` blocks calibration until
  rendered and live staging prerequisites are satisfied.
- **Guarded DB restore drill** — `scripts/run-db-restore-drill.sh` wraps the
  Phase 0.5 backup/restore drill with non-production target guards and writes
  dated evidence under `docs/dr-drills/`; `scripts/verify-dr-drill-evidence.sh`
  makes the evidence check enforceable in strict Phase 0 gates.
- **Secret rotation schedule verifier** —
  `docs/secret-rotations/2026Q3-schedule.md` records the Q3 rotation window
  and `scripts/verify-secret-rotation-schedule.sh` makes Phase 0.7 schedule
  evidence enforceable.
- **`POST /api/v1/campaigns/import-tulana-pack`** — Tulana SKU pack validation,
  ranking, optional `dispatch_tasks` for `sku_campaign_planning` on the
  `intelligence` graph (Phase 2.1–2.2).
- **Staging KEDA pin** — `patch-keda-staging.yaml` sets workers `maxReplicaCount: 1`
  so RWO `selva-memory-pvc` does not Multi-Attach when KEDA scales past one pod.
- **[Autonomous Operations Program](docs/AUTONOMOUS_OPERATIONS_PROGRAM.md)** — canonical
  north-star plan (Phases 0–6): operational foundation, live revenue loop, Tulana
  campaign orchestration, phygital E2E, compliance-grade platform, multi-tenant GTM,
  autonomy graduation. Cross-linked from ROADMAP, OPERATOR_BACKLOG, README,
  ECOSYSTEM, llms.txt, RFC index, and Tulana campaign contract.

### Changed
- **Roadmap / Autonomous Program / Phase 0 docs** — commercial GA readiness now
  explicitly includes cross-service tenant propagation, gateway dispatch
  contract correctness, live placeholder cleanup, and Run 4b threshold evidence.
- **Staging/prod Dhanam wiring** — nexus-api gets `DHANAM_WEBHOOK_SECRET` + staging
  `DHANAM_API_URL=https://staging-api.dhan.am`; secrets template documents bootstrap key.
  scorecard links north-star gap to AUTONOMOUS_OPERATIONS_PROGRAM.
- **OPERATOR_BACKLOG.md** — Tier 1–3 mapped to Program Phase 0; reading order updated.
- **docs/rfcs/README.md** — index for RFCs 0018–0021 and phygital quote-truth contract.

## [2.5.0] - 2026-07-19

> Monetization spine + engagement UI. Thirteen PRs (#232–#246) closed the
> "can meter but cannot collect" gap: Selva now has a complete, wired
> revenue loop — a First-Peso checkout (`/pricing` + `POST /billing/checkout`,
> flip-on-ready), a one-click upgrade moment on the dispatch 402, and
> metered agent-hours accrual for the Tulana-priced SKU. The compute-token
> HUD meter now reads real `/billing/tokens` data (was hardcoded to a fake
> zero). Also hardened two public surfaces (the `/metrics` API-surface map
> and the `www.` apex split) and shipped four E1 engagement surfaces
> (space roster, welcome tour, ⌘K palette, office-size onboarding with a
> live procedural preview). Remaining gap stays concentrated in
> operator-gated items — migrations 0040/0041 still need applying in prod
> (auto-migration hook PR #238 is **open, not merged**), the budget gate is
> still unset, and real collection is gated on Dhanam's checkout endpoint
> and a Tulana usage reporter — tracked in
> [docs/OPERATOR_BACKLOG.md](docs/OPERATOR_BACKLOG.md).

### Added

- **M1 First-Peso checkout** (#235) — the missing cash register.
  `DhanamClient.create_checkout()` + `POST /billing/checkout` (real call
  when Dhanam's endpoint exists, else a clean `501 "not_configured"` —
  flip-on-ready), `GET /billing/tiers`, a `useCheckout` hook, and a public
  `/pricing` page. Replaced the old dead `mailto:` bundle CTAs. M1.5: wired
  the HUD compute-token meter to real `/billing/tokens` data (it was
  hardcoded to a fake `{used: 0, limit: 10000}` — a truthfulness bug on the
  money surface).
- **M2 upgrade moment** (#236) — the dispatch endpoint already hard-blocks
  at the plan's compute budget with a 402, but the UI showed a raw error.
  All three dispatch-budget 402s now carry a structured
  `{code: "budget_exhausted", message}` detail; `useTaskDispatch` detects it
  and opens a one-click `UpgradeModal` (reuses the M1 checkout). The
  highest-intent conversion moment is now monetized.
- **M3 metered agent-hours** (#237) — Selva's WTP-validated SKU (Tulana
  packs 85/170/255 MXN/hr) had a rate lookup but zero accrual. Added the
  `AgentHoursLedger` model + **migration 0040**, `accrue_agent_hours`
  (fail-safe, idempotent, unique-per-task, tz-safe) wired into the
  task-completion PATCH, and `GET /billing/agent-hours`. Tulana reporting
  deferred (operator/endpoint dependency).
- **Office-size persistence** (#246) — `TenantConfig.office_size` column +
  **migration 0041** + `GET`/`PUT /onboarding/office-size` (advisory, never
  gates access).
- **E1 — persistent space roster** (#240) — a persistent left-rail roster of
  humans AND AI agent-citizens with presence dots + status chips.
- **E1 — first-run welcome tour** (#241) — a 4-step activation tour with a
  progress bar, shown once.
- **E1 — ⌘K command palette** (#243) — global search over people, agents,
  and quick actions (native, no `cmdk` dependency).
- **E1 — office-size onboarding** (#245) — an office-size onboarding step
  with a live procedurally-generated office preview (the first real consumer
  of the previously-orphaned `@selva/map-gen` WFC generator) plus a
  size→tier upsell CTA.

### Fixed

- **`/metrics` leaked the internal API surface** (#233) — the endpoint was
  publicly scrapable and exposed every route path + method + error rate.
  Now guarded: requests bearing the Cloudflare tunnel's edge headers
  (public) get `404` unless they present the service token; in-cluster
  Prometheus scrapes (no CF headers) pass unchanged, so ServiceMonitors need
  no change.
- **`www.selva.town` served a duplicate apex** (#234) — now 301-redirects to
  `selva.town` (preserving path + query), fixing the SEO/cookie split.
- **`OutboundIdentityForm` blur-test CI flake** (#232 / #244) — a
  long-standing CI-only flake in the blur validation test. #232 was an
  incomplete first attempt; #244 fixed the real cause (an identity-GET reset
  race) by retrying the whole type→blur→assert in one `waitFor`.

### Changed

- **Wire types regenerated** (#239) — regenerated shared wire types for the
  M3 `GET /billing/agent-hours` endpoint.

### Operator todo list (gating items not in this release)

- **Apply migrations 0040 AND 0041 in prod.** The deploy pipeline still does
  not auto-run migrations. An ArgoCD PreSync migration hook (PR #238) is
  **open, not merged** (blocked on a live Kyverno dry-run pending an
  SSH-tunnel outage). Until #238 merges, each new migration needs a manual
  `alembic upgrade head`.
- Arm the inference budget gate (`BUDGET_GATE_ENABLED`) — still unset in all
  manifests; no inference spend cap yet. Arm after a staging smoke.
- Actual revenue collection is gated on Dhanam's `/billing/checkout` endpoint
  existing (M1 is flip-on-ready) and a Tulana usage reporter (M3).
- Fix per-product AI attribution — shared-token callers still collapse to
  `org_id='platform'`, `caller='service:worker'`.
- Prior 2.4.0 operator items remain: wire the manual prod deploy gate, wire
  OTel/Sentry on `inference-gateway`, enable branch protection on `main`,
  resolve the PUBLIC-repo state, and create the missing RFC 0031 / 0034
  files.

## [2.4.0] - 2026-07-18

> RFC 0034 metering + realtime-office stabilization. Seven PRs (#222–#229)
> closed three silent revenue/liveness bugs (USD usage ledger accruing
> zeros, streaming inference unmetered, virtual office never joinable in
> prod), unblocked 5-day-red `main`, fixed a 28h staging crashloop, and
> shipped the new tropical solarpunk day/night UI foundation. The office
> demo is now **verified end-to-end in prod** on `selva.town/demo`
> (Room + API green, DemoSimulator agents narrating in chat). Remaining
> gap stays concentrated in operator-gated items (budget gate, prod deploy
> gate, observability on the new gateway) tracked in
> [docs/OPERATOR_BACKLOG.md](docs/OPERATOR_BACKLOG.md).

### Added

- **`inference-gateway` production Deployment** (RFC 0034 P2) — the
  extracted, sole home of the `/v1` inference proxy, running 2 replicas
  in the `selva` namespace. Selva now runs **7 Deployments** (admin,
  colyseus, gateway, inference-gateway, nexus-api, office-ui, workers) —
  earlier docs that say "all 6 Deployments" undercount. Note: the new
  `inference-gateway` currently lacks OTel/Sentry observability wiring —
  tracked as an open item in OPERATOR_BACKLOG.
- **Tropical solarpunk day/night UI foundation** (#227) — new theme
  foundation plus a Gather-style pre-join A/V screen; live in prod. The
  theme resolves day/night from the local clock.

### Fixed

- **USD usage ledger accrued zeros** (#222) — the RFC 0034 usage ledger
  had recorded zeros since it shipped: providers emit
  `input_tokens`/`output_tokens` but the proxy read
  `prompt_tokens`/`completion_tokens`; worker metering POSTs were
  unauthenticated (401-dropped); billing routes trusted body `org_id`
  (cross-tenant read/write). Fixed: `_normalize_usage()` accepts both
  key styles, worker metering sends auth headers, and billing endpoints
  derive org from the caller (mismatch → 403).
- **Streaming inference unmetered** (#229) — the proxy returned the
  `StreamingResponse` before recording usage, so all streamed inference
  was billed at zero. Fixed: providers report stream-end usage via an
  `on_usage` callback (anthropic `message_start`/`message_delta`, openai
  `stream_options.include_usage`, ollama done-object counts); the proxy
  writes the ledger in a `finally` block via a fresh `tenant_session`.
- **Virtual office never joinable in prod** (#223) — colyseus pre-listened
  Express so `/matchmake/*` routes were never mounted (`server.listen()`
  binds them), the package trio was impossible (core 0.17 + schema v2 +
  client 0.16), and the client never sent its auth token on join. Fixed:
  `createServer(app)` + `server.listen()`, aligned to `@colyseus/core`
  0.16 + `@colyseus/schema` v3 matching the 0.16 client, and `useColyseus`
  now forwards the janua-session token. **Verified end-to-end in prod** on
  `selva.town/demo` 2026-07-18 (Room + API green, DemoSimulator agents
  narrating in chat).
- **`main` red 5 days + HIGH CVE bump** (#224) — PR #219 merged past
  failing checks (`main` has no branch protection). Fixed the draft-only
  governance conflict: X/LinkedIn direct-post tools now ship **dark**
  (absent from the tool registry until `SELVA_X_POST_ENABLED` /
  `SELVA_LINKEDIN_POST_ENABLED` are armed, not merely disabled at call
  time). Ratcheted mypy back to 0, regenerated wire types, and bumped
  `mcp` 1.27.0 → 1.28.1 (CVE-2026-52869 / 52870 / 59950, all HIGH).
- **Staging nexus-api 28h crashloop** (#225) — PR #220 added a
  `secretKeyRef` named `selva-secrets` (a prod-only secret name) with no
  staging remap, leaving staging nexus-api in `CreateContainerConfigError`
  for 28h. Fixed by remapping `DHANAM_CATALOG_APPLY_SECRET` to
  `selva-staging-secrets` in the staging overlay. Staging nexus-api now
  1/1 Running.
- **Dhanam billing webhook had no replay protection** — unlike the Stripe
  handler (signed-timestamp tolerance), the Dhanam webhook verified HMAC
  but not freshness, so a re-delivered `subscription.deleted` could
  downgrade a paying tenant and a re-delivered `invoice.paid` could clear
  a real overage counter. Added a first-write-wins idempotency guard keyed
  on the event id (Redis `SET NX EX`, 24h TTL); duplicates return
  `{"status": "duplicate"}` without re-running billing state. Fails open if
  Redis is unreachable.

### Operator todo list (gating items not in this release)

- Arm the inference budget gate (`BUDGET_GATE_ENABLED`) — unset in all
  manifests, so there is no inference spend cap yet. Arm after a staging smoke.
- Wire the declared Pattern B manual prod deploy gate. Today the legacy
  direct-to-prod pipeline (`deploy.yml` on every `main` push →
  `infra/k8s/production` → ArgoCD auto-sync) is the live path;
  `rollback-prod.yml` writes to `infra/k8s/overlays/production`, which
  ArgoCD does not watch.
- Wire OTel/Sentry on `inference-gateway` (RFC 0034 P2) — the extracted
  gateway has no observability yet.
- Enable branch protection on `main`.
- Fix per-product AI attribution — shared-token callers collapse to
  `org_id='platform'`, `caller='service:worker'`.
- Resolve the PUBLIC-repo state vs
  `docs/PUBLIC_REPO_SANITIZATION_OWNER_DECISION_2026-06-01.md`
  ("blocked, not sanitized").
- Create the missing RFC files `docs/rfcs/0031` and `docs/rfcs/0034` —
  both are cited by merged PRs but do not exist under `docs/rfcs/`
  (documentation debt).

## [2.3.0] - 2026-05-04

> Production-truthfulness sprint. 24 PRs in 24h closed every in-repo
> Phase 1, Phase 2, and Phase 3 item that didn't require an operator
> decision. Estimated platform stability moved from ~58% (start of
> session) to ~85% (end). Remaining gap is concentrated in
> operator-gated infra (OTel + Sentry vendor wiring, AUDIENCE_FILTER
> flip, Stripe price→tier map, backup drill execution) and longer-arc
> architecture (per-tenant data residency, multi-region failover, CDC
> audit topic — all RFCs landed).

### Added

#### Persistence + correctness
- **Real PostgresSaver lifecycle** (#123) — closes the silent
  state-loss bug where every worker pod was using `MemorySaver`
  because `PostgresSaver.from_conn_string` is a `@contextmanager`
  not a factory. Now opens a `psycopg_pool.ConnectionPool` (min=1,
  max=4) wired into `PostgresSaver(conn=pool)`. Worker pod restart
  mid-graph now resumes from a real checkpoint instead of restarting
  from scratch. `close_checkpointer()` wired into the graceful drain.
- **`tenant_session(org_id)` helper** (#126) — closes 5 RLS Phase 1.5
  break sites that opened `async_session_factory()` directly without
  setting `app.current_org_id`. Audit middleware, A2A bridge
  helpers, WS initial-batch handlers all migrated. Required
  prerequisite for strict mode.
- **RLS strict mode** (#134, migration 0028) — drops the
  `IS NULL OR = ''` permissive escape hatch from migration 0025's
  policies, applies `FORCE ROW LEVEL SECURITY` on all 18 tenant
  tables, adds `app_admin` BYPASSRLS role, ships `admin_session()`
  helper for cross-tenant ops endpoints, adds
  `GET /api/v1/health/rls-status` for runtime verification.

#### Audit + observability
- **Audit-trail completeness** (#130, #131, #133) — closes 37 of 37
  mutation sites identified in `docs/AUDIT_TRAIL_GAP_ANALYSIS.md`
  across 14 routers (tenants, swarms, agents, workflows,
  marketplace, maps, calendar, schedules, hitl_confidence,
  departments, tenant_identities, artifacts, command_approvals,
  approvals.bulk_expire). New `bulk_expire` endpoint added.
- **W3C trace context propagation** (#137) — `opentelemetry.propagate`
  extract on FastAPI server side, inject on worker→nexus-api hops via
  `selva_workers.auth.get_worker_auth_headers()`, inject on outbound
  HTTP from tools via `_build_safe_request_kwargs`. Stays no-op when
  OTel exporter is unset (operator-gated). 18 new tests pin the
  contract.
- **SLO definitions** (#129) — three-tier endpoint classification with
  per-tier latency / error / availability targets, multi-window
  multi-burn-rate alert specs (Google SRE Workbook ch.5), separate
  task-level SLIs (success rate ≥95% / 7d, DLQ <5 sustained, approval
  queue p95 <2h), quarterly review cadence, per-PR adoption checklist.
- **SLO recording rules + alerts + Grafana dashboard** (#139) — 16
  Prometheus recording rules + 7 multi-window burn-rate alerts + 10
  Grafana panels in `infra/{prometheus,grafana}/`. promtool-validated.
  Becomes useful when OTel exporter is wired.

#### Compliance + ecosystem cohesion
- **Stripe webhook real handlers** (#116) — 5 events
  (`customer.subscription.{created,updated,deleted}`,
  `invoice.{paid,payment_failed}`) mirror state into `tenant_configs`
  via migration 0027 (`stripe_customer_id` UNIQUE+indexed). Refresh
  cached tier limits + emit billing events. 22 regression tests.
  **Operator gate**: populate `STRIPE_PRICE_TO_TIER_MAP` from Stripe
  Dashboard before flipping `FEATURE_STRIPE_MXN_LIVE=true`.
- **`email_inbound` webhook hardening** (#122) — 15/15 webhook
  handlers now fail-closed. Provider-agnostic allow-list pattern via
  `_require_inbound_allowlist`. Trust signal documented.
- **Pricing source-of-truth** (#135) — Tulana decision doc → JSON →
  loader pattern. Canonical data in `infra/pricing/selva-tiers.json`
  (schema-validated). `apps/nexus-api/nexus_api/billing_tiers.py`
  refactored to load from JSON with same exported names + same
  fallback semantics. CI drift gate
  (`tests/test_pricing_codification.py`) catches loader / JSON /
  CLAUDE.md / fallback disagreement.

#### Operator surface
- **Idempotency-Key dependency + adoption** (#127, #141, #142) —
  `Depends(get_idempotency_context)` on 10 mutation endpoints (4
  Tier 1: `dispatch`, `approve`, `deny`, `voice-mode`; 6 Tier 2:
  `marketplace.install`, `calendar.connect`, `maps.create`,
  `maps.import`, `workflows.create`, `workflows.import`).
  Org-scoped Redis cache, 24h TTL, graceful Redis-down degradation.
  53 regression tests across the helper + adoption.
- **Secret rotation tool + policy** (#138) — `scripts/rotate-secret.sh`
  rotates `WORKER_API_TOKEN` / `CONSENT_LEDGER_SIGNING_SECRET` /
  `COLYSEUS_SERVICE_TOKEN` atomically (K8s Secret patch + rolling
  restart + per-pod env verification). `docs/SECRET_ROTATION_POLICY.md`
  defines quarterly cadence + procedure + rollback. Smoke tests in
  `tests/scripts/`. Bash 4+ required (Linux CI ok; macOS dev needs
  brew bash).
- **`reap-stale` tenant-scoping fix** (#114) — was silently scoped
  to one org via the Phase 1 RLS escape hatch (always reaped only
  `org_id="default"`). Now role-gated to service/worker/platform/admin
  and explicitly resets `app.current_org_id` to bypass tenant RLS.
  11 regression tests.

#### Resilience
- **`_cleanup_stale_worktrees` OSError fix** (#113) — surfaced by
  PR #112 coverage push. Worker startup no longer crashes on stale
  NFS / dead-symlink / permission-denied worktrees.
- **`Idempotency-Key` org-scoped Redis cache** prevents cross-tenant
  cache leak and method+path scopes prevent same-key-different-op
  conflation.

#### CI + type safety
- **Workers mypy 14 → 0** (#115) + **Packages mypy 129 → 0** (#117,
  #118, #125) — three trees pinned at `MAX_MYPY_ERRORS=0` (nexus-api
  was already 0). 14+ latent silent-failure bugs surfaced and fixed
  along the way: `InferenceProvider.stream` async-vs-async-generator
  signature mismatch (every streaming caller broke at type check),
  `agent.py` `call_llm` wrong-shape + missing-await + nonexistent
  `.content` (silent fallback every workflow run), 3 SDK examples
  using dict indexing on pydantic models (would crash on first run),
  `meeting_scheduler.py` loop variable shadowing an `except ValueError
  as e`, `selva_tools/approval.py` non-existent `AsyncSessionLocal`,
  calendar tools API mismatches, operations.py dead Dhanam branch,
  router pydantic ValidationError on prompt-cache hit, subgraph
  uncompiled-graph `.invoke()`, missing awaits in agent learning
  loop.
- **CI test-py + wire-types-drift gates restored** (#121) — both
  silently red on every commit for a week+. test-py needed
  `ENVIRONMENT: development` so Settings validators wouldn't reject
  dev defaults; wire-types needed regeneration after PR #114 + #116
  changed FastAPI route docstrings.
- **Workers `__main__.py` coverage 42% → 96%** (#112) — 47-test
  task lifecycle suite. Surfaced + flagged-as-xfail (later fixed in
  #113) the OSError swallow bug.

### Architecture (RFCs landed, implementation tracked)

- **RFC 0018 — A2A external-tenant model** (#136) — closes the
  synthetic `org_id="a2a-external"` smell. Migration 0029 scaffolds
  `external_a2a_callers` table; bridge cutover deferred to
  follow-up PR per RFC Phase D.
- **RFC 0019 — Cross-service CDC audit topic** (#140) — Postgres
  CDC (Debezium → Kafka → audit topic) replaces the manual
  `emit_event_db` discipline. 4-phase 10-week migration. Operator
  decisions blocking start: Kafka cluster ownership, ~$300-800/mo
  cost approval.
- **RFC 0020 — Per-tenant data residency for SAT-bound tenants**
  (#144) — hybrid Pattern A (dedicated MX-region cluster for
  SAT-bound) + Pattern C (gateway-routed shards for everyone else),
  driven by `tenant_configs.data_residency_region` ENUM. Phased
  migration. Implementation blocked on operator cluster-provisioning
  decision.
- **RFC 0021 — Multi-region failover** (#144) — active-passive
  (warm standby, ~30min RTO) for next 12 months → active-active in
  Q1 2027 once regional infrastructure matures through quarterly
  drills. Active-active multi-master rejected upfront. Implementation
  blocked on RFC 0020's cluster topology decisions.

### Compliance + ecosystem cohesion (post-#143 additions)

- **Per-period consent ledger key tracking** (#145) — closes
  the §6 limitation in `docs/SECRET_ROTATION_POLICY.md`. Migration
  0030 adds `consent_ledger_signing_keys` table (key_version PK,
  partial unique index on `is_current=true`); `consent_ledger`
  rows carry `signing_key_version` FK so old rows verify under
  their original key forever. New
  `POST /api/v1/admin/consent-ledger/promote-key` endpoint
  (admin/platform role-gated) atomically retires old + inserts
  new key + emits `consent_ledger.key_promoted` audit event.
  `scripts/rotate-secret.sh consent-ledger-signing` updated to
  call promote-key FIRST then patch K8s Secret. Quarterly
  rotation cycle now safely includes this secret. 10 new tests
  + 30 existing consent/onboarding tests still green.

### Documentation

- **Audit trail gap analysis** (#124) — 38 routers / 53 mutation
  sites / 37 gaps catalogued (now closed via waves 1-3). Per-router
  table with suggested event types. Implementation guidance, test
  pattern, 3-week phased rollout estimate, LFPDPPP + GDPR
  compliance notes. Doc supersedes itself now that all 37 sites are
  closed.
- **RLS Phase 1.5 audit** (PR #107, pre-session) — six silent-break
  sites identified; reap-stale fixed (#114), 5 break sites migrated
  to `tenant_session()` (#126), strict mode landed (#134).
- **Load test scenario + runbook** (#128) — k6 100-concurrent-tasks
  scenario + per-metric calibration → production-config mapping +
  results template + quarterly cadence.
- **Observability vendor selection** (PR #109, pre-session) —
  Grafana Cloud Free→Pro recommendation for traces+logs+metrics;
  Sentry Team plan EU region recommendation. Operator decision
  pending.
- **AUDIENCE_FILTER rollout plan** (PR #109, pre-session) — synthetic
  exercise pre-launch; 48h soak when first paying tenant onboards;
  flip env var after.
- **Secret rotation policy** (#138) — quarterly cadence, procedure,
  rollback, audit, compliance (SOC 2 CC6.1, NIST SP 800-57 Part 1,
  MX LFPDPPP). §6 limitation closed by #145 — quarterly cycle now
  safely includes consent-ledger-signing.
- **CDC audit topic RFC** (#140) — see Architecture section.
- **CHANGELOG `[2.3.0]` + CLAUDE.md operator patterns** (#143) —
  this very entry, plus the "Patterns Added in v2.3.0" reference
  section in CLAUDE.md (idempotency adoption recipe,
  `tenant_session()` usage, RLS strict mode + `admin_session()`,
  PostgresSaver lifecycle, 5-item adoption checklist).
- **Data residency RFC #0020 + multi-region failover RFC #0021**
  (#144) — see Architecture section.
- **Wrap-up doc refresh** (this PR) — ROADMAP scorecard updated to
  2.3.0 baseline with 4 dimensions newly improved (per-period
  consent ledger key tracking → consent ledger integrity 90→95%;
  Audit trail in-Selva 80→100%; Architecture RFCs landed 1→5;
  Secret rotation 0→100%). Cross-service audit correlation added as
  separate dimension at 20% (RFC 0019 shipped, awaits Kafka
  provisioning). Top-line metrics updated: 32 Alembic migrations
  (was 25), 828 test files (was 794), 5 architecture RFCs.

### Operator todo list (gating items not in this release)

- Populate `STRIPE_PRICE_TO_TIER_MAP` env var from Stripe Dashboard
- Wire `OTEL_EXPORTER_OTLP_ENDPOINT` per the vendor selection doc
- Provision Sentry per-service DSNs
- Run a synthetic AUDIENCE_FILTER exercise + flip
  `AUDIENCE_FILTER_ENABLED=true` after 24-48h shadow-block soak
- Schedule first quarterly secret rotation
- Run the load-test scenario in staging
- Run a backup/restore drill in staging
- Decide Kafka cluster ownership for CDC RFC 0019

## [2.2.0] - 2026-04-17

### Added

- **Outbound Voice Mode**: Three legal sender modes — `user_direct`,
  `dyad_selva_plus_user`, and `agent_identified` — stored on
  `tenant_configs.voice_mode` (nullable; NULL means onboarding incomplete).
- **Append-Only Consent Ledger**: `consent_ledger` table (migration 0018)
  with UPDATE/DELETE REVOKEd from the `selva_app` role at the database
  level. SHA-256 signature replay verifiable via `compute_signature()`.
- **Onboarding Flow**: `/onboarding` full-page gate forces voice-mode
  selection before `/office` loads. `VoiceModeChangeModal` for later changes.
  `user_direct` requires explicit SB-1001 + CASL acknowledgement.
- **Tool Enforcement**: `SendEmailTool` and `SendMarketingEmailTool` refuse
  to send when `voice_mode` is NULL. `agent_identified` mode also verifies
  SPF/DKIM/DMARC alignment on `selva.town` (10-min TTL cache).
- **Compliance Research**: Clauses versioned `voice-mode-v1.0`. Coverage:
  Mexico LFPDPPP 2025, GDPR Art.7, CAN-SPAM, California BOT Act SB-1001,
  CASL Canada, LGPD Brazil.

## [2.1.1] - 2026-04-16

### Fixed

- **Dispatch Dedup**: `HeartbeatService` tracks recently dispatched lead IDs
  in a 24h-TTL map. Same lead cannot be dispatched twice in 24 hours.
- **Dispatch Cap**: `MAX_DISPATCHES_PER_TICK = 10` prevents cost explosion
  when CRM has many hot leads.
- **Payload Sanitisation**: Auto-dispatch uses explicit field pick instead of
  spread, closing playbook injection vector.
- **HITL Re-enabled**: Auto-dispatched CRM tasks now require approval with
  $50/day financial cap (was unbounded).
- **PII Scrubbed**: Task descriptions use `lead:<id>` not contact names; emails
  masked in logs.
- **Sender Lockdown**: `from_address` parameter removed from `SendEmailTool`.
  All emails use `EMAIL_FROM` env var — no agent-controlled sender forgery.
- **Events Auth**: `POST /api/v1/events` now requires Bearer auth.
- **Proxy Limits**: `max_tokens` capped at 32768; embedding input capped at
  256 items per request.

## [2.0.0] - 2026-04-15

### Added

- **Enterprise Mexican Market** (Sprints 1-7): KarafielAdapter (compliance),
  DhanamAdapter (billing + economic data), TezcaAdapter (legal), CrawlerAdapter
  (scraping).
- **Tools + Graphs**: 74 tools, 12 graphs (billing, accounting, sales,
  intelligence). 15 es-MX locale skills.
- **TenantConfig**: RFC validation, multi-tenant provisioning with 6 Mexican
  departments, daily task limits.

## [1.2.1] - 2026-04-14

### Fixed

- **Hub Client Test**: `test_hub_client.py` now uses `MagicMock` for httpx
  responses (sync) and `AsyncMock` only for the `get()` method.
- **selvatown.com Redirect**: 301 permanent redirect from `selvatown.com`
  (and `*.selvatown.com`) to `selva.town` preserving path and query string.

## [1.2.0] - 2026-04-14

### Added

- **Solarpunk Companions**: 5 companion sprites redrawn (cat with flower
  collar, dog with leaf bandana, bio-robot with moss patches, plant dragon
  with leaf wings, tropical parrot with solar feathers).
- **Solarpunk Emotes**: 9 emotes redrawn with solarpunk theme (leaf wave,
  sun thumbsup, flower heart, sunshine laugh, sprout think, leaf clap,
  solar fire, bioluminescent sparkle, herbal tea cup).
- **Animated Tiles**: 3 animated tile types (water shimmer, candle flame,
  grow-light pulse) with 4-frame cycles at 200ms intervals.
- **Agent Idle Animations**: 3 idle sub-states (breathing, look-around,
  stretch) cycling every 5s. Working head-bob, waiting-approval sway, error
  alpha reduction + red tint.

## [1.1.0] - 2026-04-14

### Added

- **Living Office Map**: Complete map generator rewrite. 4 department biomes
  (Tech Greenhouse, Library Garden, Market Garden, Zen Garden) radiating from
  a central atrium garden. Glass corridors, blueprint gazebo, 4 review
  stations, 2 dispatch stations, 3 spawn points.
- **Atmospheric Lighting**: Department ambient tints via ADD-blended overlays.
  5 skylight golden light pools with pulsing alpha + solar sparkle particles.
- **Solarpunk Agent Halos**: idle=moss green, working=solar gold, paused=wood
  tone, error=deep red.

## [1.0.0] - 2026-04-14

### Added

- **Solarpunk Palette**: Environment tokens overhauled to warm earth tones
  (wood, bamboo, moss). New "solarpunk" preset with tech-garden, market-garden,
  zen-garden, library-garden department biomes.
- **4-Direction Walk Cycles**: 12-pose avatar system (4 dirs × 3 frames).
  `AvatarCompositor` generates 384x32 spritesheets. FF6-style JRPG 1-2-1-3
  walk pattern at 8fps.
- **Solarpunk UI Tokens**: 17 Tailwind colors (wood, bamboo, moss, leaf, solar,
  sky, earth, glass, bloom, glow, sand). New CSS classes for panels, buttons,
  borders.
- **Particle Overhaul**: 6 new particle textures (leaf, petal, firefly, spore,
  sparkle, glint). Ambient dust replaced with floating leaves + fireflies.

## [0.9.0] - 2026-04-14

### Added

- **Mobile UX Polish**: Haptic feedback (`navigator.vibrate(50)`) on touch
  action buttons. Compact layout for screens <640px. `MobileNav` bottom tab
  bar visible only on touch devices. CSS safe area padding for notched phones.
- **Competitive Benchmark**: `docs/BENCHMARK.md` — feature matrices vs Hermes
  Agent, OpenClaw, Gather, WorkAdventure, CrewAI, LangGraph, MS Agent
  Framework. Platform stats, security posture, parity scorecard.

## [0.8.0] - 2026-04-14

### Added

- **Tool Expansion (40→54)**: 14 new tools across 5 categories: Email
  (SendEmail via Resend, ReadEmail), Calendar (Create/List), Database
  (SQLQuery, SQLWrite, DatabaseSchema), HTTP (HTTPRequest with SSRF
  protection, GraphQL, Webhook with HMAC), Documents (GeneratePDF, ParsePDF,
  MarkdownToHTML, GenerateChart).
- **A2A Protocol**: Agent-to-Agent interop package. AgentCard discovery via
  `.well-known/agent.json`, task exchange, SSE streaming. `A2AClient` for
  calling external agents and `CallExternalAgentTool` registered.

## [0.7.0] - 2026-04-14

### Added

- **Voice Mode (STT)**: `SpeechToTextTool` with OpenAI Whisper API
  integration. Voice API endpoints `POST /voice/transcribe` and
  `POST /voice/dispatch`. Meeting graph `transcribe()` node tries STT tool
  first, falls back to LLM.
- **LiveKit SFU Scaling**: Hybrid P2P/SFU proximity video. When player count
  exceeds `LIVEKIT_THRESHOLD`, server sends `mode: "sfu"` and LiveKit
  credentials on join. Client auto-switches from simple-peer to LiveKit
  Room with proximity-based track subscription.

## [0.6.0] - 2026-04-14

### Added

- **Screen Sharing Polish**: Quality presets (`auto`/`720p`/`1080p`) via
  `getDisplayMedia` constraints. System audio capture mixing system + mic
  tracks. Quality dropdown in `MediaControls.tsx`.
- **Iterative Skill Refinement**: `SkillRefiner._llm_refine()` loops up to
  `max_iterations=3` — refine via LLM, validate in sandbox, retry with
  error context. `RefinerMetrics` exposed via `GET /skills/refiner/metrics`.
- **PWA Support**: `manifest.json`, minimal service worker (cache shell,
  network-first, skip API/WS), `ServiceWorkerRegistrar` client component,
  PWA icons. Mobile "Add to Home Screen" now works.

## [0.5.2] - 2026-04-14

### Fixed

- **Skills Package**: Resolved dual-path collision — `pyproject.toml`
  `where=["src"]` was hiding the real `selva_skills/` root package.
- **Worker Settings**: Added missing `environment` field that was crashing
  validator with AttributeError on every instantiation.
- **Colyseus State Sync**: Moved megaphone and spotlight from module-level
  variables to `OfficeStateSchema` fields, eliminating cross-room race
  conditions.
- **Player-Not-Found Errors**: 9 Colyseus handler locations now send error
  messages instead of silently returning.
- **Dashboard Accessibility**: Added `aria-live="polite"` to MetricsDashboard
  stats container and DashboardPanel kanban area.

## [0.5.1] - 2026-04-14

### Fixed

- **K8s workers.yaml**: Fixed duplicate `env:` key that silently dropped
  `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY` and 3 other env vars.
- **Alembic Migration Chain**: Orphaned `0004_wave2_tables.py` renamed to
  `0014_wave2_tables.py` and chained after migration 0013.
- **Gateway SSRF Protection**: `_validate_webhook_url()` blocks private IP
  ranges, enforces http/https scheme, applied to all 17 webhook handlers.
- **Bare Exception Logging**: 16 silent `except Exception: pass` blocks across
  nexus-api routers and worker graphs now log with `exc_info=True`.
- **Docker Dev Parity**: Dev compose now uses `pgvector/pgvector:pg16` for
  production parity. Added coturn service for WebRTC TURN in development.

## [0.5.0] - 2026-04-14

### Added

- **Landing Page** (`/`): Server-rendered marketing page (hero, feature grid,
  how-it-works, footer). No auth, no game deps.
- **Demo Mode** (`/demo`): Sandboxed office with 8 simulated agents. Client
  generates unsigned JWT with `org_id: "demo-public"`. Colyseus filterBy
  isolates demo rooms.
- **DemoSimulator**: Cycles agents through idle → working → waiting_approval
  → idle every 12-15s. Auto-approves after 15s if no human action.
- **Route Restructure**: `/` → landing, `/office` → protected office (was
  `/`), `/demo` → public demo. Login default redirect changed to `/office`.

## [0.4.0] - 2026-03-16

### Added

- **Experience Recording**: Task outcomes stored in `ExperienceStore` (per-role,
  30-day temporal decay) and `MemoryStore` (per-agent). Score mapping:
  completed=1.0, denied=0.2, failed=0.0.
- **Reflexion**: LLM self-critique on failures (Reflexion NeurIPS 2023 pattern).
  Falls back to basic text when LLM unavailable.
- **Experience Injection**: Plan/implement/review prompts now include similar
  past experiences and agent memories.
- **Agent Performance Tracking**: 6 columns on `Agent` model
  (`tasks_completed`, `tasks_failed`, `approval_success_count`,
  `approval_denial_count`, `avg_task_duration_seconds`, `last_task_at`).
  `PATCH /agents/{id}/stats` accepts delta increments. Migration 0013.
- **Performance-Aware Dispatch**: Skill-based agent matching weighted by
  performance (30% performance, 70% skill overlap). New agents default to
  neutral 0.5.

## [0.3.1] - 2026-03-15

### Fixed

- **`test()` Node**: Uses shared `_run_async()` instead of
  `asyncio.get_event_loop()`, which crashed in ThreadPoolExecutor threads.
  `run_async()` consolidated into `graphs/base.py` (no duplicate
  implementations).
- **Worker Auth Hardening**: `WORKER_API_TOKEN` env var (default `dev-bypass`).
  `auth.py:get_worker_auth_headers()` centralizes all worker-to-API auth.
- **Org Config Bootstrap**: `make setup-org-config` copies template to
  `~/.selva/org-config.yaml`. Wired into `make dev-full`.
- **Enhanced System Prompts**: `prompts.py` provides repo-context-aware plan/
  implement/review prompts with strict JSON format instructions.
- **Docker Compose Compat**: `DOCKER_COMPOSE` Makefile variable auto-detects
  `docker-compose` (v1) vs `docker compose` (v2 plugin).

## [0.3.0] - 2026-03-15

### Added

- **Worker Concurrency**: `MAX_CONCURRENT_TASKS` env var (default 3).
  Semaphore-bounded `asyncio.create_task()` with graceful shutdown drain.
- **LLM JSON Retry**: `implement()` retries LLM up to 2 times on
  `JSONDecodeError`, re-prompting with error context.
- **Git Credential Isolation**: Token passed via subprocess env instead of
  `os.environ`.
- **Dispatch Rate Limiting**: Per-user sliding window via `MessageRateLimiter`
  on `POST /dispatch` (default 10 req/60s).
- **Inference Retry + Fallback**: `ModelRouter.complete()` retries primary
  once, then falls through to alternative providers.
- **Approval Audit Trail**: `responded_by` column on `approval_requests`
  (migration 0012). Populated from JWT `sub` claim.

## [0.2.0] - 2026-03-15

### Added

- **Guest Access**: Dedicated `/guest` join page with invite links, JWT-based
  guest tokens (via Janua), and per-endpoint permission gating (guests can
  observe but cannot dispatch tasks, approve/deny, or edit workflows).
- **Security Headers**: Content-Security-Policy header with configurable
  `csp_extra_sources`. Fixed `Permissions-Policy` to allow WebRTC camera and
  microphone for the app's own origin.
- **WebSocket Rate Limiting**: Sliding-window rate limiter for nexus-api WS
  endpoints and per-client message throttling in Colyseus (exempt: `move`,
  `webrtc_signal`).
- **Fire-and-Forget Retry**: Shared `http_retry.py` utility with exponential
  backoff (0.5s → 1s → 2s) and per-host circuit breaker (5 failures → 30s
  cooldown). Used by `task_status.py` and `event_emitter.py`.
- **Database Pool Tuning**: Configurable `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`,
  `DB_POOL_RECYCLE`, `DB_POOL_TIMEOUT` env vars. New `/api/v1/health/pool-stats`
  endpoint.
- **Environment Variable Validation**: Pydantic `@model_validator` on both
  nexus-api and worker `Settings`. Warns on insecure defaults in non-dev
  environments, validates URL formats at startup.
- **OpenTelemetry Foundation**: Optional tracing via `OTEL_EXPORTER_OTLP_ENDPOINT`
  env var. No-op when unset. W3C Trace Context propagation in request-id
  middleware. OTel spans on Redis pool operations.
- **Playwright E2E Tests**: Foundation test suite (login, task dispatch,
  approval flow) with shared fixtures for dev-auth-bypass login.
- **Admin Dashboard Tests**: vitest + @testing-library/react test suites for
  all 8 admin pages.
- **KEDA Queue Scaling Docs**: Guide and example `ScaledObject` manifest for
  Redis Stream-based worker autoscaling.
- **CHANGELOG**: Retroactive changelog in Keep a Changelog format.

### Changed

- Colyseus `onAuth` hook verifies JWT via Janua JWKS (dev bypass preserved).
  Room isolation per `orgId` via `filterBy`.
- `useUserPermissions` hook derives UI permission flags from JWT claims.
  Components hide/disable controls for guests.
- Database engine creation moved to `@lru_cache` `get_engine()` for
  configurable pool parameters.

### Removed

- Legacy Redis LIST dual-write (`LPUSH selva:tasks`). Workers consume
  exclusively from Redis Streams. See `docs/MIGRATION_LEGACY_QUEUE.md`.
- `legacy_queue_depth` field from `/api/v1/health/queue-stats`.

### Fixed

- `Permissions-Policy: camera=(), microphone=()` blocked WebRTC video/audio
  on the app's own origin.
- Fire-and-forget HTTP calls in `task_status.py` and `event_emitter.py` now
  retry on failure instead of silently dropping updates.

## [0.1.0] - 2026-03-14

### Added

- Full-stack AI agent orchestration platform with gamified virtual office.
- 13 AI agents across 4 departments (Engineering, Research, CRM, Support).
- 6 LangGraph execution graphs (coding, research, CRM, deployment, puppeteer,
  meeting) plus custom YAML workflows.
- Visual Workflow Builder (React Flow) with 8 node types and conditional edges.
- Proximity-based WebRTC video/audio with locked bubbles and noise suppression.
- Avatar customization, emotes, companions, and player status.
- Interactive Tiled map with 10 interactable types, click-to-move pathfinding,
  and multi-room navigation.
- Skill Marketplace for community skill discovery and installation.
- Python SDK with CLI (`selva dispatch/agents/tasks`).
- Full-stack observability: TaskEvent stream, OpsFeed, MetricsDashboard.
- MADFAM Intelligence Architecture: org-config-driven model routing, task-type
  assignments, Thompson Sampling orchestration.
- Production infrastructure: Redis Streams task queue, connection pooling with
  circuit breaker, Prometheus metrics, Sentry integration, K8s PDB/HPA/NetworkPolicy.
- Calendar integration (Google + Microsoft), AI meeting notes, chat persistence.
- Mobile support with virtual joystick and touch action buttons.
- Simplified accessible HTML-only view alternative.
- 660+ TypeScript tests, 700+ Python tests, 160+ worker tests.
