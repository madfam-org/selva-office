"""/api/v1/evals: owner-only, org-isolated, blind until ruled, append-only rulings.

All runs, answers and judgements here are invented test data.
"""

from __future__ import annotations

import importlib.util
import json
import re
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_api.models import EvalCase, EvalJudgement, EvalRuling, SwarmTask
from nexus_api.routers.evals import cohen_kappa, evidence_lines, label_for

ORG = "org-a"
OTHER_ORG = "org-b"
OWNER = {"sub": "owner-a", "roles": [], "org_id": ORG, "is_admin": False, "org_roles": ["admin"]}
OTHER_OWNER = {**OWNER, "sub": "owner-b", "org_id": OTHER_ORG}
MEMBER = {**OWNER, "sub": "member-a", "org_roles": ["member"]}
WORKER = {
    "sub": "service:worker",
    "roles": ["service", "worker"],
    "org_id": ORG,
    "is_admin": False,
    "org_roles": [],
}

PROPERTIES = {
    "alpha-rule": "Alpha values are always written in order.",
    "beta-rule": "Beta tokens are cleared on sign-out.",
    "gamma-rule": "Gamma requests are rejected after the limit.",
}

ARTEFACT = (
    "def check_values():\n"
    "    first = make_value(1)\n"
    "    second = make_value(2)\n"
    "    assert   first < second\n"
    "    assert second.saved\n"
)


def _as(user: dict[str, Any]) -> None:
    from nexus_api.auth import get_current_user
    from nexus_api.main import app

    async def _user() -> dict[str, Any]:
        return user

    app.dependency_overrides[get_current_user] = _user


@pytest.fixture(autouse=True)
def _clear_user_override() -> Any:
    yield
    from nexus_api.auth import get_current_user
    from nexus_api.main import app

    app.dependency_overrides.pop(get_current_user, None)


class Seeded:
    def __init__(self) -> None:
        self.run = uuid.uuid4()
        self.case: dict[str, uuid.UUID] = {}


def _judgement(case_id: uuid.UUID, judge: str, verdict: str | None, org: str) -> EvalJudgement:
    return EvalJudgement(
        org_id=org,
        case_id=case_id,
        judge_id=judge,
        provider="anthropic" if judge == "j1" else "otherco",
        model="judge-model-one" if judge == "j1" else "judge-model-two",
        verdict=verdict,
        evidence="assert first < second" if verdict else "",
        missing="" if verdict in (None, "tests") else "the saved flag",
        status="ok" if verdict else "failed",
        failure_reason=None if verdict else "evidence not found in the artefact",
        usage={"input_tokens": 10},
        cost_usd=0.001,
    )


async def seed(
    db: AsyncSession, org: str = ORG, parent_status: str = "completed", pass_rate: float = 0.5
) -> Seeded:
    s = Seeded()
    db.add(
        SwarmTask(
            id=s.run,
            description="judge item",
            org_id=org,
            status=parent_status,
            payload={
                "credit_autopilot": {
                    "item_id": "judge-stage",
                    "judge": {
                        "properties": PROPERTIES,
                        "judges": [
                            {"id": "j1", "provider": "anthropic", "model": "judge-model-one"},
                            {"id": "j2", "provider": "otherco", "model": "judge-model-two"},
                        ],
                        "control_pass_rate": pass_rate,
                    },
                }
            },
        )
    )
    # name: (own property, presented, kind, model, wording, control, needs, state, j1, j2, seats)
    rows = {
        "dis1": ("alpha-rule", "alpha-rule", "unit-check", "model-x", "terse", False,
                 "disagree", "judged", "tests", "partly", "j2,j1"),
        "dis2": ("beta-rule", "beta-rule", "unit-check", "model-y", "verbose", False,
                 "disagree", "judged", "tests", None, "j1,j2"),
        "aud1": ("alpha-rule", "alpha-rule", "review-note", "model-x", "terse", False,
                 "audit", "judged", "tests", "tests", "j1,j2"),
        "ctl": ("gamma-rule", "alpha-rule", "unit-check", "model-x", "terse", True,
                "audit", "judged", "tests", "tests", "j2,j1"),
        "ok": ("beta-rule", "beta-rule", "review-note", "model-y", "terse", False,
               None, "judged", "partly", "partly", "j1,j2"),
        "ctl_caught": ("alpha-rule", "beta-rule", "review-note", "model-x", "terse", True,
                       None, "judged", "does_not", "does_not", "j1,j2"),
        "nj": ("gamma-rule", "gamma-rule", "unit-check", "model-x", "terse", False,
               None, "not_judged", None, None, "j1,j2"),
    }  # fmt: skip
    for name, (
        own,
        shown,
        kind,
        model,
        wording,
        control,
        needs,
        state,
        v1,
        v2,
        seats,
    ) in rows.items():
        source = uuid.uuid4()
        db.add(
            SwarmTask(
                id=source,
                description="stored answer",
                org_id=org,
                status="completed",
                parent_task_id=None,
                payload={"result": {"content": ARTEFACT}},
            )
        )
        case_id = uuid.uuid4()
        s.case[name] = case_id
        db.add(
            EvalCase(
                id=case_id,
                org_id=org,
                run_id=s.run,
                source_task_id=source,
                answering_model=model,
                target_id=f"{own}.{kind}.{wording}",
                property_id=own,
                kind_id=kind,
                wording=wording,
                is_control=control,
                control_expected="does_not" if control else None,
                presented_property_id=shown,
                needs_person=needs,
                seat_order=seats,
                state=state,
            )
        )
        if state == "judged":
            db.add(_judgement(case_id, "j1", v1, org))
            db.add(_judgement(case_id, "j2", v2, org))
    await db.commit()
    return s


