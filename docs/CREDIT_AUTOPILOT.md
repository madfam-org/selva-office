# Credit-investment autopilot and MADFAM factory lines

This document explains how MADFAM's own Selva tenant spends a time-boxed
provider credit grant **by itself**. The spend goes to work that makes Selva
better at running the three factory lines: software, geometry and physical
goods, plus Factory-as-a-Product. Every output is a reviewable record. The
autopilot never pushes, sends, posts, or writes to CRM, billing or production
data. The only things it writes are its own task records.

> This repo is public. Grant amounts, balances and dates live only in Vault
> (contract C1, `PROVIDER_GRANTS_JSON`). Nothing in this repo carries them.

## Pieces

| Piece | Where | What it does |
|---|---|---|
| HITL gates | `packages/permissions/selva_permissions/classifier.py` | `generate_quote` maps to PRICING_PROPOSAL and `factory_manifest_publish` maps to FILE_WRITE. Both require approval (ASK) by default. |
| Factory lines | `data/factory-lines/madfam-factory-lines.yaml` | Defines three line departments plus Factory-as-a-Product, with two agents per department. Agents only get read/draft skills. |
| Roster bootstrap | `scripts/seed-madfam-factory-lines.py` | Creates the departments and agents for the platform org if they are missing. It is idempotent. |
| Backlog | `data/credit-investment/backlog.yaml` | Ranked work items. Each item has a `budget_share` of the grant ceiling, the model tiers it allows, and acceptance criteria. A `forbidden_tools` list applies to every item. |
| Policy | `apps/workers/selva_workers/jobs/credit_autopilot_policy.py` | Pure pacing and tier-selection logic, covered by unit tests. |
| Loop | `apps/workers/selva_workers/jobs/credit_autopilot.py` | A worker background job. One replica holds a Redis lock and runs a tick every 3 minutes. |
| Executor | `jobs/credit_autopilot_exec.py`, `jobs/credit_autopilot_bench.py`, `jobs/credit_autopilot_steps.py`, `jobs/credit_autopilot_judge.py`, `jobs/credit_autopilot_judge_steps.py` | Runs multi-step items: fan-out, refine, benchmark and judge. Enforces each item's budget. |
| Review API | `apps/nexus-api/nexus_api/routers/evals.py` | The judge stage's review queue, rulings and result (`/api/v1/evals`). |

## Turning it on (platform admin)

1. **Roster.** Run this once against the target environment with a platform-admin token. Re-running it is safe.

   ```bash
   SELVA_API_URL=<nexus-api base URL> SELVA_TOKEN=<platform-admin token> \
     python scripts/seed-madfam-factory-lines.py --org-id <platform org id>
   ```

2. **Grant.** In the Vault grant JSON (contract C1), set the grant to `"autopilot": true`.
3. **Workers.** `CREDIT_AUTOPILOT_ENABLED=true` is set on the workers Deployment (`infra/k8s/production/workers.yaml`). This is key 1 of 2. The loop idles until key 2, the grant's `autopilot` flag, is also set.
4. **Optional tuning.** These env vars adjust the loop:
   - `CREDIT_AUTOPILOT_INTERVAL_SECONDS` (default 180)
   - `CREDIT_AUTOPILOT_MAX_CONCURRENCY` (default 6 items in flight; production sets 8)
   - `CREDIT_AUTOPILOT_FLOOR_USD` (default 2)
   - `CREDIT_AUTOPILOT_MAX_ATTEMPTS` (default 2; production sets 9)
   - `CREDIT_AUTOPILOT_FRONT_LOAD` (default off; production sets `true`): keep starting work while `ahead` of pace. For an expiring grant whose backlog is larger than the ceiling, idling only risks leaving credit unused. The ceiling, floor, expiry cut-off and an unreadable meter still stop new work.
   - `CREDIT_AUTOPILOT_BACKLOG_PATH`

   Workers also set `ANTHROPIC_TIMEOUT_SECONDS=600` (long non-streaming Opus calls send no bytes until they finish) and `PROVIDER_GRANTS_RESERVATION_TTL_SECONDS=660`, so an in-flight call stays counted against the ceiling for its whole life.

   `CREDIT_AUTOPILOT_ORG_ID` may restate the platform org, but if it names any other org the loop refuses to run.

