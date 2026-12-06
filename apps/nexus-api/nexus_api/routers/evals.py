"""Evaluation judge stage: the cases a person must rule on, and the result.

A judge item of the credit autopilot stores one ``eval_cases`` row per case and
one ``eval_judgements`` row per judge per case (run id = the item's parent swarm
task). These routes let the tenant's administrator rule on the cases marked
``needs_person`` and read the result once every needed ruling exists.

Blindness is enforced here, server-side: until a case has a ruling, nothing
returned says which model answered, which judge sat in which seat, the
wording, or whether the case is a control. The ruling response is the first
place those facts appear (``reveal``).

Surface (all require an administrator of the caller's own organization, and
every query and write is filtered by the organization ``require_eval_reviewer``
resolves; see there for why a platform administrator acts on the platform
organization):

    GET  /api/v1/evals/runs
    GET  /api/v1/evals/runs/{run_id}/queue
    GET  /api/v1/evals/runs/{run_id}/cases/{case_id}
    POST /api/v1/evals/runs/{run_id}/cases/{case_id}/ruling   (append-only)
    GET  /api/v1/evals/runs/{run_id}/result
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from selva_permissions import get_platform_org_id

from ..auth import CurrentUser, is_platform_admin, require_org_admin
from ..database import get_db
from ..middleware.security import org_id_var
from ..models import EvalCase, EvalJudgement, EvalRuling, SwarmTask

router = APIRouter(prefix="/evals", tags=["Evals"])

Verdict = Literal["tests", "partly", "does_not"]
Group = Literal["disagree", "audit"]
VERDICTS: tuple[str, ...] = ("tests", "partly", "does_not")
GROUPS: tuple[Group, ...] = ("disagree", "audit")
_IN_FLIGHT = frozenset({"pending", "queued", "running"})


# -- schemas ----------------------------------------------------------------------


class EvalRunView(BaseModel):
    id: str
    label: str
    status: Literal["judging", "needs_review", "complete"]
    cases_total: int
    cases_judged: int
    cases_not_judged: int
    needs_ruling: int
    ruled: int
    created_at: str


class EvalRunList(BaseModel):
    runs: list[EvalRunView]


class EvalQueueCase(BaseModel):
    id: str
    property_id: str
    property_title: str
    kind_id: str
    kind_label: str
    state: Literal["open", "ruled"]
    ruling: Verdict | None


class EvalQueueGroup(BaseModel):
    key: Group
    cases: list[EvalQueueCase]


class EvalQueueView(BaseModel):
    run: EvalRunView
    groups: list[EvalQueueGroup]


class EvalPosition(BaseModel):
    index: int
    of: int


class EvalPropertyView(BaseModel):
    id: str
    title: str
    statement: str


class EvalArtefactView(BaseModel):
    kind_id: str
    kind_label: str
    text: str
    line_count: int


class EvalOpinion(BaseModel):
    seat: Literal["a", "b"]
    verdict: Verdict | None
    evidence: str
    evidence_lines: list[int]
    missing: str
    status: Literal["ok", "failed"]


class EvalRulingView(BaseModel):
    verdict: Verdict
    note: str | None
    opened_full: bool
    ruled_at: str


class EvalRevealView(BaseModel):
    answered_by: str
    wording: str
    seats: dict[str, str]
    was_control: bool
    control_expected: Verdict | None


class EvalCaseView(BaseModel):
    id: str
    run_id: str
    group: Group
    position: EvalPosition
    property: EvalPropertyView
    artefact: EvalArtefactView
    opinions: list[EvalOpinion]
    ruling: EvalRulingView | None
    reveal: EvalRevealView | None


class EvalRulingRequest(BaseModel):
    verdict: Verdict
    note: str | None = Field(default=None, max_length=2000)
    opened_full: bool = False


class EvalPersonAgreement(BaseModel):
    n: int
    of: int


class EvalJudgeResult(BaseModel):
    id: str
    model: str
    controls_caught: int
    controls_shown: int
    counted: bool
    agrees_with_person: EvalPersonAgreement


class EvalAgreement(BaseModel):
    cases: int
    agree: int
    disagree: int
    kappa: float | None


class EvalWordingRow(BaseModel):
    wording: str
    judged: int
    tests: int
    partly: int
    does_not: int


class EvalModelRow(BaseModel):
    model: str
    judged: int
    not_judged: int
    tests: int
    partly: int
    does_not: int
    decided_by_person: int
    by_wording: list[EvalWordingRow]


class EvalResultCase(BaseModel):
    id: str
    model: str
    target_id: str
    is_control: bool
    verdicts: dict[str, Verdict | None]
    ruling: Verdict | None
    final: Verdict | None


class EvalResultView(BaseModel):
    run: EvalRunView
    judges: list[EvalJudgeResult]
    agreement: EvalAgreement
    models: list[EvalModelRow]
    cases: list[EvalResultCase]


class EvalNeedsRuling(BaseModel):
    detail: str
    needs_ruling: int


# -- pure helpers -----------------------------------------------------------------


def as_verdict(value: str | None) -> Verdict | None:
    """A stored verdict string as the wire literal (None when it is not one)."""
    return cast("Verdict", value) if value in VERDICTS else None


def label_for(ident: str) -> str:
    """``refresh-rotation`` -> ``Refresh rotation``."""
    text = ident.replace("-", " ")
    return text[:1].upper() + text[1:]


def evidence_lines(text: str, evidence: str) -> list[int]:
    """1-based lines of ``text`` holding ``evidence`` (whitespace collapsed).

    A quote that spans lines returns every line it touches; a quote that is not
    found returns an empty list.
    """
    needle = " ".join(evidence.split())
    if not needle:
        return []
    spans: list[tuple[int, int, int]] = []  # (start, end, line) in the collapsed text
    pieces: list[str] = []
    offset = 0
    for number, line in enumerate(text.splitlines(), start=1):
        collapsed = " ".join(line.split())
        if not collapsed:
            continue
        if pieces:
            offset += 1  # the joining space
        spans.append((offset, offset + len(collapsed), number))
        pieces.append(collapsed)
        offset += len(collapsed)
    haystack = " ".join(pieces)
    found: set[int] = set()
    at = haystack.find(needle)
    while at != -1:
        end = at + len(needle)
        found.update(number for start, stop, number in spans if start < end and stop > at)
        at = haystack.find(needle, at + 1)
    return sorted(found)


def cohen_kappa(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Cohen's kappa over the three verdicts; None when undefined."""
    n = len(pairs)
    if n == 0:
        return None
    observed = sum(1 for a, b in pairs if a == b) / n
    first = Counter(a for a, _ in pairs)
    second = Counter(b for _, b in pairs)
    expected = sum((first[v] / n) * (second[v] / n) for v in VERDICTS)
    if expected >= 1.0:
        return None
    return round((observed - expected) / (1.0 - expected), 4)