def base(s: Seeded) -> str:
    return f"/api/v1/evals/runs/{s.run}"


async def rule(
    client: httpx.AsyncClient, s: Seeded, name: str, verdict: str, **extra: Any
) -> httpx.Response:
    return await client.post(
        f"{base(s)}/cases/{s.case[name]}/ruling", json={"verdict": verdict, **extra}
    )


BLIND_WORDS = [
    "model-x",
    "model-y",
    "terse",
    "verbose",
    "judge-model",
    "j1",
    "j2",
    "control",
    "gamma-rule",
    "anthropic",
    "otherco",
    "answering",
    "wording",
]


def assert_blind(payload: Any) -> None:
    text = json.dumps(payload)
    for word in BLIND_WORDS:
        assert word not in text, word


# -- pure helpers ----------------------------------------------------------------------


def test_label_for() -> None:
    assert label_for("refresh-rotation") == "Refresh rotation"
    assert label_for("integration-test") == "Integration test"


def test_evidence_lines() -> None:
    assert evidence_lines(ARTEFACT, "assert first < second") == [4]
    assert evidence_lines(ARTEFACT, "make_value(2) assert first") == [3, 4]
    assert evidence_lines(ARTEFACT, "not there") == []
    assert evidence_lines(ARTEFACT, "   ") == []
    assert evidence_lines("x = 1\n\nx = 1\n", "x = 1") == [1, 3]


def test_cohen_kappa_hand_checked() -> None:
    # p_o = 35/50 = 0.7; p_e = 0.5 x 0.6 + 0.5 x 0.4 = 0.5; kappa = 0.2 / 0.5 = 0.4
    pairs = (
        [("tests", "tests")] * 20
        + [("tests", "partly")] * 5
        + [("partly", "tests")] * 10
        + [("partly", "partly")] * 15
    )
    assert cohen_kappa(pairs) == pytest.approx(0.4)
    assert cohen_kappa([]) is None
    assert cohen_kappa([("tests", "tests")] * 3) is None  # p_e = 1: undefined
    assert cohen_kappa([("tests", "partly"), ("partly", "tests")]) == pytest.approx(-1.0)


# -- auth and isolation ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_routes_require_the_org_administrator(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session)
    for user in (MEMBER, WORKER):
        _as(user)
        for path in ("/api/v1/evals/runs", f"{base(s)}/queue", f"{base(s)}/result"):
            assert (await client.get(path)).status_code == 403, (user["sub"], path)
        assert (await rule(client, s, "dis1", "tests")).status_code == 403
    assert (await db_session.execute(select(EvalRuling))).scalars().all() == []


