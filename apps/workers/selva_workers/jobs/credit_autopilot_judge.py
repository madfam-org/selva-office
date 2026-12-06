"""Judge mode for the credit autopilot (see credit_autopilot_exec).

Judges answers that earlier items ALREADY stored (completed child tasks of the
items in ``judge.source_items``): nothing is regenerated. Each case is sent,
blind, to the two configured judges; every judgement is stored in
``eval_judgements`` and every case in ``eval_cases`` (run id = this item's
parent task id). Controls are judged first, then the cases. When the plan has
controls and a judge is not counted on them (``control_scores``), the cases
are never started: the run completes with ``summary.stopped_after_controls``
naming those judges and marks no case for a person. Otherwise, after judging,
the cases a person must rule on are marked (``needs_person``) and each judge
gets a control score. The parent task's result carries progress and counts,
never artefact text.

Metering: every provider call is metered and charged to the item tally right
after it returns, before its reply is checked, so a billed empty or invalid
reply is always recorded. A judge on the grant's provider is charged to the
grant tally (and gates the item budget); a judge on another provider is called
with ``org=None`` and metered, but not charged to the grant tally, as the
benchmark mode does.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Sequence
from typing import Any, Protocol

from .credit_autopilot import _SET_ORG_SQL, autopilot_org
from .credit_autopilot_exec import ItemRun, step_cost
from .credit_autopilot_judge_steps import (
    JUDGE_VERDICT_SYSTEM,
    AnswerStats,
    CaseOutcome,
    JudgeConfig,
    JudgementError,
    JudgeSpec,
    PlannedCase,
    StoredAnswer,
    check_verdict,
    control_scores,
    corrective_prompt,
    judge_prompt,
    plan_cases,
    select_answers,
    select_for_person,
)

logger = logging.getLogger(__name__)

#: Attempts per judgement: the first call plus two retries.
MAX_ATTEMPTS = 3

_ANSWERS_SQL = """
SELECT c.id::text AS id, c.payload AS payload,
       p.payload::jsonb -> 'credit_autopilot' ->> 'model' AS model
  FROM swarm_tasks c
  JOIN swarm_tasks p ON p.id = c.parent_task_id AND p.org_id = c.org_id
 WHERE c.org_id = :org AND c.status = 'completed'
   AND c.labels::jsonb ? :item_label
 ORDER BY c.completed_at ASC NULLS FIRST, c.created_at ASC, c.id ASC
"""

INSERT_CASE_SQL = """
INSERT INTO eval_cases (
    id, org_id, run_id, source_task_id, answering_model, target_id, property_id,
    kind_id, wording, is_control, control_expected, presented_property_id,
    needs_person, seat_order, state, created_at
) VALUES (
    CAST(:id AS uuid), :org, CAST(:run_id AS uuid), CAST(:source_task_id AS uuid),
    :answering_model, :target_id, :property_id, :kind_id, :wording, :is_control,
    :control_expected, :presented_property_id, NULL, :seat_order, 'not_judged', NOW()
)
"""

INSERT_JUDGEMENT_SQL = """
INSERT INTO eval_judgements (
    id, org_id, case_id, judge_id, provider, model, verdict, evidence, missing,
    status, failure_reason, usage, cost_usd, created_at
) VALUES (
    CAST(:id AS uuid), :org, CAST(:case_id AS uuid), :judge_id, :provider, :model,
    :verdict, :evidence, :missing, :status, :failure_reason, CAST(:usage AS json),
    :cost_usd, NOW()
)
"""

_MARK_JUDGED_SQL = """
UPDATE eval_cases SET state = 'judged'
 WHERE id = CAST(:id AS uuid) AND org_id = :org
"""

_NEEDS_PERSON_SQL = """
UPDATE eval_cases SET needs_person = :reason
 WHERE id = CAST(:id AS uuid) AND org_id = :org