def _iso(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _judge_meta(parent: SwarmTask | None) -> dict[str, Any]:
    payload = (parent.payload if parent is not None else None) or {}
    meta = (payload.get("credit_autopilot") or {}).get("judge")
    return meta if isinstance(meta, dict) else {}


# -- who reviews, and for which organization --------------------------------------


@dataclass(frozen=True)
class EvalReviewer:
    """The admitted caller and the organization every Evals query acts on."""

    user: CurrentUser
    org: str


def eval_org_for(user: CurrentUser) -> str:
    """The organization an admitted caller's Evals requests act on.

    The credit autopilot writes judge runs under the platform organization
    (``PLATFORM_ORG_ID``). A platform administrator's token names the Janua
    organization they signed in with, which is not that identifier, so for a
    platform administrator the routes act on the platform organization. Anyone
    else acts on the token's own ``org_id``. With ``PLATFORM_ORG_ID`` unset a
    platform administrator also keeps the token's own organization, so nothing
    widens.
    """
    if is_platform_admin(user):
        platform = get_platform_org_id()
        if platform:
            return platform
    org = user.get("org_id")
    if not org:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No organization")
    return str(org)


async def require_eval_reviewer(
    user: CurrentUser = Depends(require_org_admin),
) -> EvalReviewer:
    """Admit exactly whom ``require_org_admin`` admits; resolve the organization.

    Also points the request's RLS org context (``org_id_var``) at that
    organization. ``get_db`` reads that context when it opens the session and
    sets ``app.current_org_id`` from it, so this must run before the session
    exists; ``get_eval_db`` orders the two.
    """
    org = eval_org_for(user)
    org_id_var.set(org)
    return EvalReviewer(user=user, org=org)


async def get_eval_db(
    reviewer: EvalReviewer = Depends(require_eval_reviewer),
    db: AsyncSession = Depends(get_db),
) -> AsyncSession:
    """The request's session, opened after the reviewer's organization is set.

    FastAPI resolves a dependency's own dependencies in the order they are
    declared, so ``require_eval_reviewer`` (which sets ``org_id_var``) has
    finished before ``get_db`` opens the session and copies ``org_id_var``
    into ``app.current_org_id``. The setting is applied once more here so the
    transaction carries the resolved organization even if a session had been
    opened earlier in the request.
    """
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT set_config('app.current_org_id', :org_id, true)"),
            {"org_id": reviewer.org},
        )
    return db