The autopilot needs lane LG's `madfam_inference.grants.get_grant_statuses()`. If that function is missing, the loop logs that it is idle and does nothing.

## How it chooses

On each tick, the loop works through these steps in order:

1. It picks the soonest-expiring live grant that has `autopilot: true`, for the `anthropic` provider.
2. It starts no new work if any of these hold:
   - the pace is `exhausted`, `expired` or `unknown`, or `ahead` without `CREDIT_AUTOPILOT_FRONT_LOAD`;
   - the remaining budget is at or below the floor;
   - expiry is less than 15 minutes away.
3. It frees slots up to `max_concurrency`. A row that is still in flight with no update for 60 minutes counts as a failed attempt.
4. It walks the backlog in rank order. It skips items that are done or in flight, and items that have reached the maximum number of attempts.
5. It picks a model tier for each item from the item's own `tiers`:
   - It starts at the item's preferred tier.
   - When the grant is far behind pace (required burn is more than 2× the burn over the last 60 minutes), it upgrades to the most capable tier the item allows.
   - When time is short (less than 1 hour) or the grant is nearly used (less than 15% left), it downgrades one step.
   - It keeps downgrading while the item's estimated cost exceeds the remaining budget minus the floor. If no allowed tier fits, it skips the item.
6. It runs each item according to its mode:
   - `generate`: one router call, pinned to the grant's provider and the chosen model (opus → `claude-opus-5-5`, sonnet → `claude-sonnet-5-5`, haiku → `claude-haiku-5-5`). The org is set on the routing policy, so the grant guard can admit the call. Context comes from public `madfam-org` files fetched read-only. If none of an item's context files can be fetched, the item fails without calling the model.
   - `dispatch`: only the read-only `research` graph is allowed. The task goes through the durable outbox to `selva:task-stream`. Its model follows the org's task-type assignment, so the tier is advisory (`tier_enforced: false`).

The grant guard (lane LG) remains the hard stop. Calls past the ceiling or after expiry fail, and the item is marked `failed` with the error.

## Multi-step items

- **`fanout`.** An item can list several targets (services, repo files, task types). Each target is its own call and gets its own completed child task under the item's parent task (`parent_task_id`). Within an item, `parallel` targets run concurrently (default 2).
- **`refine_rounds`.** Each round runs three steps per target: a draft, a critique by an opus-tier critic against the item's acceptance criteria, and a revision. The child task keeps every step, along with its model, usage, latency and USD.
- **`output: json`** (the eval set). The reply is parsed and validated, with at least `json_min_items` items per target. If parsing fails, one repair call is made.
- **`mode: benchmark`** (`routing-benchmark`, `depends_on: eval-set-text-routing`). It takes the completed eval set, up to `per_task_type` prompts per task type. Each prompt is answered by `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5` and the tenant's normal route (global org-config assignment, typically DeepInfra). One blind comparative opus-tier judge call then scores every answer against the rubric. The deliverable has two parts:
  - a per-task-type table: quality, p50 latency, USD and quality per USD;
  - a proposed `org_overrides.<org>.model_assignments` YAML, choosing the cheapest model within 0.05 of the best quality.
  - DeepInfra calls are recorded, but they are not charged to the grant tally.
- **Per-item budget.** An item stops starting new steps once its tally reaches `budget_share × ceiling`, then completes with what it has. Each step's USD is added to that tally (cost-model estimate; worst-case price if the cost model is unavailable). Each call is also metered to `compute_token_ledger` with the parent task id. With parallel targets, an item can overshoot its budget by at most `parallel` in-flight steps.
- **Resume.** A retried item skips targets that already have a completed child task, and starts its tally from those targets' recorded spend.
- **`mode: judge`** (the judge stage). See the next section.

