# CI Test Scope

Date: 2026-06-04
Owner: Selva engineering

This document defines which test suites are enforced on every PR and which are
intentional non-PR gates. It closes GA-008 from the commercial GA remediation
contract.

## Enforced on every PR

| Workflow job | Scope | Owner |
|---|---|---|
| `lint-ts` | Turbo TypeScript lint across workspace packages with `lint` scripts | Frontend/platform |
| `typecheck` | Turbo TypeScript typecheck; upstream package builds run first | Frontend/platform |
| `test-ts` | Turbo TypeScript tests across workspace packages with `test` scripts | Frontend/platform |
| `lint-py` | Ruff across the Python workspace | Backend/platform |
| `typecheck-py` | Workspace advisory mypy plus zero-regression ratchets for nexus-api, workers, and packages | Backend/platform |
| `test-py` root unit tests | `tests/unit` with coverage artifact | Backend/platform |
| `test-py` Wave 0 regressions | Inference router, budget gate, pgvector memory, campaign graph | Backend/platform |
| `test-py` financial evidence | Accounting/billing execution containment, Dhanam pagination, unavailable screening, accounting tools and MCP error propagation (synthetic transports; no live fiscal calls or supplier messages) | Backend/platform |
| `test-py` impeccable UI/UX gate | Vendored impeccable pin + generated skill in sync (`scripts/vendor-impeccable.py check`), skill loading for UI/UX tasks, `impeccable_detect` allowlist + telemetry-off env + pinned-version refusal, worker `ui_audit` findings loop and warn/block enforcement (fake engine; no network) | Backend/platform |
| `test-nexus-api` | Every test file under `apps/nexus-api/tests`, split over parallel parts by position in the sorted file list, so a new file runs without a workflow change. PostgreSQL and Redis services are available to every part. The rows below name what the PostgreSQL-backed files prove | Backend/platform |
| `test-nexus-api` platform-marker reads | `/metrics` DB gauges and the queue-stats in-flight count read every org's rows through `tenant_session("platform")` under the strict, FORCEd RLS of migration 0028, on the job's PostgreSQL service (throwaway schema and NOBYPASSRLS role); marker, empty and error paths on SQLite | Backend/platform |
| `test-nexus-api` schema and models | `alembic upgrade head` on an empty PostgreSQL creates every table, column and native enum the models declare, and every table with an `org_id` column has forced row-level security or a written reason in the test; migrations 0045 and 0046 and the HITL enum columns take writes through the application's own functions; `alembic` waits for a database that refuses it at first, and fails at once on a wrong password | Backend/platform |
| `test-nexus-api` recurring schedules | Who may create, approve, list and cancel a schedule and who may queue or approve a post, over HTTP on SQLite; the API and the worker's materializer and executor together on the job's PostgreSQL service (throwaway schemas), with the posting tools replaced by a recorder; email refused on every route | Backend/platform |
| `test-py` recurring schedules | Cron parser; what the executor sends for each platform against the parameters the real posting tool declares | Backend/platform |
| `test-nexus-api` approval writes | Approving or denying a command and `POST /api/v1/hitl/decisions` save the row, its decision and its event under the strict, FORCEd RLS of migration 0028, for a caller of any organization; a failed decision or event does not undo a resolution; a recurring schedule's create, approve, deny and cancel save with their event; the two HITL dashboards show every organization to platform administrators and refuse anyone else before a row is read (throwaway schema and NOBYPASSRLS role) | Backend/platform |
| `test-nexus-api` activity events | Deleting an artifact, creating a tenant identity and the Dhanam and Stripe invoice webhooks save the change and its `task_events` row in one commit under the strict, FORCEd RLS of migration 0028; completing a task records its agent-hours for the task's own organization, and no other organization reads them (0048); a webhook that fails saves nothing, so a retry starts clean (throwaway schema and NOBYPASSRLS role) | Backend/platform |
| `critical-path-coverage` | Auth, RLS, onboarding, dispatch, outbound governance, artifact storage, worker auth/lifecycle | Backend/platform |
| `critical-path-coverage` inference sensitivity | `X-Sensitivity` fail-closed on chat and embeddings, sensitivity-before-task_type routing, per-tenant floors/caps/rate limits, the pseudonymized-task exception (its conditions, provider allowlist, identifier guard, fail-closed config), no prompt or completion persisted | Backend/platform |
| `build` | Turbo production build after TS/Python tests | Release engineering |
| `security` | Trivy filesystem scan for HIGH/CRITICAL issues | Security |