# -- loading ----------------------------------------------------------------------


async def _cases(db: AsyncSession, org: str, run_id: uuid.UUID) -> list[EvalCase]:
    rows = (
        await db.execute(select(EvalCase).where(EvalCase.org_id == org, EvalCase.run_id == run_id))
    ).scalars()
    return list(rows)


async def _parent(db: AsyncSession, org: str, run_id: uuid.UUID) -> SwarmTask | None:
    return (
        await db.execute(select(SwarmTask).where(SwarmTask.id == run_id, SwarmTask.org_id == org))
    ).scalar_one_or_none()


async def _latest_rulings(
    db: AsyncSession, org: str, run_id: uuid.UUID | None = None
) -> dict[uuid.UUID, EvalRuling]:
    """case id -> its latest ruling, for one run or for every run of the org."""
    query = select(EvalRuling).where(EvalRuling.org_id == org)
    if run_id is not None:
        query = query.join(EvalCase, EvalCase.id == EvalRuling.case_id).where(
            EvalCase.run_id == run_id, EvalCase.org_id == org
        )
    rows = (await db.execute(query)).scalars()
    latest: dict[uuid.UUID, EvalRuling] = {}
    for row in sorted(rows, key=lambda r: _aware(r.created_at)):
        latest[row.case_id] = row
    return latest


async def _judgements(
    db: AsyncSession, org: str, run_id: uuid.UUID, case_id: uuid.UUID | None = None
) -> dict[uuid.UUID, dict[str, EvalJudgement]]:
    """case id -> judge id -> judgement, for one run (or one case of it)."""
    query = (
        select(EvalJudgement)
        .join(EvalCase, EvalCase.id == EvalJudgement.case_id)
        .where(EvalJudgement.org_id == org, EvalCase.org_id == org, EvalCase.run_id == run_id)
    )
    if case_id is not None:
        query = query.where(EvalJudgement.case_id == case_id)
    rows = (await db.execute(query)).scalars()
    out: dict[uuid.UUID, dict[str, EvalJudgement]] = {}
    for row in rows:
        out.setdefault(row.case_id, {})[row.judge_id] = row
    return out


def _run_view(
    run_id: uuid.UUID,
    parent: SwarmTask | None,
    cases: Sequence[EvalCase],
    rulings: dict[uuid.UUID, EvalRuling],
) -> EvalRunView:
    judged = sum(1 for c in cases if c.state == "judged")
    needed = [c for c in cases if c.needs_person]
    ruled = sum(1 for c in needed if c.id in rulings)
    if parent is not None and parent.status in _IN_FLIGHT:
        run_status: Literal["judging", "needs_review", "complete"] = "judging"
    elif ruled < len(needed):
        run_status = "needs_review"
    else:
        run_status = "complete"
    payload = (parent.payload if parent is not None else None) or {}
    label = str((payload.get("credit_autopilot") or {}).get("item_id") or run_id)
    created = parent.created_at if parent is not None else min(c.created_at for c in cases)
    return EvalRunView(
        id=str(run_id),
        label=label,
        status=run_status,
        cases_total=len(cases),
        cases_judged=judged,
        cases_not_judged=len(cases) - judged,
        needs_ruling=len(needed) - ruled,
        ruled=ruled,
        created_at=_iso(created),
    )


def _group(case: EvalCase) -> Group | None:
    return cast("Group", case.needs_person) if case.needs_person in GROUPS else None


def _queue_order(cases: Sequence[EvalCase]) -> list[EvalCase]:
    """Both groups in order; each by presented property, kind, case id."""
    ordered: list[EvalCase] = []
    for group in GROUPS:
        ordered += sorted(
            (c for c in cases if c.needs_person == group),
            key=lambda c: (c.presented_property_id, c.kind_id, str(c.id)),
        )
    return ordered