## Judge stage (`mode: judge`)

A judge item sends answers that earlier items **already stored** to two model
judges, blind, stores every verdict, and marks the cases a person must rule
on. Nothing is regenerated. Code: `jobs/credit_autopilot_judge.py` (I/O) and
`jobs/credit_autopilot_judge_steps.py` (pure logic); tests in
`apps/workers/tests/test_credit_autopilot_judge.py` and
`apps/nexus-api/tests/test_evals_api.py`.

### Item format

```yaml
- id: <item id>
  mode: judge
  budget_share: <0..1>
  max_output_tokens: 2000            # cap per judge call
  parallel: 2                        # optional, cases judged concurrently
  judge:
    source_items: [<item id>, ...]   # items whose stored answers are judged, in order
    properties: {<property id>: "<the property in plain words>", ...}
    kinds: {<kind id>: "<what the artefact is, one line>", ...}
    judges:                          # exactly two
      - {id: j1, provider: anthropic, model: <model id>}
      - {id: j2, provider: <provider>, model: <model id>}
    controls: {per_property_kind: 1, rotation: 5, wording: <wording id>}
    audit_sample: {size: 30, seed: <integer>, min_per_verdict: 5}
    control_pass_rate: 0.9
```

`tiers` is not used (the judges name their models). The policy rejects, with a
`BacklogError` that names the field: a missing `judge` block, empty or
repeated `source_items` or one naming the judge item itself, property, kind or
wording ids with a dot or other characters outside `[A-Za-z0-9_-]`, empty
statements, anything but exactly two judges with distinct ids and an id,
provider and model each, `per_property_kind < 1`, fewer than two properties,
a `rotation` that maps every property onto itself, an `audit_sample.size`
below `3 × min_per_verdict`, non-integer counts, and a `control_pass_rate`
outside `[0, 1]`. A `judge` block on an item of another mode is rejected too.

### What a run does

1. **Cases.** Target ids have the form `<property>.<kind>.<wording>`. Each
   completed child task of each source item with non-empty
   `payload.result.content` is a stored answer, keyed by (answering model, target
   id); the answering model is the parent task's `payload.credit_autopilot.model`.
   When the same key appears in more than one source item, the answer from the
   item listed **later** is judged; within an item, the most recently completed
   row wins. An empty answer never replaces a stored one. Answers whose property
   or kind is not configured are skipped and counted (`skipped_answers`).
2. **Controls.** For each (property P, kind K), `per_property_kind` stored
   answers of kind K in the control `wording`, written for the property that
   `rotation` places after P in the sorted property list (wrapping), are
   presented under P with expected verdict `does_not`. They are real stored
   answers; a pair with no such answer is counted as not built.
3. **Blind prompt.** A judge sees the property in plain words, the kind line and
   the artefact text, nothing else: never the answering model, the wording, the
   item, whether the case is a control, or the other judge. The system prompt asks
   for JSON only: `{"verdict": "tests"|"partly"|"does_not", "evidence": "<one line
   quoted verbatim>", "missing": "..."}`.