## Non-PR Gates

| Suite | Trigger | Owner | Reason |
|---|---|---|---|
| `tests/e2e` / Playwright | Release candidate, staging promotion, or UI-risk PR | Frontend/platform | Browser suites are slower and need stable app services |
| `tests/load` / k6 | Manual `load-test.yml` and Phase 0 Run 4b evidence | Operations | Load tests are capacity exercises, not per-PR correctness checks |
| Production smoke scripts | Staging/prod promotion workflows | Operations | They are environment-targeted and side-effectful |
| Full Python workspace `uv run pytest apps packages tests` | Scheduled hardening run or high-risk refactor | Backend/platform | Some package suites require external services, pgvector, or long-running fixtures |
| Community skill lint deep checks | Pull requests touching `packages/skills/community-skills/` | Skills owner | Advisory by design until community skill fixtures are normalized |

## Conditional skips and known gaps (inventory 2026-10-01)

Updated 2026-12-24 for the whole-suite `test-nexus-api` job.

There are no `.only`, `it.skip`, `describe.skip`, unconditional
`pytest.mark.skip` or `xfail` markers in the repo. These conditional skips
remain, and each depends on the environment:

| Test | Skips when | CI status |
|---|---|---|
| `apps/nexus-api/tests/test_rls_strict_mode.py` (five `postgres_only` cases) | the suite's own database is not PostgreSQL (conftest always pins SQLite, whatever `DATABASE_URL` says) | **Never run.** The rest of the file runs in `test-nexus-api`. Gap: move the five cases to a throwaway schema through `SELVA_RLS_TEST_DATABASE_URL`, like the other PostgreSQL-backed files. |
| `apps/nexus-api/tests/test_tracing_middleware.py` (one case) | `opentelemetry` is not importable | Installed by `uv sync`, so it runs in `test-nexus-api`. |
| `packages/budget-gate/tests/test_api.py` | `fastapi`/`httpx` missing (`importorskip`) | Both are installed by `uv sync`, so it runs wherever it is invoked. |
| `packages/tools/tests/test_k8s_secret.py` (one case) | the nexus-api audit module is not importable | Runs in the full-workspace hardening run. |

**Known red outside PR CI:** `packages/skills/tests/test_community_skills.py`
has 5 failures on `main` (2026-10-01). It expects 25 community skills and
finds 27. `community-skills/video-downloader/SKILL.md` declares the name
`youtube-downloader`, which does not match its directory. The file is not in
any PR job. It belongs to the community-skills owner (see the Non-PR Gates
table).

Both gaps are tracked as H1 and H4 in the engineering backlog:
[PHASE_0_REMEDIATION_PLAN.md → Dependency and test hygiene](./PHASE_0_REMEDIATION_PLAN.md#dependency-and-test-hygiene-open-reviewed-2026-10-02).

The JWT verification tests (`test_auth_coverage.py`,
`test_auth_pyjwt_verification.py`, `test_auth_worker_token_scoping.py`) run in
`critical-path-coverage`. `test_auth_pyjwt_verification.py` signs real RS256
tokens against a test JWKS and checks the contract in `SECURITY.md` ("Janua
JWT verification (nexus-api)"); `test_auth_coverage.py` mocks PyJWT to cover
the routing branches.

## Change Rule

Any new tenant-safety, money-path, outbound-action, or dispatch-contract
regression test must be included in either the always-on CI scope above or this
document's non-PR gate table with an owner and trigger.

## Session Evidence

- [SESSION_2026-06-05_COMMERCIAL_GA_CI_RESTORATION.md](./SESSION_2026-06-05_COMMERCIAL_GA_CI_RESTORATION.md)
  records the 2026-06-04 `CI` / `Schema Drift` restoration pass, including the
  Ruff, generated wire type, Trivy lockfile, workflow safe-eval, and local
  pgvector verification notes.