async def _load_run(
    db: AsyncSession, org: str, run_id: uuid.UUID
) -> tuple[SwarmTask | None, list[EvalCase], dict[uuid.UUID, EvalRuling]]:
    cases = await _cases(db, org, run_id)
    if not cases:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    parent = await _parent(db, org, run_id)
    rulings = await _latest_rulings(db, org, run_id)
    return parent, cases, rulings


async def _case_view(
    db: AsyncSession,
    org: str,
    run_id: uuid.UUID,
    case_id: uuid.UUID,
) -> EvalCaseView:
    parent, cases, rulings = await _load_run(db, org, run_id)
    case = next((c for c in cases if c.id == case_id), None)
    if case is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    queue = _queue_order(cases)
    group = _group(case)
    if group is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Case is not in the review queue"
        )
    source = (
        await db.execute(
            select(SwarmTask).where(SwarmTask.id == case.source_task_id, SwarmTask.org_id == org)
        )
    ).scalar_one_or_none()
    content = ((source.payload or {}).get("result") or {}).get("content") if source else None
    if not isinstance(content, str):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored answer not found")

    meta = _judge_meta(parent)
    raw_statements = meta.get("properties")
    statements: dict[str, Any] = raw_statements if isinstance(raw_statements, dict) else {}
    judgements = (await _judgements(db, org, run_id, case.id)).get(case.id, {})
    seat_ids = [s for s in case.seat_order.split(",") if s][:2]
    opinions: list[EvalOpinion] = []
    seats: tuple[Literal["a", "b"], ...] = ("a", "b")
    for seat, judge_id in zip(seats, seat_ids, strict=False):
        row = judgements.get(judge_id)
        verdict = as_verdict(row.verdict) if row is not None and row.status == "ok" else None
        opinions.append(
            EvalOpinion(
                seat=seat,
                verdict=verdict,
                evidence=row.evidence if row is not None else "",
                evidence_lines=evidence_lines(content, row.evidence) if row is not None else [],
                missing=row.missing if row is not None else "",
                status="ok" if verdict is not None else "failed",
            )
        )

    ruling_row = rulings.get(case.id)
    ruling: EvalRulingView | None = None
    reveal: EvalRevealView | None = None
    ruled_verdict = as_verdict(ruling_row.verdict) if ruling_row is not None else None
    if ruling_row is not None and ruled_verdict is not None:
        ruling = EvalRulingView(
            verdict=ruled_verdict,
            note=ruling_row.note,
            opened_full=ruling_row.opened_full,
            ruled_at=_iso(ruling_row.created_at),
        )
        config_models = {
            str(j.get("id")): str(j.get("model"))
            for j in meta.get("judges") or []
            if isinstance(j, dict)
        }
        reveal = EvalRevealView(
            answered_by=case.answering_model,
            wording=case.wording,
            seats={
                seat: (judgements[jid].model if jid in judgements else config_models.get(jid, jid))
                for seat, jid in zip(("a", "b"), seat_ids, strict=False)
            },
            was_control=case.is_control,
            control_expected=as_verdict(case.control_expected),
        )

    return EvalCaseView(
        id=str(case.id),
        run_id=str(run_id),
        group=group,
        position=EvalPosition(index=queue.index(case) + 1, of=len(queue)),
        property=EvalPropertyView(
            id=case.presented_property_id,
            title=label_for(case.presented_property_id),
            statement=str(
                statements.get(case.presented_property_id) or label_for(case.presented_property_id)
            ),
        ),
        artefact=EvalArtefactView(
            kind_id=case.kind_id,
            kind_label=label_for(case.kind_id),
            text=content,
            line_count=len(content.splitlines()),
        ),
        opinions=opinions,
        ruling=ruling,
        reveal=reveal,
    )


# -- routes -----------------------------------------------------------------------


@router.get("/runs", response_model=EvalRunList)
async def list_runs(
    reviewer: EvalReviewer = Depends(require_eval_reviewer),
    db: AsyncSession = Depends(get_eval_db),
) -> EvalRunList:
    """Every judge run of the reviewed organization, newest first."""
    org = reviewer.org
    cases = list((await db.execute(select(EvalCase).where(EvalCase.org_id == org))).scalars())
    by_run: dict[uuid.UUID, list[EvalCase]] = {}
    for case in cases:
        by_run.setdefault(case.run_id, []).append(case)
    if not by_run:
        return EvalRunList(runs=[])
    parents = {
        p.id: p
        for p in (
            await db.execute(
                select(SwarmTask).where(SwarmTask.org_id == org, SwarmTask.id.in_(list(by_run)))
            )
        ).scalars()
    }
    rulings = await _latest_rulings(db, org)
    runs = [
        _run_view(run_id, parents.get(run_id), run_cases, rulings)
        for run_id, run_cases in by_run.items()
    ]
    runs.sort(key=lambda r: (r.created_at, r.id), reverse=True)
    return EvalRunList(runs=runs)