4. **Checks and retry.** A judgement makes the first call plus up to two
   retries. A reply that does not parse, is not a JSON object, has an unknown
   verdict, or has no `evidence` is rejected.
   **Evidence rule.** Evidence and artefact are compared with whitespace
   collapsed. Evidence that occurs in the artefact is kept as given (stripped).
   Otherwise the longest contiguous run of the evidence (over its first 2,000
   characters) that occurs in the artefact is found. When that run is at least
   40 characters (`EVIDENCE_MIN_RUN_CHARS`) and at least half
   (`EVIDENCE_MIN_RUN_SHARE`) of the evidence considered, the reply is accepted
   and the run alone (stripped) is stored as the evidence. Otherwise the reply
   is rejected as evidence not found. Stored evidence is therefore always an
   exact span of the artefact (whitespace collapsed), never the judge's
   paraphrase.
   A rejected reply's next attempt is sent with a short corrective note put
   before the prompt. The note has fixed wording per reason (for evidence not
   found: one contiguous span copied character for character from the
   artefact, no ellipsis, no paraphrase, no added line numbers or quotation
   marks, one line or sentence) and never repeats any part of the reply or the
   artefact; the latest rejection's note stays on later attempts. An empty
   reply is retried with twice the output cap. If no attempt is accepted, the
   judgement is stored with status `failed` and the last reason.
   **Attempt record.** `usage.attempts` records each attempt's `max_tokens`
   and `outcome` (`ok`, `invalid`, `empty` or `error`). An `invalid` attempt
   also carries a reason code in `reason` (`not_json`, `not_object`,
   `unknown_verdict`, `evidence_missing`, `evidence_not_found`). An
   `evidence_not_found` attempt, and an `ok` attempt whose evidence was
   trimmed to its run (`evidence_trimmed: true`), add:
   - `evidence_chars`: the length of the collapsed evidence;
   - `longest_match_chars`: the length of the run;
   - `diverges`: `after` when more evidence follows the run, `before` when the
     run reaches the end of the evidence;
   - `evidence_char_class` and `artefact_char_class`: the class of the
     evidence character on that side of the run, and of the artefact character
     on the same side of the run's first occurrence. The classes are
     `letter`, `digit`, `space`, `quote`, `backtick`, `backslash`, `emphasis`
     (`*`, `_`, `~`), `bracket`, `punct`, `other`, or `end` when there is no
     character.

   A rejected one also adds `has_ellipsis`. An ordinary `ok` attempt has no
   extra fields, and the judgement's own fields are the same either way.
   Attempts hold only numbers, flags and class names, never reply or artefact
   text.
5. **Metering.** Every provider call is charged to the item tally and metered to
   `compute_token_ledger` (parent task id) as soon as it returns, before the reply
   is checked, so a billed empty or invalid reply is always recorded. Calls that
   raise inside the router return no usage and cannot be metered here. A judge on
   the grant's provider is charged to the grant tally; a judge on another
   provider is called with `org=None` and metered, but not charged to the grant
   tally (as in the benchmark mode).
6. **Budget.** Controls are judged first, for both judges, then the cases. A case
   that starts is judged by both judges; once the item budget is reached no new
   case starts and the rest stay `not_judged` (counted in the progress, never
   treated as agreed).
7. **Stop after the controls.** When the plan has at least one control, each
   judge's control score (step 9) is computed as soon as the controls are judged.
   If either judge is `counted: false` (it is broken: its provider is down or
   unfunded, its model id is wrong, its replies are invalid, or it misses the
   controls), the cases are **not started**: they stay `not_judged`, no case is
   marked for a person (controls included), and the item completes normally, so
   the autopilot does not retry it and spend on the controls again.
   `summary.stopped_after_controls` lists the judge ids that were not counted;
   it is `[]` on a run that was not stopped. A plan with no controls has no gate.
   The gate also stops a run whose budget ran out before any control was judged
   (a judge shown no control is not counted).
8. **Needs a person.** After judging, a case is marked `disagree` when the two
   verdicts differ or a judgement failed, or `audit` when drawn by the seeded
   sample from non-control cases both judges agree on (`size` cases, at least
   `min_per_verdict` per verdict where that many exist), plus every control both
   judges agree on with a verdict other than `does_not`. The reason never says
   that a case is a control. Marks are written even when judging stops early on
   an error or the budget, but never on a run stopped after the controls.
9. **Control score.** Per judge: controls caught (`does_not`) over controls shown;
   below `control_pass_rate`, or shown none, the judge is `counted: false`.