"""


class JudgeStore(Protocol):
    async def load_answers(self, item_id: str) -> list[StoredAnswer]: ...

    async def insert_cases(self, run_id: str, cases: Sequence[PlannedCase]) -> dict[str, str]: ...

    async def save_judgement(self, case_id: str, judgement: dict[str, Any]) -> None: ...

    async def mark_judged(self, case_id: str) -> None: ...

    async def set_needs_person(self, reasons: dict[str, str]) -> None: ...


def answer_from_row(item_id: str, row_id: str, payload: Any, parent_model: Any) -> StoredAnswer:
    """Build a ``StoredAnswer`` from a child task row (payload may be a JSON string)."""
    data = json.loads(payload) if isinstance(payload, str) else (payload or {})
    meta = data.get("credit_autopilot") or {}
    result = data.get("result") or {}
    model = str(parent_model or "")
    if not model:
        steps = result.get("steps") or []
        model = str((steps[0] if steps else {}).get("model") or "unknown")
    content = result.get("content")
    return StoredAnswer(
        source_task_id=row_id,
        item_id=item_id,
        model=model,
        target_id=str(meta.get("target_id") or ""),
        text=content if isinstance(content, str) else "",
    )


class SqlJudgeStore:
    """``eval_*`` tables and stored answers, scoped to the autopilot org."""

    def __init__(self, engine: Any, org: str) -> None:
        self.engine, self.org = engine, org

    async def load_answers(self, item_id: str) -> list[StoredAnswer]:
        from sqlalchemy import text

        async with self.engine.begin() as conn:
            await conn.execute(text(_SET_ORG_SQL), {"org": self.org})
            rows = (
                (
                    await conn.execute(
                        text(_ANSWERS_SQL), {"org": self.org, "item_label": f"item:{item_id}"}
                    )
                )
                .mappings()
                .all()
            )
        return [answer_from_row(item_id, r["id"], r["payload"], r["model"]) for r in rows]

    async def insert_cases(self, run_id: str, cases: Sequence[PlannedCase]) -> dict[str, str]:
        from sqlalchemy import text

        ids = {c.key: str(uuid.uuid4()) for c in cases}
        params = [
            {
                "id": ids[c.key],
                "org": self.org,
                "run_id": run_id,
                "source_task_id": c.answer.source_task_id,
                "answering_model": c.answer.model,
                "target_id": c.answer.target_id,
                "property_id": c.property_id,
                "kind_id": c.kind_id,
                "wording": c.wording,
                "is_control": c.is_control,
                "control_expected": c.control_expected,
                "presented_property_id": c.presented_property_id,
                "seat_order": ",".join(c.seat_order),
            }
            for c in cases
        ]
        if params:
            async with self.engine.begin() as conn:
                await conn.execute(text(_SET_ORG_SQL), {"org": self.org})
                await conn.execute(text(INSERT_CASE_SQL), params)
        return ids

    async def save_judgement(self, case_id: str, judgement: dict[str, Any]) -> None:
        from sqlalchemy import text

        async with self.engine.begin() as conn:
            await conn.execute(text(_SET_ORG_SQL), {"org": self.org})
            await conn.execute(
                text(INSERT_JUDGEMENT_SQL),
                {
                    "id": str(uuid.uuid4()),
                    "org": self.org,
                    "case_id": case_id,
                    "judge_id": judgement["judge_id"],
                    "provider": judgement["provider"],
                    "model": judgement["model"],
                    "verdict": judgement["verdict"],
                    "evidence": judgement["evidence"],
                    "missing": judgement["missing"],
                    "status": judgement["status"],
                    "failure_reason": judgement["failure_reason"],
                    "usage": json.dumps(judgement["usage"]),
                    "cost_usd": judgement["cost_usd"],
                },
            )

    async def mark_judged(self, case_id: str) -> None:
        from sqlalchemy import text

        async with self.engine.begin() as conn:
            await conn.execute(text(_SET_ORG_SQL), {"org": self.org})
            await conn.execute(text(_MARK_JUDGED_SQL), {"id": case_id, "org": self.org})

    async def set_needs_person(self, reasons: dict[str, str]) -> None:
        from sqlalchemy import text

        if not reasons:
            return
        async with self.engine.begin() as conn:
            await conn.execute(text(_SET_ORG_SQL), {"org": self.org})
            await conn.execute(
                text(_NEEDS_PERSON_SQL),
                [{"id": cid, "org": self.org, "reason": r} for cid, r in reasons.items()],
            )


# -- provider calls ------------------------------------------------------------------


async def billed_call(
    run: ItemRun, judge: JudgeSpec, prompt: str, max_tokens: int
) -> dict[str, Any]:
    """One pinned router call for a judge.

    Charges the tally and meters the call as soon as the provider returns,
    BEFORE the reply is looked at, and never raises for an empty reply:
    the caller checks the reply. Exceptions raised by the router itself
    (no response, so no usage) propagate.
    """
    from madfam_inference.types import InferenceRequest, RoutingPolicy, Sensitivity

    from ..inference import get_model_router
    from ..metering import meter_inference_call

    grant_call = judge.provider == run.provider
    org = run.org if grant_call else None
    fields: dict[str, Any] = {
        "sensitivity": Sensitivity.INTERNAL,
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "provider_allowlist": [judge.provider],
        "provider_models": {judge.provider: judge.model},
    }
    if org is not None:
        fields["org_id"] = org
    request = InferenceRequest(
        messages=[{"role": "user", "content": prompt}],
        system_prompt=JUDGE_VERDICT_SYSTEM,
        policy=RoutingPolicy(**fields),
    )
    started = time.monotonic()
    response = await get_model_router().complete(request)
    latency_ms = int((time.monotonic() - started) * 1000)
    usage = dict(response.usage or {})
    provider = response.provider or judge.provider
    model = response.model or judge.model
    cost = round(step_cost(provider, model, usage), 6)
    out = {
        "content": response.content or "",
        "provider": provider,
        "model": model,
        "usage": usage,
        "latency_ms": latency_ms,
        "cost_usd": cost,
    }
    async with run._lock:
        run.charge(out, grant_spend=grant_call)
    if usage:
        await meter_inference_call(
            usage=usage,
            provider=provider,
            model=model,
            task_id=run.parent_id,
            org_id=org or (autopilot_org() or "madfam"),
        )
    return out


def _add_usage(total: dict[str, int], usage: dict[str, Any]) -> None:
    for key, value in usage.items():
        if isinstance(value, int | float) and not isinstance(value, bool):
            total[key] = int(total.get(key, 0)) + int(value)


async def judge_with_retry(
    run: ItemRun, judge: JudgeSpec, prompt: str, artefact: str, cap: int
) -> dict[str, Any]:
    """One judgement: the first call plus up to two retries.

    An empty reply retries with twice the cap. A rejected (invalid) reply
    retries with a fixed corrective note naming what was wrong put before the
    prompt; the note never repeats the reply or the artefact, and the latest
    rejection's note stays on later attempts. Each stored attempt carries its
    cap and outcome; an invalid one also carries the reason code and, for
    evidence not found, counts, flags and character classes only; an ok one
    whose evidence was trimmed to its longest exact run says so the same way.
    """
    usage: dict[str, int] = {}
    cost = 0.0
    model = judge.model
    max_tokens = cap
    reason = ""
    note_code = ""
    attempts: list[dict[str, Any]] = []
    for _ in range(MAX_ATTEMPTS):
        sent = corrective_prompt(prompt, note_code) if note_code else prompt
        try:
            out = await billed_call(run, judge, sent, max_tokens)
        except Exception as exc:
            reason = f"call failed: {exc.__class__.__name__}: {exc}"[:500]
            attempts.append({"max_tokens": max_tokens, "outcome": "error"})
            continue
        _add_usage(usage, out["usage"])
        cost += float(out["cost_usd"])
        model = out["model"]
        if not out["content"].strip():
            reason = "empty reply"
            attempts.append({"max_tokens": max_tokens, "outcome": "empty"})
            max_tokens = cap * 2
            continue
        try:
            parsed, trim = check_verdict(out["content"], artefact)
        except JudgementError as exc:
            reason = str(exc)
            note_code = exc.code
            attempts.append(
                {"max_tokens": max_tokens, "outcome": "invalid", "reason": exc.code, **exc.detail}
            )
            continue
        # A trimmed acceptance is marked on the attempt only (counts, flags and
        # character classes); the judgement keeps its usual fields.
        attempts.append({"max_tokens": max_tokens, "outcome": "ok", **trim})
        return {
            "judge_id": judge.id,
            "provider": judge.provider,
            "model": model,
            **parsed,
            "status": "ok",
            "failure_reason": None,
            "usage": {**usage, "attempts": attempts},
            "cost_usd": round(cost, 6),
        }
    return {
        "judge_id": judge.id,
        "provider": judge.provider,
        "model": model,
        "verdict": None,
        "evidence": "",
        "missing": "",
        "status": "failed",
        "failure_reason": reason[:500],
        "usage": {**usage, "attempts": attempts},
        "cost_usd": round(cost, 6),
    }


# -- the run --------------------------------------------------------------------------


async def run_judge(run: ItemRun, store: JudgeStore | None = None) -> dict[str, Any]:
    cfg: JudgeConfig | None = run.sel.item.judge
    if cfg is None:
        raise RuntimeError(f"{run.sel.item.id}: judge mode without a judge config")
    store = store or SqlJudgeStore(run.engine, run.org)
    run.payload["credit_autopilot"]["judge"] = cfg.public_summary()

    stats = AnswerStats()
    by_item = [(src, await store.load_answers(src)) for src in cfg.source_items]
    plan = plan_cases(select_answers(by_item, stats), cfg, stats)
    planned = plan.all_cases
    if not planned:
        raise RuntimeError("no stored answers to judge for the configured properties and kinds")
    case_ids = await store.insert_cases(run.parent_id, planned)

    run.total_targets = len(planned)
    outcomes: dict[str, CaseOutcome] = {}
    failed_judgements = 0
    props, kinds = cfg.property_map, cfg.kind_map

    def extra() -> dict[str, Any]:
        return {
            "cases_total": len(planned),
            "cases_judged": len(outcomes),
            "cases_not_judged": len(planned) - len(outcomes),
            "controls_built": plan.controls_built,
            "controls_not_built": plan.controls_not_built,
            "judgements_failed": failed_judgements,
        }

    run.progress_extra = extra()
    await run.push_progress()

    async def judge_case(case: PlannedCase) -> None:
        nonlocal failed_judgements
        if run.tally.exhausted():
            run.skipped_budget.append(case.key)
            return
        prompt = judge_prompt(
            props[case.presented_property_id], kinds[case.kind_id], case.answer.text
        )
        verdicts: dict[str, str | None] = {}
        for judge in cfg.judges:
            judgement = await judge_with_retry(
                run, judge, prompt, case.answer.text, run.sel.item.max_output_tokens
            )
            await store.save_judgement(case_ids[case.key], judgement)
            verdicts[judge.id] = judgement["verdict"]
            failed_judgements += int(judgement["status"] != "ok")
        await store.mark_judged(case_ids[case.key])
        outcomes[case.key] = CaseOutcome(case.key, case.is_control, verdicts)
        run.done.add(case.key)
        run.progress_extra = extra()
        await run.push_progress()

    sem = asyncio.Semaphore(run.sel.item.parallel)

    async def guarded(case: PlannedCase) -> None:
        async with sem:
            await judge_case(case)

    async def judge_phase(phase: Sequence[PlannedCase]) -> list[BaseException]:
        # Every started case is awaited before anything else happens, even
        # when one of them raised.
        results = await asyncio.gather(*(guarded(c) for c in phase), return_exceptions=True)
        return [r for r in results if isinstance(r, BaseException)]

    # Controls first, for both judges.
    errors = await judge_phase(plan.controls)
    # Gate: a judge that cannot be counted on the controls would make almost
    # every case a disagreement, so the cases are not started at all. Nothing
    # is marked for a person and the run completes (no retry re-spends on the
    # controls); the cases stay ``not_judged``. No controls -> no gate.
    stopped: list[str] = []
    if not errors and plan.controls:
        gate = control_scores(outcomes.values(), cfg.judges, cfg.control_pass_rate)
        stopped = [str(s["id"]) for s in gate if not s["counted"]]
    if not errors and not stopped:
        errors = await judge_phase(plan.cases)
    needs: dict[str, str] = {}
    if not stopped:
        # Whatever was judged gets its needs-a-person marks, even when judging
        # stopped early on an error or the budget; cases never judged stay
        # ``not_judged``.
        needs = select_for_person(outcomes.values(), cfg)
        await store.set_needs_person({case_ids[k]: r for k, r in needs.items()})
    run.progress_extra = extra()
    if errors:
        raise errors[0]
    if stopped:
        logger.warning(
            "credit autopilot judge item %s stopped after the controls: judge(s) %s not counted",
            run.sel.item.id,
            ", ".join(stopped),
        )

    scores = control_scores(outcomes.values(), cfg.judges, cfg.control_pass_rate)
    return {
        "progress": run.progress(),
        "summary": {
            **extra(),
            "stopped_after_controls": stopped,
            "needs_person": {
                "disagree": sum(1 for r in needs.values() if r == "disagree"),
                "audit": sum(1 for r in needs.values() if r == "audit"),
            },
            "skipped_answers": {
                "malformed_target": stats.malformed_target,
                "empty_text": stats.empty_text,
                "unconfigured": stats.unconfigured,
            },
        },
        "judges": scores,
    }