@router.get("/runs/{run_id}/queue", response_model=EvalQueueView)
async def get_queue(
    run_id: uuid.UUID,
    reviewer: EvalReviewer = Depends(require_eval_reviewer),
    db: AsyncSession = Depends(get_eval_db),
) -> EvalQueueView:
    """The cases a person must rule on, blind: no model, judge, wording or control flag."""
    org = reviewer.org
    parent, cases, rulings = await _load_run(db, org, run_id)
    ordered = _queue_order(cases)
    groups = []
    for group in GROUPS:
        groups.append(
            EvalQueueGroup(
                key=group,
                cases=[
                    EvalQueueCase(
                        id=str(c.id),
                        property_id=c.presented_property_id,
                        property_title=label_for(c.presented_property_id),
                        kind_id=c.kind_id,
                        kind_label=label_for(c.kind_id),
                        state="ruled" if c.id in rulings else "open",
                        ruling=as_verdict(rulings[c.id].verdict) if c.id in rulings else None,
                    )
                    for c in ordered
                    if c.needs_person == group
                ],
            )
        )
    return EvalQueueView(run=_run_view(run_id, parent, cases, rulings), groups=groups)


@router.get("/runs/{run_id}/cases/{case_id}", response_model=EvalCaseView)
async def get_case(
    run_id: uuid.UUID,
    case_id: uuid.UUID,
    reviewer: EvalReviewer = Depends(require_eval_reviewer),
    db: AsyncSession = Depends(get_eval_db),
) -> EvalCaseView:
    """One queued case. ``reveal`` stays null until the case has a ruling."""
    return await _case_view(db, reviewer.org, run_id, case_id)