The parent task's `payload.credit_autopilot.judge` records the configuration
(properties, kinds, judges, pass rate); `payload.credit_autopilot.progress` adds
`cases_total`, `cases_judged`, `cases_not_judged`, `controls_built`,
`controls_not_built` and `judgements_failed`; `payload.result` carries `summary`
(those counts, `stopped_after_controls`, the needs-a-person counts and skipped
answers) and `judges` (the control scores). No artefact text is copied into the
parent task.

Through the review routes, a run stopped after the controls reads as
`complete` with `cases_not_judged` above zero and `needs_ruling` 0: its queue is
empty, and `GET /result` answers 200 with the judged controls, every other case
`not_judged` with no final verdict, and the stopped judge `counted: false`.

A retried judge item is a new run: it judges every case again under its new
parent task. A run whose worker dies stays `judging` until its parent task
leaves the in-flight statuses.

### Tables (migration 0043)

Tenant tables with strict, forced RLS like the other tenant tables:

- `eval_cases`: one row per case (`run_id` = the judge item's parent task,
  `source_task_id` = the stored answer's task, answering model, target id,
  property, kind, wording, `is_control`, `control_expected`,
  `presented_property_id`, `needs_person`, `seat_order` = judge ids in seat order,
  `state` `judged` | `not_judged`).
- `eval_judgements`: one row per judge per case (verdict or NULL, evidence,
  missing, `status` `ok` | `failed`, failure reason, usage, `cost_usd`).
- `eval_rulings`: append-only (the runtime roles get SELECT and INSERT only); a
  changed ruling is a new row and the latest counts.

### Review routes (`/api/v1/evals`)

All routes require an administrator of the caller's own organization
(`require_org_admin`) and filter every query by that organization.

A platform administrator (`is_platform_admin`) reviews the platform
organization's runs instead (`PLATFORM_ORG_ID`): the autopilot writes every
judge run under that organization, while a person's access token names the
organization they signed in with. The router's `require_eval_reviewer`
dependency resolves that organization and sets the request's RLS org context to
it before `get_db` opens the session, so the FORCEd policies on the eval tables
admit its rows; every query and ruling uses it. Anyone else keeps the token's
own organization, and with `PLATFORM_ORG_ID` unset a platform administrator
does too.

- `GET /runs`: runs with `status` `judging` | `needs_review` | `complete` and counts.
- `GET /runs/{run_id}/queue`: the `disagree` and `audit` groups, in that order,
  each ordered by property id, kind id, case id. Blind.
- `GET /runs/{run_id}/cases/{case_id}`: one queued case (property statement,
  artefact text, both opinions by seat with the quoted evidence's line numbers).
  `reveal` (answering model, wording, judge model per seat, control flag) is
  null until the case has a ruling, and no other field carries those facts.
  A case that is not in the queue answers 404.
- `POST /runs/{run_id}/cases/{case_id}/ruling`: appends a ruling and returns the
  case as the GET now shows it. 404 for another organization or run, 422 for a
  bad verdict, 409 when the case does not need a person.
- `GET /runs/{run_id}/result`: 409 with `needs_ruling` while the run is judging
  or a needed ruling is missing; then per-judge control scores and agreement with
  the person, inter-judge agreement with Cohen's kappa (non-control cases both
  judges judged), per-model and per-wording verdict counts (controls excluded)
  and every case's verdicts, ruling and final verdict. No artefact text.

## Where outputs show up

- Each item is a swarm task in the platform org, labelled `credit-autopilot`, `line:<line>` and `<item id>`. You can find it two ways:
  - in the office UI task board, where completed items sit in the **Review** column;
  - through `GET /api/v1/swarms/tasks?…`.