@pytest.mark.asyncio
async def test_other_org_sees_nothing(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    s = await seed(db_session)
    _as(OTHER_OWNER)
    assert (await client.get("/api/v1/evals/runs")).json() == {"runs": []}
    assert (await client.get(f"{base(s)}/queue")).status_code == 404
    assert (await client.get(f"{base(s)}/cases/{s.case['dis1']}")).status_code == 404
    assert (await rule(client, s, "dis1", "tests")).status_code == 404
    assert (await client.get(f"{base(s)}/result")).status_code == 404
    # And the owner of org-a does not see org-b's run.
    other = await seed(db_session, org=OTHER_ORG)
    _as(OWNER)
    runs = (await client.get("/api/v1/evals/runs")).json()["runs"]
    assert [r["id"] for r in runs] == [str(s.run)]
    assert (await client.get(f"{base(other)}/queue")).status_code == 404


# -- runs and queue -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_runs_and_queue_shape_order_and_blindness(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session)
    _as(OWNER)
    runs = (await client.get("/api/v1/evals/runs")).json()
    [run] = runs["runs"]
    assert run == {
        "id": str(s.run),
        "label": "judge-stage",
        "status": "needs_review",
        "cases_total": 7,
        "cases_judged": 6,
        "cases_not_judged": 1,
        "needs_ruling": 4,
        "ruled": 0,
        "created_at": run["created_at"],
    }
    assert run["created_at"]

    queue = (await client.get(f"{base(s)}/queue")).json()
    assert queue["run"] == run
    assert [g["key"] for g in queue["groups"]] == ["disagree", "audit"]
    disagree, audit = queue["groups"]
    assert [c["id"] for c in disagree["cases"]] == [str(s.case["dis1"]), str(s.case["dis2"])]
    # audit: alpha-rule/review-note before alpha-rule/unit-check (the control).
    assert [c["id"] for c in audit["cases"]] == [str(s.case["aud1"]), str(s.case["ctl"])]
    assert disagree["cases"][0] == {
        "id": str(s.case["dis1"]),
        "property_id": "alpha-rule",
        "property_title": "Alpha rule",
        "kind_id": "unit-check",
        "kind_label": "Unit check",
        "state": "open",
        "ruling": None,
    }
    # The control is presented under the property it was shown for.
    assert audit["cases"][1]["property_id"] == "alpha-rule"
    assert_blind(queue["groups"])


@pytest.mark.asyncio
async def test_run_is_judging_while_its_task_runs(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session, parent_status="running")
    _as(OWNER)
    [run] = (await client.get("/api/v1/evals/runs")).json()["runs"]
    assert run["status"] == "judging"
    resp = await client.get(f"{base(s)}/result")
    assert resp.status_code == 409


# -- case: blind before ruling, revealed after -------------------------------------------------


@pytest.mark.asyncio
async def test_case_is_blind_before_ruling_and_reveals_after(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session)
    _as(OWNER)
    before = (await client.get(f"{base(s)}/cases/{s.case['ctl']}")).json()
    assert before["ruling"] is None and before["reveal"] is None
    assert before["group"] == "audit"
    assert before["position"] == {"index": 4, "of": 4}
    assert before["property"] == {
        "id": "alpha-rule",
        "title": "Alpha rule",
        "statement": PROPERTIES["alpha-rule"],
    }
    assert before["artefact"] == {
        "kind_id": "unit-check",
        "kind_label": "Unit check",
        "text": ARTEFACT,
        "line_count": 5,
    }
    # seat_order "j2,j1": seat a is j2.
    assert [o["seat"] for o in before["opinions"]] == ["a", "b"]
    assert before["opinions"][0]["evidence_lines"] == [4]
    assert set(before) == {
        "id", "run_id", "group", "position", "property", "artefact", "opinions", "ruling",
        "reveal",
    }  # fmt: skip
    assert_blind({k: v for k, v in before.items() if k != "artefact"})

    resp = await rule(client, s, "ctl", "does_not", note="about another rule", opened_full=True)
    assert resp.status_code == 200
    after = resp.json()
    assert after["ruling"]["verdict"] == "does_not"
    assert after["ruling"]["note"] == "about another rule"
    assert after["ruling"]["opened_full"] is True and after["ruling"]["ruled_at"]
    assert after["reveal"] == {
        "answered_by": "model-x",
        "wording": "terse",
        "seats": {"a": "judge-model-two", "b": "judge-model-one"},
        "was_control": True,
        "control_expected": "does_not",
    }
    assert (await client.get(f"{base(s)}/cases/{s.case['ctl']}")).json() == after


@pytest.mark.asyncio
async def test_failed_judgement_has_null_verdict(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session)
    _as(OWNER)
    case = (await client.get(f"{base(s)}/cases/{s.case['dis2']}")).json()
    assert case["position"] == {"index": 2, "of": 4} and case["group"] == "disagree"
    by_seat = {o["seat"]: o for o in case["opinions"]}
    assert by_seat["a"]["status"] == "ok" and by_seat["a"]["verdict"] == "tests"
    assert by_seat["b"] == {
        "seat": "b",
        "verdict": None,
        "evidence": "",
        "evidence_lines": [],
        "missing": "",
        "status": "failed",
    }


@pytest.mark.asyncio
async def test_ruling_errors(client: httpx.AsyncClient, db_session: AsyncSession) -> None:
    s = await seed(db_session)
    _as(OWNER)
    assert (await rule(client, s, "dis1", "maybe")).status_code == 422
    assert (await rule(client, s, "dis1", "tests", note="x" * 2001)).status_code == 422
    assert (await rule(client, s, "ok", "tests")).status_code == 409
    assert (await client.get(f"{base(s)}/cases/{s.case['ok']}")).status_code == 404
    missing = uuid.uuid4()
    assert (
        await client.post(f"{base(s)}/cases/{missing}/ruling", json={"verdict": "tests"})
    ).status_code == 404
    wrong_run = f"/api/v1/evals/runs/{uuid.uuid4()}/cases/{s.case['dis1']}/ruling"
    assert (await client.post(wrong_run, json={"verdict": "tests"})).status_code == 404


@pytest.mark.asyncio
async def test_rulings_append_and_the_latest_counts(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session)
    _as(OWNER)
    assert (await rule(client, s, "dis1", "tests")).status_code == 200
    second = await rule(client, s, "dis1", "partly", note="changed my mind")
    assert second.json()["ruling"]["verdict"] == "partly"
    rows = (
        (await db_session.execute(select(EvalRuling).where(EvalRuling.case_id == s.case["dis1"])))
        .scalars()
        .all()
    )
    assert sorted(r.verdict for r in rows) == ["partly", "tests"]
    assert {r.ruled_by for r in rows} == {"owner-a"} and {r.org_id for r in rows} == {ORG}
    queue = (await client.get(f"{base(s)}/queue")).json()
    first = queue["groups"][0]["cases"][0]
    assert first["state"] == "ruled" and first["ruling"] == "partly"
    assert queue["run"]["ruled"] == 1 and queue["run"]["needs_ruling"] == 3


# -- result -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_result_is_409_until_every_ruling_then_matches_the_data(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session)
    _as(OWNER)
    resp = await client.get(f"{base(s)}/result")
    assert resp.status_code == 409
    assert resp.json() == {"detail": "4 cases still need a ruling", "needs_ruling": 4}

    await rule(client, s, "dis1", "tests")
    await rule(client, s, "dis1", "partly")
    await rule(client, s, "dis2", "tests")
    await rule(client, s, "aud1", "tests")
    resp = await client.get(f"{base(s)}/result")
    assert resp.json()["needs_ruling"] == 1
    await rule(client, s, "ctl", "does_not")

    resp = await client.get(f"{base(s)}/result")
    assert resp.status_code == 200
    body = resp.json()
    assert body["run"]["status"] == "complete" and body["run"]["ruled"] == 4

    judges = {j["id"]: j for j in body["judges"]}
    assert judges["j1"] == {
        "id": "j1",
        "model": "judge-model-one",
        "controls_caught": 1,
        "controls_shown": 2,
        "counted": True,  # 0.5 >= 0.5
        "agrees_with_person": {"n": 2, "of": 4},
    }
    assert judges["j2"]["agrees_with_person"] == {"n": 2, "of": 3}  # its failed one is excluded

    # Non-control pairs both judged: (tests, partly), (tests, tests), (partly, partly).
    # p_o = 2/3; p_e = 2/3 x 1/3 + 1/3 x 2/3 = 4/9; kappa = (2/9) / (5/9) = 0.4
    assert body["agreement"] == {"cases": 3, "agree": 2, "disagree": 1, "kappa": 0.4}

    models = {m["model"]: m for m in body["models"]}
    assert models["model-x"] == {
        "model": "model-x",
        "judged": 2,
        "not_judged": 1,
        "tests": 1,
        "partly": 1,
        "does_not": 0,
        "decided_by_person": 2,
        "by_wording": [{"wording": "terse", "judged": 2, "tests": 1, "partly": 1, "does_not": 0}],
    }
    assert models["model-y"]["by_wording"] == [
        {"wording": "terse", "judged": 1, "tests": 0, "partly": 1, "does_not": 0},
        {"wording": "verbose", "judged": 1, "tests": 1, "partly": 0, "does_not": 0},
    ]
    cases = {c["id"]: c for c in body["cases"]}
    assert len(cases) == 7
    ctl = cases[str(s.case["ctl"])]
    assert ctl["is_control"] is True and ctl["final"] == "does_not" and ctl["ruling"] == "does_not"
    assert ctl["verdicts"] == {"j1": "tests", "j2": "tests"}
    assert cases[str(s.case["ctl_caught"])]["final"] == "does_not"
    assert cases[str(s.case["ok"])]["final"] == "partly"
    assert cases[str(s.case["ok"])]["ruling"] is None
    assert cases[str(s.case["dis2"])]["verdicts"] == {"j1": "tests", "j2": None}
    nj = cases[str(s.case["nj"])]
    assert nj["final"] is None and nj["verdicts"] == {"j1": None, "j2": None}
    assert ARTEFACT.splitlines()[1].strip() not in json.dumps(body)


@pytest.mark.asyncio
async def test_result_flags_judges_under_the_pass_rate(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed(db_session, pass_rate=0.9)
    _as(OWNER)
    for name, verdict in (("dis1", "partly"), ("dis2", "tests"), ("aud1", "tests")):
        await rule(client, s, name, verdict)
    await rule(client, s, "ctl", "does_not")
    body = (await client.get(f"{base(s)}/result")).json()
    assert all(j["counted"] is False for j in body["judges"])


async def seed_stopped_after_controls(db: AsyncSession) -> Seeded:
    """A run the worker stopped after the controls: j2 was not counted.

    The controls are judged (j1 caught both; j2 answered ``tests`` on one and
    failed the other), the cases were never judged, and nothing is marked for a
    person. The parent task completed normally.
    """
    s = Seeded()
    db.add(
        SwarmTask(
            id=s.run,
            description="judge item",
            org_id=ORG,
            status="completed",
            payload={
                "credit_autopilot": {
                    "item_id": "judge-stage",
                    "judge": {
                        "properties": PROPERTIES,
                        "judges": [
                            {"id": "j1", "provider": "anthropic", "model": "judge-model-one"},
                            {"id": "j2", "provider": "otherco", "model": "judge-model-two"},
                        ],
                        "control_pass_rate": 0.9,
                    },
                },
                "result": {"summary": {"stopped_after_controls": ["j2"]}},
            },
        )
    )
    # name: (own property, presented, kind, model, control, state, j1, j2)
    rows = {
        "ctl1": ("beta-rule", "alpha-rule", "unit-check", "model-x", True, "judged",
                 "does_not", "tests"),
        "ctl2": ("gamma-rule", "beta-rule", "unit-check", "model-y", True, "judged",
                 "does_not", None),
        "nj1": ("alpha-rule", "alpha-rule", "unit-check", "model-x", False, "not_judged",
                None, None),
        "nj2": ("beta-rule", "beta-rule", "unit-check", "model-x", False, "not_judged",
                None, None),
        "nj3": ("gamma-rule", "gamma-rule", "unit-check", "model-y", False, "not_judged",
                None, None),
    }  # fmt: skip
    for name, (own, shown, kind, model, control, state, v1, v2) in rows.items():
        source = uuid.uuid4()
        db.add(
            SwarmTask(
                id=source,
                description="stored answer",
                org_id=ORG,
                status="completed",
                payload={"result": {"content": ARTEFACT}},
            )
        )
        case_id = uuid.uuid4()
        s.case[name] = case_id
        db.add(
            EvalCase(
                id=case_id,
                org_id=ORG,
                run_id=s.run,
                source_task_id=source,
                answering_model=model,
                target_id=f"{own}.{kind}.terse",
                property_id=own,
                kind_id=kind,
                wording="terse",
                is_control=control,
                control_expected="does_not" if control else None,
                presented_property_id=shown,
                needs_person=None,
                seat_order="j1,j2",
                state=state,
            )
        )
        if state == "judged":
            db.add(_judgement(case_id, "j1", v1, ORG))
            db.add(_judgement(case_id, "j2", v2, ORG))
    await db.commit()
    return s


@pytest.mark.asyncio
async def test_a_run_stopped_after_the_controls_is_complete_and_has_a_result(
    client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    s = await seed_stopped_after_controls(db_session)
    _as(OWNER)
    expected_run = {
        "id": str(s.run),
        "label": "judge-stage",
        "status": "complete",
        "cases_total": 5,
        "cases_judged": 2,
        "cases_not_judged": 3,
        "needs_ruling": 0,
        "ruled": 0,
    }
    [run] = (await client.get("/api/v1/evals/runs")).json()["runs"]
    assert {k: v for k, v in run.items() if k != "created_at"} == expected_run

    queue = (await client.get(f"{base(s)}/queue")).json()
    assert queue["run"] == run
    assert queue["groups"] == [{"key": "disagree", "cases": []}, {"key": "audit", "cases": []}]
    # Nothing is queued, so no case can be opened or ruled on.
    assert (await client.get(f"{base(s)}/cases/{s.case['ctl1']}")).status_code == 404
    assert (await rule(client, s, "ctl1", "does_not")).status_code == 409

    resp = await client.get(f"{base(s)}/result")
    assert resp.status_code == 200
    body = resp.json()
    assert body["run"] == run
    judges = {j["id"]: j for j in body["judges"]}
    assert judges["j1"] == {
        "id": "j1",
        "model": "judge-model-one",
        "controls_caught": 2,
        "controls_shown": 2,
        "counted": True,
        "agrees_with_person": {"n": 0, "of": 0},
    }
    assert judges["j2"]["controls_caught"] == 0 and judges["j2"]["controls_shown"] == 2
    assert judges["j2"]["counted"] is False
    # No case outside the controls was judged by both judges.
    assert body["agreement"] == {"cases": 0, "agree": 0, "disagree": 0, "kappa": None}
    models = {m["model"]: m for m in body["models"]}
    assert (models["model-x"]["judged"], models["model-x"]["not_judged"]) == (0, 2)
    assert (models["model-y"]["judged"], models["model-y"]["not_judged"]) == (0, 1)
    assert all(m["tests"] == m["partly"] == m["does_not"] == 0 for m in body["models"])
    cases = {c["id"]: c for c in body["cases"]}
    for name in ("nj1", "nj2", "nj3"):
        assert cases[str(s.case[name])]["final"] is None
        assert cases[str(s.case[name])]["verdicts"] == {"j1": None, "j2": None}
    # The judges split on the controls; with no ruling, those have no final verdict.
    assert cases[str(s.case["ctl1"])]["verdicts"] == {"j1": "does_not", "j2": "tests"}
    assert cases[str(s.case["ctl1"])]["final"] is None


# -- the worker writes what the API reads ---------------------------------------------------------


def _insert_columns(sql: str) -> list[str]:
    match = re.search(r"INSERT INTO \w+ \((.*?)\) VALUES", sql, re.DOTALL)
    assert match is not None
    return [c.strip() for c in match.group(1).split(",")]


def test_worker_insert_sql_matches_the_models() -> None:
    from selva_workers.jobs import credit_autopilot_judge as jm

    assert set(_insert_columns(jm.INSERT_CASE_SQL)) == set(EvalCase.__table__.columns.keys())
    assert set(_insert_columns(jm.INSERT_JUDGEMENT_SQL)) == set(
        EvalJudgement.__table__.columns.keys()
    )


def test_migration_creates_the_model_columns() -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect

    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    spec = importlib.util.spec_from_file_location(
        "_m0043", versions / "0043_add_eval_judge_tables.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (mod.revision, mod.down_revision) == ("0043", "0042")

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        SwarmTask.__table__.create(conn)
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
        insp = inspect(conn)
        for model in (EvalCase, EvalJudgement, EvalRuling):
            table = model.__table__
            assert {c["name"] for c in insp.get_columns(table.name)} == set(table.columns.keys())
            assert {i["name"] for i in insp.get_indexes(table.name)} == {
                i.name for i in table.indexes
            }
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
        assert not {"eval_cases", "eval_judgements", "eval_rulings"} & set(
            inspect(conn).get_table_names()
        )