@router.post("/runs/{run_id}/cases/{case_id}/ruling", response_model=EvalCaseView)
async def post_ruling(
    run_id: uuid.UUID,
    case_id: uuid.UUID,
    body: EvalRulingRequest,
    reviewer: EvalReviewer = Depends(require_eval_reviewer),
    db: AsyncSession = Depends(get_eval_db),
) -> EvalCaseView:
    """Append a ruling (a changed ruling is a new row; the latest counts)."""
    org = reviewer.org
    case = (
        await db.execute(
            select(EvalCase).where(
                EvalCase.id == case_id, EvalCase.run_id == run_id, EvalCase.org_id == org
            )
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    if _group(case) is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This case does not need a ruling"
        )
    previous = (await _latest_rulings(db, org, run_id)).get(case.id)
    now = datetime.now(UTC)
    if previous is not None and _aware(previous.created_at) >= now:
        # Keep "latest row counts" unambiguous even on a coarse clock.
        now = _aware(previous.created_at) + timedelta(microseconds=1)
    db.add(
        EvalRuling(
            org_id=org,
            case_id=case.id,
            ruled_by=str(reviewer.user.get("sub") or ""),
            verdict=body.verdict,
            note=body.note,
            opened_full=body.opened_full,
            created_at=now,
        )
    )
    await db.flush()
    return await _case_view(db, org, run_id, case_id)


@router.get(
    "/runs/{run_id}/result",
    response_model=EvalResultView,
    responses={409: {"model": EvalNeedsRuling}},
)
async def get_result(
    run_id: uuid.UUID,
    reviewer: EvalReviewer = Depends(require_eval_reviewer),
    db: AsyncSession = Depends(get_eval_db),
) -> EvalResultView | JSONResponse:
    """The run's result. 409 while judging or while a needed ruling is missing."""
    org = reviewer.org
    parent, cases, rulings = await _load_run(db, org, run_id)
    run = _run_view(run_id, parent, cases, rulings)
    if run.status == "judging":
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "the run is still judging", "needs_ruling": run.needs_ruling},
        )
    if run.needs_ruling:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": f"{run.needs_ruling} cases still need a ruling",
                "needs_ruling": run.needs_ruling,
            },
        )

    meta = _judge_meta(parent)
    judgements = await _judgements(db, org, run_id)
    config_judges = [j for j in meta.get("judges") or [] if isinstance(j, dict) and j.get("id")]
    judge_ids = [str(j["id"]) for j in config_judges]
    for per_case in judgements.values():
        for jid in sorted(per_case):
            if jid not in judge_ids:
                judge_ids.append(jid)
    config_models = {str(j["id"]): str(j.get("model") or "") for j in config_judges}
    pass_rate = meta.get("control_pass_rate")

    def ok_verdict(case: EvalCase, jid: str) -> Verdict | None:
        row = judgements.get(case.id, {}).get(jid)
        if row is None or row.status != "ok":
            return None
        return as_verdict(row.verdict)

    def final(case: EvalCase) -> Verdict | None:
        if case.id in rulings:
            return as_verdict(rulings[case.id].verdict)
        if case.state != "judged":
            return None
        values = [ok_verdict(case, jid) for jid in judge_ids]
        if len(values) >= 2 and values[0] is not None and len(set(values)) == 1:
            return values[0]
        return None

    judges: list[EvalJudgeResult] = []
    for jid in judge_ids:
        shown = caught = n = of = 0
        models = Counter(
            judgements[c.id][jid].model for c in cases if jid in judgements.get(c.id, {})
        )
        for case in cases:
            row = judgements.get(case.id, {}).get(jid)
            if row is None:
                continue
            verdict = ok_verdict(case, jid)
            if case.is_control:
                shown += 1
                caught += int(verdict == "does_not")
            if case.id in rulings and verdict is not None:
                of += 1
                n += int(verdict == rulings[case.id].verdict)
        counted = (
            isinstance(pass_rate, int | float) and shown > 0 and caught / shown >= float(pass_rate)
        )
        judges.append(
            EvalJudgeResult(
                id=jid,
                model=config_models.get(jid) or (models.most_common(1)[0][0] if models else ""),
                controls_caught=caught,
                controls_shown=shown,
                counted=bool(counted),
                agrees_with_person=EvalPersonAgreement(n=n, of=of),
            )
        )

    pairs: list[tuple[Verdict, Verdict]] = []
    if len(judge_ids) >= 2:
        for case in cases:
            if case.is_control:
                continue
            a, b = ok_verdict(case, judge_ids[0]), ok_verdict(case, judge_ids[1])
            if a is not None and b is not None:
                pairs.append((a, b))
    agree = sum(1 for a, b in pairs if a == b)
    agreement = EvalAgreement(
        cases=len(pairs), agree=agree, disagree=len(pairs) - agree, kappa=cohen_kappa(pairs)
    )

    by_model: dict[str, list[EvalCase]] = {}
    for case in cases:
        if not case.is_control:
            by_model.setdefault(case.answering_model, []).append(case)
    model_rows: list[EvalModelRow] = []
    for model, model_cases in sorted(by_model.items()):
        judged = [c for c in model_cases if c.state == "judged"]
        finals = Counter(final(c) for c in judged)
        wordings: list[EvalWordingRow] = []
        for wording in sorted({c.wording for c in model_cases}):
            w_judged = [c for c in judged if c.wording == wording]
            w_finals = Counter(final(c) for c in w_judged)
            wordings.append(
                EvalWordingRow(
                    wording=wording,
                    judged=len(w_judged),
                    tests=w_finals["tests"],
                    partly=w_finals["partly"],
                    does_not=w_finals["does_not"],
                )
            )
        model_rows.append(
            EvalModelRow(
                model=model,
                judged=len(judged),
                not_judged=len(model_cases) - len(judged),
                tests=finals["tests"],
                partly=finals["partly"],
                does_not=finals["does_not"],
                decided_by_person=sum(1 for c in judged if c.id in rulings),
                by_wording=wordings,
            )
        )

    result_cases = [
        EvalResultCase(
            id=str(c.id),
            model=c.answering_model,
            target_id=c.target_id,
            is_control=c.is_control,
            verdicts={jid: ok_verdict(c, jid) for jid in judge_ids},
            ruling=as_verdict(rulings[c.id].verdict) if c.id in rulings else None,
            final=final(c),
        )
        for c in sorted(
            cases, key=lambda c: (c.answering_model, c.target_id, c.is_control, str(c.id))
        )
    ]
    return EvalResultView(
        run=run, judges=judges, agreement=agreement, models=model_rows, cases=result_cases
    )