- For generate items, the deliverable is stored in `payload.result.content` on the task. The same place records the provider and model used, token usage, the context files read and any context that was missing.
- `payload.credit_autopilot` records the item id, line, tier, model, the reason the tier was chosen and the grant id.
- **Live per-item status:** `payload.credit_autopilot.progress` on the parent task is rewritten after every target. It holds: `targets_total`, `targets_done`, `targets_failed`, `targets_skipped_budget`, `calls`, `spend_usd`, `budget_usd`, `budget_reached`. Each target's output sits on its child task. I chose this over a new endpoint because it needs no API model change, and the task view already renders payloads.
- **What each dollar bought:** `compute_token_ledger` rows carry `task_id`. Summing `cost_usd` by `task_id` gives the spend per item.
- Artifact files are not used: worker artifact storage is pod-local `/tmp`. The task row is the durable record.

## Backlog contents and archive

The live backlog holds one judge item, `refusal-measurement-judge-3`: the judge
stage for the stored answers of the refusal-measurement items. Its
`source_items` list the first-pass items, then their top-ups, so a top-up's
answer is the one judged where both exist. It is identical to the archived
`refusal-measurement-judge` and `refusal-measurement-judge-2` items except its
id and its budget share: an item id that has completed is not dispatched again,
so running the stage again takes a new id, and its share is sized to the
stage's own cost so the item fits what the earlier runs left of the grant.

The refusal-measurement items themselves are finished and archived at
`data/credit-investment/archive/backlog-2026-12.yaml`, together with the
earlier runs of their judge item. The generate items were budgeted as one
stage and each judge run on its own, so the backlog test checks the generate
items' shares together and each archived judge item alone. The generate
items are the same requests run on
one pinned model tier per item, with identical objective, deliverable and
acceptance, so the only variable is the wording in each target's brief.
Top-up items (`<source id>-topup`) rerun only the three artefacts that need
long answers (integration tests, property tests, code reviews) with a higher
output cap. A judge item reads stored answers by item id, so its sources need
not be in the live file.

The first run's items are archived at
`data/credit-investment/archive/backlog-2026-10.yaml`. Archived items are not
loaded: the autopilot reads only `data/credit-investment/backlog.yaml` (or the
file `CREDIT_AUTOPILOT_BACKLOG_PATH` names), so a new grant cannot spend on
them. Item state is looked up by item id across all grants, which is why
moving an item out of the live file, not just waiting for a new grant, is what
stops a failed item with attempts left from running again.

## Operating notes (first production run, 2026-10)

What the first run taught, so the next grant goes further:

- **Empty completions.** On large code contexts, Opus 5.5's adaptive thinking can use the whole `max_output_tokens` budget, so no text block comes back and the target fails with `empty completion`. Those tokens are still billed. Review-style items now get 24k output tokens, but the largest review prompts still came back empty at 24k. Before the next run: record `stop_reason` and usage on empty completions, stream long generations, send `output_config.effort` explicitly, and keep each call's context smaller.
- **Refusals.** Acceptance criteria that asked for exploit scenarios drew model refusals (`AnthropicRefusalError`). Ask for a failure scenario and a patch instead.
- **Completed with failures.** An item that finishes with some targets done is `completed` and is never retried. To rerun only the failed targets, add a `*-topup` item that lists just those targets (the backlog test checks that a top-up only reruns a subset of its source item).
- **Restarts orphan work.** A workers rollout kills in-flight items. Their rows stay `running` and hold slots until the 60-minute staleness window passes. A rollout can also restart twice (the manifest env first, then the image digest commit). With a single workers replica, rows created before the current pod started cannot be live; an operator can mark them `failed` so the next tick re-dispatches them (the one-off script lives in the private operations repo). Avoid merging workers changes while items are in flight.
- **Meter versus provider billing.** The grant meter is Selva's own estimate. Compare it with the provider's console (or, later, its cost-report API) during the run and adjust `safety_margin_usd` in the grant; see `docs/PROVIDER_CREDIT_GRANTS.md` → Reconciling with the provider.

