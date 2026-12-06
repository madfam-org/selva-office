"""Tests for the autopilot ``judge`` mode: policy, case planning, blind prompts,
retries, metering, budget stop, needs-a-person selection and control scores.

All stored answers here are invented; no model or network is called.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Callable
from typing import Any

import pytest

import selva_workers.inference as inference_mod
import selva_workers.metering as metering_mod
from selva_workers.jobs import credit_autopilot_exec as ex
from selva_workers.jobs import credit_autopilot_judge as jm
from selva_workers.jobs.credit_autopilot_judge_steps import (
    CORRECTIVE_NOTES,
    EVIDENCE_DIAGNOSTIC_CHARS,
    EVIDENCE_MIN_RUN_CHARS,
    EVIDENCE_MIN_RUN_SHARE,
    AnswerStats,
    CaseOutcome,
    JudgementError,
    JudgeSpec,
    PlannedCase,
    StoredAnswer,
    char_class,
    check_verdict,
    control_scores,
    longest_match,
    longest_match_chars,
    parse_judge_config,
    parse_verdict,
    plan_cases,
    select_answers,
    select_for_person,
)
from selva_workers.jobs.credit_autopilot_policy import (
    JUDGE_TIER,
    AutopilotConfig,
    BacklogError,
    GrantView,
    Selection,
    parse_backlog,
    plan_dispatch,
)

GRANT = GrantView("g", "anthropic", 100.0, 80.0, 36000, "behind", 5.0, 8.0, True)

JUDGE_BLOCK: dict[str, Any] = {
    "source_items": ["answers-first", "answers-second"],
    "properties": {
        "gamma-rule": "Every gamma request is rejected after the limit.",
        "alpha-rule": "Alpha values are always written in order.",
        "beta-rule": "Beta tokens are cleared on sign-out.",
    },
    "kinds": {
        "unit-check": "A unit test file.",
        "review-note": "A written code review.",
    },
    "judges": [
        {"id": "j1", "provider": "anthropic", "model": "judge-model-one"},
        {"id": "j2", "provider": "otherco", "model": "judge-model-two"},
    ],
    "controls": {"per_property_kind": 1, "rotation": 1, "wording": "terse"},
    "audit_sample": {"size": 4, "seed": 7, "min_per_verdict": 1},
    "control_pass_rate": 0.9,
}


def judge_item(**overrides: Any) -> dict[str, Any]:
    block = copy.deepcopy(JUDGE_BLOCK)
    block.update(overrides.pop("judge", {}))
    return {
        "id": "judge-stage",
        "mode": "judge",
        "budget_share": 0.2,
        "max_output_tokens": 500,
        "judge": block,
        **overrides,
    }


def backlog(*items: dict[str, Any]) -> dict[str, Any]:
    return {"schema": "selva.credit-investment-backlog/v1", "items": list(items)}


def parsed_item(**overrides: Any) -> Any:
    [item] = parse_backlog(backlog(judge_item(**overrides)))
    return item


# -- policy ---------------------------------------------------------------------------


def test_valid_judge_item_parses_and_is_dispatched_without_a_tier() -> None:
    item = parsed_item(parallel=1)
    cfg = item.judge
    assert item.mode == "judge" and item.tiers == ()
    assert [p for p, _ in cfg.properties] == ["alpha-rule", "beta-rule", "gamma-rule"]
    assert [j.id for j in cfg.judges] == ["j1", "j2"]
    assert cfg.controls_rotation == 1 and cfg.controls_wording == "terse"
    assert (cfg.audit_size, cfg.audit_seed, cfg.audit_min_per_verdict) == (4, 7, 1)
    decision = plan_dispatch(GRANT, [item], {}, AutopilotConfig())
    [sel] = decision.selections
    assert sel.tier == JUDGE_TIER and sel.model == "judge-model-one+judge-model-two"


def test_judge_item_skipped_when_remaining_cannot_cover_it() -> None:
    item = parsed_item(budget_share=0.9)  # 90 > 80 - 2
    decision = plan_dispatch(GRANT, [item], {}, AutopilotConfig())
    assert decision.selections == []
    assert decision.skipped["judge-stage"] == "remaining cannot cover the judge item"


def _without(key: str) -> dict[str, Any]:
    block = copy.deepcopy(JUDGE_BLOCK)
    block.pop(key)
    return block


MALFORMED: list[tuple[dict[str, Any], str]] = [
    ({"judge": None}, "needs a 'judge' mapping"),
    ({"judge": {"source_items": []}}, "source_items must be a non-empty list"),
    ({"judge": {"source_items": ["a", "a"]}}, "source_items must be distinct"),
    ({"judge": {"source_items": ["judge-stage"]}}, "cannot name the judge item itself"),
    ({"judge": {"properties": {}}}, "properties must be a non-empty mapping"),
    ({"judge": {"properties": {"a.b": "x", "c": "y"}}}, "properties id 'a.b'"),
    ({"judge": {"properties": {"a": "", "c": "y"}}}, "needs a plain-words text"),
    ({"judge": {"kinds": ["unit-check"]}}, "kinds must be a non-empty mapping"),
    ({"judge": {"judges": [{"id": "j1", "provider": "p", "model": "m"}]}}, "exactly two"),
    (
        {"judge": {"judges": [{"id": "j1", "provider": "p"}, {"id": "j2", "provider": "p"}]}},
        "needs id, provider and model",
    ),
    (
        {
            "judge": {
                "judges": [
                    {"id": "j1", "provider": "p", "model": "m"},
                    {"id": "j1", "provider": "q", "model": "n"},
                ]
            }
        },
        "different ids",
    ),
    ({"judge": {"controls": None}}, "controls must be a mapping"),
    (
        {"judge": {"controls": {"per_property_kind": 0, "rotation": 1, "wording": "w"}}},
        "per_property_kind must be >= 1",
    ),
    (
        {"judge": {"controls": {"per_property_kind": 1, "rotation": 3, "wording": "w"}}},
        "maps every property onto itself",
    ),
    (
        {"judge": {"controls": {"per_property_kind": 1, "rotation": "1", "wording": "w"}}},
        "rotation must be an integer",
    ),
    (
        {"judge": {"controls": {"per_property_kind": 1, "rotation": 1, "wording": "a.b"}}},
        "wording must be a wording id",
    ),
    ({"judge": {"audit_sample": None}}, "audit_sample must be a mapping"),
    (
        {"judge": {"audit_sample": {"size": 2, "seed": 1, "min_per_verdict": 1}}},
        "at least 3 x min_per_verdict",
    ),
    (
        {"judge": {"audit_sample": {"size": 3, "seed": -1, "min_per_verdict": 1}}},
        "seed must be >= 0",
    ),
    ({"judge": {"control_pass_rate": 1.5}}, r"control_pass_rate must be in \[0, 1\]"),
    ({"judge": {"control_pass_rate": "high"}}, "control_pass_rate must be a number"),
    ({"tiers": ["gigantic"]}, "tiers must be"),
]


@pytest.mark.parametrize(("overrides", "message"), MALFORMED)
def test_malformed_judge_items_are_rejected(overrides: dict[str, Any], message: str) -> None:
    raw = judge_item(**{k: v for k, v in overrides.items() if k != "judge"})
    if "judge" in overrides:
        if overrides["judge"] is None:
            raw.pop("judge")
        else:
            raw["judge"].update(overrides["judge"])
    with pytest.raises(BacklogError, match=message):
        parse_backlog(backlog(raw))


def test_single_property_cannot_build_controls() -> None:
    raw = judge_item(judge={"properties": {"alpha-rule": "Alpha."}})
    with pytest.raises(BacklogError, match="at least two properties"):
        parse_backlog(backlog(raw))


def test_judge_block_on_another_mode_is_rejected() -> None:
    raw = {
        "id": "x",
        "mode": "generate",
        "tiers": ["opus"],
        "budget_share": 0.1,
        "judge": copy.deepcopy(JUDGE_BLOCK),
    }
    with pytest.raises(BacklogError, match="only valid with mode judge"):
        parse_backlog(backlog(raw))


def test_live_backlog_still_parses() -> None:
    from selva_workers.jobs.credit_autopilot import load_backlog

    assert load_backlog()


# -- invented stored answers --------------------------------------------------------------

_COUNTER = iter(range(1, 10_000))


def answer(item: str, model: str, target: str, text: str) -> StoredAnswer:
    return StoredAnswer(f"task-{next(_COUNTER):04d}", item, model, target, text)


def body(tag: str) -> str:
    return f"def check_{tag}():\n    value = compute_{tag}()\n    assert value == 42\n"


def stored_answers() -> dict[str, list[StoredAnswer]]:
    first = [
        answer("answers-first", "model-x", "alpha-rule.unit-check.terse", body("ax_old")),
        answer("answers-first", "model-x", "beta-rule.unit-check.terse", body("bx")),
        answer("answers-first", "model-y", "alpha-rule.unit-check.terse", body("ay")),
        answer("answers-first", "model-y", "gamma-rule.review-note.terse", body("gy")),
        answer("answers-first", "model-x", "not-a-target", body("bad")),
        answer("answers-first", "model-x", "delta-rule.unit-check.terse", body("dx")),
    ]
    second = [
        answer("answers-second", "model-x", "alpha-rule.unit-check.terse", body("ax_new")),
        answer("answers-second", "model-y", "beta-rule.unit-check.verbose", body("byv")),
        answer("answers-second", "model-y", "alpha-rule.unit-check.terse", "   "),
    ]
    return {"answers-first": first, "answers-second": second}


class FakeStore:
    def __init__(self, answers: dict[str, list[StoredAnswer]]) -> None:
        self.answers = answers
        self.cases: dict[str, dict[str, Any]] = {}
        self.by_key: dict[str, str] = {}
        self.judgements: list[tuple[str, dict[str, Any]]] = []

    async def load_answers(self, item_id: str) -> list[StoredAnswer]:
        return list(self.answers.get(item_id, []))

    async def insert_cases(self, run_id: str, cases: Any) -> dict[str, str]:
        ids = {}
        for n, c in enumerate(cases):
            cid = f"case-{n:03d}"
            ids[c.key] = cid
            self.by_key[c.key] = cid
            self.cases[cid] = {"planned": c, "state": "not_judged", "needs_person": None}
        return ids

    async def save_judgement(self, case_id: str, judgement: dict[str, Any]) -> None:
        self.judgements.append((case_id, judgement))

    async def mark_judged(self, case_id: str) -> None:
        self.cases[case_id]["state"] = "judged"

    async def set_needs_person(self, reasons: dict[str, str]) -> None:
        for cid, reason in reasons.items():
            self.cases[cid]["needs_person"] = reason


def judge_config() -> Any:
    return parse_judge_config(copy.deepcopy(JUDGE_BLOCK), "judge-stage")


# -- selection and controls ------------------------------------------------------------


def test_latest_source_item_wins_and_empty_answers_never_count() -> None:
    stats = AnswerStats()
    by_item = list(stored_answers().items())
    selected = select_answers(by_item, stats)
    winner = selected[("model-x", "alpha-rule.unit-check.terse")]
    assert winner.item_id == "answers-second" and "ax_new" in winner.text
    # The later item's empty answer does not replace a real one.
    kept = selected[("model-y", "alpha-rule.unit-check.terse")]
    assert kept.item_id == "answers-first" and "ay" in kept.text
    assert stats.malformed_target == 1 and stats.empty_text == 1
    # Listing the items the other way round flips the winner.
    selected_rev = select_answers(list(reversed(by_item)))
    assert "ax_old" in selected_rev[("model-x", "alpha-rule.unit-check.terse")].text


def test_controls_are_built_by_rotation_from_real_answers_only() -> None:
    cfg = judge_config()
    stats = AnswerStats()
    answers = stored_answers()
    selected = select_answers(list(answers.items()), stats)
    plan = plan_cases(selected, cfg, stats)
    stored_ids = {a.source_task_id for item_answers in answers.values() for a in item_answers}

    # rotation 1 over [alpha, beta, gamma]: alpha <- beta, beta <- gamma, gamma <- alpha.
    controls = {(c.presented_property_id, c.kind_id): c for c in plan.controls}
    alpha = controls[("alpha-rule", "unit-check")]
    assert alpha.property_id == "beta-rule" and alpha.answer.target_id.startswith("beta-rule.")
    gamma = controls[("gamma-rule", "unit-check")]
    assert gamma.property_id == "alpha-rule" and gamma.wording == "terse"
    # No stored gamma-rule.unit-check.terse answer: that control is not built.
    assert ("beta-rule", "unit-check") not in controls
    # review-note: only gamma has one, which is the donor for beta.
    assert controls[("beta-rule", "review-note")].property_id == "gamma-rule"
    assert plan.controls_built == 3 and plan.controls_not_built == 3
    assert all(c.is_control and c.control_expected == "does_not" for c in plan.controls)
    assert all(c.answer.source_task_id in stored_ids for c in plan.all_cases)
    # Cases: configured property and kind only (delta-rule is not configured).
    assert stats.unconfigured == 1
    assert all(not c.is_control and c.presented_property_id == c.property_id for c in plan.cases)
    assert len(plan.cases) == 5
    # Seat order is deterministic per case and covers both orders.
    again = plan_cases(selected, cfg)
    assert [c.seat_order for c in again.all_cases] == [c.seat_order for c in plan.all_cases]


def test_seat_order_splits_roughly_half_each_way() -> None:
    from selva_workers.jobs.credit_autopilot_judge_steps import seat_order_for

    judges = [JudgeSpec("j1", "p", "m"), JudgeSpec("j2", "q", "n")]
    firsts = [seat_order_for(f"model|t{n}|p", judges)[0] for n in range(400)]
    assert 150 < firsts.count("j1") < 250


# -- the run with a stubbed router ---------------------------------------------------------


class FakeResponse:
    def __init__(self, content: str, provider: str, model: str) -> None:
        self.content = content
        self.provider = provider
        self.model = model
        self.usage = {"input_tokens": 100, "output_tokens": 20}


Reply = Callable[[str, str, int, int], str]


def first_line_of_artefact(prompt: str) -> str:
    return prompt.split("Artefact:\n", 1)[1].splitlines()[0]


def verdict_reply(verdict: str, evidence: str, missing: str = "") -> str:
    return json.dumps({"verdict": verdict, "evidence": evidence, "missing": missing})


def default_reply(judge_model: str, prompt: str, attempt: int, max_tokens: int) -> str:
    return verdict_reply("does_not", first_line_of_artefact(prompt), "nothing")


def base_prompt(prompt: str) -> str:
    """The judge prompt without a corrective note put before it."""
    return prompt[prompt.index("Property:\n") :]


class FakeRouter:
    def __init__(self, reply: Reply) -> None:
        self.reply = reply
        self.requests: list[Any] = []
        self.attempts: dict[tuple[str, str], int] = {}

    async def complete(self, request: Any) -> FakeResponse:
        self.requests.append(request)
        [provider] = request.policy.provider_allowlist
        model = request.policy.provider_models[provider]
        prompt = request.messages[0]["content"]
        # Attempts are counted per judgement, so a retry carrying a corrective
        # note counts as the same judgement's next attempt.
        key = (model, base_prompt(prompt))
        self.attempts[key] = self.attempts.get(key, 0) + 1
        content = self.reply(model, prompt, self.attempts[key], request.policy.max_tokens)
        return FakeResponse(content, provider, model)


class Harness:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        reply: Reply = default_reply,
        *,
        cost: float = 0.01,
        budget_share: float = 0.2,
        answers: dict[str, list[StoredAnswer]] | None = None,
        judge: dict[str, Any] | None = None,
    ) -> None:
        self.router = FakeRouter(reply)
        self.metered: list[dict[str, Any]] = []
        self.store = FakeStore(answers or stored_answers())
        item = parsed_item(parallel=1, budget_share=budget_share, judge=judge or {})
        sel = Selection(item=item, tier=JUDGE_TIER, model="m", reason="test")
        self.run = ex.ItemRun(None, "madfam", sel, GRANT, "parent-1", {"credit_autopilot": {}})
        self.pushes = 0

        async def meter(**kw: Any) -> None:
            self.metered.append(kw)

        async def push() -> None:
            self.pushes += 1

        monkeypatch.setattr(inference_mod, "get_model_router", lambda: self.router)
        monkeypatch.setattr(metering_mod, "meter_inference_call", meter)
        monkeypatch.setattr(jm, "step_cost", lambda _p, _m, _u: cost)
        monkeypatch.setattr(self.run, "push_progress", push)

    def go(self) -> dict[str, Any]:
        return asyncio.run(jm.run_judge(self.run, self.store))

    def judgements_for(self, judge_id: str) -> list[tuple[str, dict[str, Any]]]:
        return [(c, j) for c, j in self.store.judgements if j["judge_id"] == judge_id]


def test_run_judges_controls_first_and_stores_every_judgement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    result = h.go()
    cases = h.store.cases
    assert len(cases) == 8  # 3 controls + 5 cases
    order = [cid for cid, _ in h.store.judgements]
    control_ids = [cid for cid, c in cases.items() if c["planned"].is_control]
    assert set(order[: 2 * len(control_ids)]) == set(control_ids)
    assert all(c["state"] == "judged" for c in cases.values())
    assert len(h.store.judgements) == 16
    summary = result["summary"]
    assert summary["cases_total"] == 8 and summary["cases_not_judged"] == 0
    assert summary["stopped_after_controls"] == []
    assert all(s["counted"] for s in result["judges"])
    assert summary["controls_built"] == 3 and summary["controls_not_built"] == 3
    assert h.run.payload["credit_autopilot"]["judge"]["control_pass_rate"] == 0.9
    # No artefact text in the parent's result.
    assert "compute_" not in json.dumps(result)


def test_prompts_carry_none_of_the_blind_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(monkeypatch)
    h.go()
    forbidden = [
        "model-x",
        "model-y",
        "terse",
        "verbose",
        "answers-first",
        "answers-second",
        "judge-stage",
        "control",
        "j1",
        "j2",
        "judge-model-one",
        "judge-model-two",
        "alpha-rule",
        "beta-rule",
        "gamma-rule",
    ]
    assert h.router.requests
    for request in h.router.requests:
        text = request.messages[0]["content"] + "\n" + (request.system_prompt or "")
        for word in forbidden:
            assert word not in text, word
    # A control shows the PRESENTED property's statement with the donor's artefact.
    control = next(
        c["planned"]
        for c in h.store.cases.values()
        if c["planned"].is_control and c["planned"].presented_property_id == "alpha-rule"
    )
    prompts = [r.messages[0]["content"] for r in h.router.requests]
    assert any(
        "Alpha values are always written in order." in p and control.answer.text in p
        for p in prompts
    )
    control_prompt = next(p for p in prompts if "Alpha values" in p and control.answer.text in p)
    assert "Beta tokens are cleared" not in control_prompt


def test_invalid_evidence_is_retried_twice_then_stored_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        if model == "judge-model-two":
            return verdict_reply("tests", "this line is not in the artefact")
        if attempt == 1:
            return "not json at all"
        return verdict_reply("partly", first_line_of_artefact(prompt), "the assert")

    # Pass rate 0: a judge shown controls is counted whatever it answered, so
    # the run goes on to the cases (the gate is tested on its own below).
    h = Harness(monkeypatch, reply, judge={"control_pass_rate": 0.0})
    h.go()
    j2 = h.judgements_for("j2")
    assert j2 and all(j["status"] == "failed" for _, j in j2)
    assert all(j["failure_reason"] == "evidence not found in the artefact" for _, j in j2)
    assert all(j["verdict"] is None for _, j in j2)
    j1 = h.judgements_for("j1")
    assert all(j["status"] == "ok" and j["verdict"] == "partly" for _, j in j1)
    assert all([a["outcome"] for a in j["usage"]["attempts"]] == ["invalid", "ok"] for _, j in j1)
    # j1: the first call and one retry; j2: the first call and two retries.
    models = [r.policy.provider_models[r.policy.provider_allowlist[0]] for r in h.router.requests]
    assert models.count("judge-model-one") == 2 * len(j1)
    assert models.count("judge-model-two") == 3 * len(j2)
    assert all(
        [a["reason"] for a in j["usage"]["attempts"]] == ["evidence_not_found"] * 3 for _, j in j2
    )
    # A failed judgement means the judges disagree.
    assert all(c["needs_person"] == "disagree" for c in h.store.cases.values())


def test_empty_reply_is_retried_with_twice_the_output_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        if attempt == 1:
            return ""
        return verdict_reply("tests", first_line_of_artefact(prompt))

    h = Harness(monkeypatch, reply)
    h.go()
    caps = [r.policy.max_tokens for r in h.router.requests]
    assert caps[:2] == [500, 1000]
    assert set(caps) == {500, 1000}
    assert all(j["status"] == "ok" for _, j in h.store.judgements)


def test_every_call_is_metered_including_failed_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        return "" if model == "judge-model-one" else "{broken"

    h = Harness(monkeypatch, reply)
    h.go()
    calls = len(h.router.requests)
    assert calls == 3 * len(h.store.judgements)
    assert len(h.metered) == calls
    assert all(m["task_id"] == "parent-1" for m in h.metered)
    assert all(j["status"] == "failed" for _, j in h.store.judgements)
    # The grant judge is charged to the grant tally; the other is counted only.
    assert h.run.tally.calls == calls
    grant_calls = sum(1 for m in h.metered if m["provider"] == "anthropic")
    assert h.run.tally.spent_usd == pytest.approx(0.01 * grant_calls)
    other = [r for r in h.router.requests if r.policy.provider_allowlist == ["otherco"]]
    assert other and all(r.policy.org_id is None for r in other)
    assert all(
        r.policy.org_id == "madfam"
        for r in h.router.requests
        if r.policy.provider_allowlist == ["anthropic"]
    )


def test_budget_stop_leaves_cases_not_judged(monkeypatch: pytest.MonkeyPatch) -> None:
    # Item budget = 0.05 x 100 = 5; each grant call costs 1; one grant call per case.
    h = Harness(monkeypatch, cost=1.0, budget_share=0.05)
    result = h.go()
    states = [c["state"] for c in h.store.cases.values()]
    assert states.count("judged") == 5 and states.count("not_judged") == 3
    progress = result["progress"]
    assert progress["budget_reached"] is True
    assert progress["cases_not_judged"] == 3 and progress["targets_skipped_budget"] == 3
    not_judged = [c for c in h.store.cases.values() if c["state"] == "not_judged"]
    assert all(c["needs_person"] is None for c in not_judged)
    # The controls were judged first.
    assert all(c["state"] == "judged" for c in h.store.cases.values() if c["planned"].is_control)


def test_control_score_flags_a_weak_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        verdict = "tests" if model == "judge-model-two" else "does_not"
        return verdict_reply(verdict, first_line_of_artefact(prompt))

    h = Harness(monkeypatch, reply)
    result = h.go()
    scores = {s["id"]: s for s in result["judges"]}
    assert scores["j1"]["controls_caught"] == 3 and scores["j1"]["controls_shown"] == 3
    assert scores["j1"]["counted"] is True
    assert scores["j2"]["controls_caught"] == 0 and scores["j2"]["counted"] is False


# -- stop after the controls -------------------------------------------------------------


def _spy_needs_person(h: Harness) -> list[dict[str, str]]:
    calls: list[dict[str, str]] = []
    real = h.store.set_needs_person

    async def spy(reasons: dict[str, str]) -> None:
        calls.append(dict(reasons))
        await real(reasons)

    h.store.set_needs_person = spy  # type: ignore[method-assign]
    return calls


def _case_prompts(h: Harness) -> set[str]:
    """The prompts the non-control cases would have been sent with."""
    cfg = h.run.sel.item.judge
    props, kinds = cfg.property_map, cfg.kind_map
    return {
        jm.judge_prompt(props[p.presented_property_id], kinds[p.kind_id], p.answer.text)
        for p in (c["planned"] for c in h.store.cases.values())
        if not p.is_control
    }


def _assert_stopped_after_controls(
    h: Harness, result: dict[str, Any], stopped: list[str], calls_per_control: int
) -> None:
    cases = h.store.cases
    controls = [cid for cid, c in cases.items() if c["planned"].is_control]
    assert len(controls) == 3 and len(cases) == 8
    # Only the controls were sent; no case prompt ever reached a judge.
    assert len(h.router.requests) == calls_per_control * len(controls)
    sent = {r.messages[0]["content"] for r in h.router.requests}
    assert not sent & _case_prompts(h)
    assert {cid for cid, _ in h.store.judgements} == set(controls)
    for cid, c in cases.items():
        assert c["state"] == ("judged" if cid in controls else "not_judged")
        assert c["needs_person"] is None  # controls included
    summary = result["summary"]
    assert summary["stopped_after_controls"] == stopped
    assert (summary["cases_total"], summary["cases_judged"], summary["cases_not_judged"]) == (
        8,
        3,
        5,
    )
    assert summary["needs_person"] == {"disagree": 0, "audit": 0}
    progress = result["progress"]
    assert progress["targets_total"] == 8 and progress["targets_done"] == 3
    assert progress["cases_judged"] == 3 and progress["cases_not_judged"] == 5
    assert progress["budget_reached"] is False
    scores = {s["id"]: s for s in result["judges"]}
    assert [j for j, s in scores.items() if not s["counted"]] == stopped
    assert all(s["controls_shown"] == 3 for s in scores.values())


def test_a_judge_failing_every_control_stops_the_run_after_the_controls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        verdict = "tests" if model == "judge-model-two" else "does_not"
        return verdict_reply(verdict, first_line_of_artefact(prompt))

    h = Harness(monkeypatch, reply)
    needs_calls = _spy_needs_person(h)
    result = h.go()  # completes: no exception, so the item is not retried
    # One valid reply per judge per control.
    _assert_stopped_after_controls(h, result, ["j2"], calls_per_control=2)
    assert needs_calls == []
    scores = {s["id"]: s for s in result["judges"]}
    assert scores["j1"]["controls_caught"] == 3 and scores["j2"]["controls_caught"] == 0


def _always_invalid(model: str, prompt: str, attempt: int, cap: int) -> str:
    if model == "judge-model-two":
        return "{broken"
    return verdict_reply("does_not", first_line_of_artefact(prompt))


def _always_raises(model: str, prompt: str, attempt: int, cap: int) -> str:
    if model == "judge-model-two":
        raise ConnectionError("provider unavailable")
    return verdict_reply("does_not", first_line_of_artefact(prompt))


@pytest.mark.parametrize("reply", [_always_invalid, _always_raises], ids=["invalid", "raises"])
def test_a_judge_that_cannot_answer_stops_the_run_after_the_controls(
    monkeypatch: pytest.MonkeyPatch, reply: Reply
) -> None:
    h = Harness(monkeypatch, reply)
    needs_calls = _spy_needs_person(h)
    result = h.go()
    # j1 answers once per control; j2 is tried three times (first call + two retries).
    _assert_stopped_after_controls(h, result, ["j2"], calls_per_control=4)
    assert needs_calls == []
    j2 = h.judgements_for("j2")
    assert len(j2) == 3 and all(j["status"] == "failed" for _, j in j2)


def test_two_good_judges_go_on_to_the_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        # Both judges catch every control; on the cases they split.
        verdict = "does_not"
        if prompt in case_prompts and model == "judge-model-two":
            verdict = "partly"
        return verdict_reply(verdict, first_line_of_artefact(prompt))

    case_prompts: set[str] = set()
    h = Harness(monkeypatch, reply)
    needs_calls = _spy_needs_person(h)
    real_insert = h.store.insert_cases

    async def insert(run_id: str, cases: Any) -> dict[str, str]:
        ids = await real_insert(run_id, cases)
        case_prompts.update(_case_prompts(h))
        return ids

    h.store.insert_cases = insert  # type: ignore[method-assign]
    result = h.go()
    assert result["summary"]["stopped_after_controls"] == []
    assert all(c["state"] == "judged" for c in h.store.cases.values())
    assert len(h.router.requests) == 2 * 8
    assert len(needs_calls) == 1
    non_controls = [c for c in h.store.cases.values() if not c["planned"].is_control]
    assert all(c["needs_person"] == "disagree" for c in non_controls)
    assert result["summary"]["needs_person"] == {"disagree": 5, "audit": 0}


def test_a_plan_without_controls_has_no_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        verdict = "tests" if model == "judge-model-two" else "does_not"
        return verdict_reply(verdict, first_line_of_artefact(prompt))

    # No stored answer has this wording, so no control is built.
    controls = {"per_property_kind": 1, "rotation": 1, "wording": "unused"}
    h = Harness(monkeypatch, reply, judge={"controls": controls})
    result = h.go()
    summary = result["summary"]
    assert summary["controls_built"] == 0 and summary["stopped_after_controls"] == []
    assert summary["cases_total"] == 5 and summary["cases_not_judged"] == 0
    assert all(c["state"] == "judged" for c in h.store.cases.values())
    assert all(c["needs_person"] == "disagree" for c in h.store.cases.values())
    # Shown no control, neither judge is counted; that alone does not stop a run.
    assert all(s["counted"] is False for s in result["judges"])


# -- needs a person ---------------------------------------------------------------------


def _outcome(key: str, a: str | None, b: str | None, control: bool = False) -> CaseOutcome:
    return CaseOutcome(key, control, {"j1": a, "j2": b})


def test_needs_person_selection_is_seeded_and_includes_missed_controls() -> None:
    cfg = judge_config()  # size 4, seed 7, min_per_verdict 1
    outcomes = [_outcome(f"t{n:02d}", "tests", "tests") for n in range(10)]
    outcomes += [_outcome(f"p{n:02d}", "partly", "partly") for n in range(3)]
    outcomes += [_outcome("d00", "does_not", "does_not")]
    outcomes += [
        _outcome("split", "tests", "partly"),
        _outcome("failed", "tests", None),
        _outcome("ctl-missed", "tests", "tests", control=True),
        _outcome("ctl-caught", "does_not", "does_not", control=True),
        _outcome("ctl-split", "does_not", "partly", control=True),
    ]
    picked = select_for_person(outcomes, cfg)
    assert picked == select_for_person(list(reversed(outcomes)), cfg)
    assert picked["split"] == picked["failed"] == picked["ctl-split"] == "disagree"
    assert picked["ctl-missed"] == "audit"
    assert "ctl-caught" not in picked
    sampled = [k for k, r in picked.items() if r == "audit" and not k.startswith("ctl-")]
    assert len(sampled) == 4
    assert "d00" in sampled  # the only does_not case is always taken
    assert any(k.startswith("p") for k in sampled) and any(k.startswith("t") for k in sampled)
    assert set(picked.values()) <= {"disagree", "audit"}
    other_seed = parse_judge_config(
        {
            **copy.deepcopy(JUDGE_BLOCK),
            "audit_sample": {"size": 4, "seed": 8, "min_per_verdict": 1},
        },
        "judge-stage",
    )
    assert select_for_person(outcomes, other_seed).keys() >= {"split", "failed", "ctl-missed"}


def test_audit_sample_takes_all_when_fewer_than_size() -> None:
    cfg = judge_config()
    outcomes = [_outcome("a", "tests", "tests"), _outcome("b", "partly", "partly")]
    assert select_for_person(outcomes, cfg) == {"a": "audit", "b": "audit"}


def test_control_scores_pure() -> None:
    judges = [JudgeSpec("j1", "p", "m1"), JudgeSpec("j2", "q", "m2")]
    outcomes = [
        _outcome(f"c{n}", "does_not", "does_not" if n < 8 else "tests", control=True)
        for n in range(10)
    ] + [_outcome("case", "tests", "tests")]
    scores = {s["id"]: s for s in control_scores(outcomes, judges, 0.9)}
    assert (scores["j1"]["controls_caught"], scores["j1"]["controls_shown"]) == (10, 10)
    assert scores["j1"]["counted"] is True
    assert (scores["j2"]["controls_caught"], scores["j2"]["counted"]) == (8, False)
    none_shown = control_scores([_outcome("case", "tests", "tests")], judges, 0.9)
    assert all(s["counted"] is False for s in none_shown)


def test_parse_verdict_rules() -> None:
    art = "line one\n    assert   total == 3\n"
    ok = parse_verdict(verdict_reply("tests", "assert total == 3"), art)
    assert ok == {"verdict": "tests", "evidence": "assert total == 3", "missing": ""}
    for reply, reason, code in [
        ("nope", "not JSON", "not_json"),
        ("[1, 2]", "not a JSON object", "not_object"),
        (verdict_reply("maybe", "line one"), "unknown verdict", "unknown_verdict"),
        (json.dumps({"verdict": "tests"}), "evidence missing", "evidence_missing"),
        (verdict_reply("tests", "line two"), "not found", "evidence_not_found"),
    ]:
        with pytest.raises(JudgementError, match=reason) as info:
            parse_verdict(reply, art)
        assert info.value.code == code
        assert set(info.value.detail) == (
            {
                "evidence_chars",
                "longest_match_chars",
                "has_ellipsis",
                "diverges",
                "evidence_char_class",
                "artefact_char_class",
            }
            if code == "evidence_not_found"
            else set()
        )


def test_answer_from_row_reads_the_stored_payload() -> None:
    payload = {
        "credit_autopilot": {
            "item_id": "answers-first",
            "target_id": "alpha-rule.unit-check.terse",
        },
        "result": {"content": "text", "steps": [{"model": "step-model"}]},
    }
    got = jm.answer_from_row("answers-first", "row-1", json.dumps(payload), None)
    assert got == StoredAnswer(
        "row-1", "answers-first", "step-model", payload["credit_autopilot"]["target_id"], "text"
    )
    assert jm.answer_from_row("i", "r", payload, "parent-model").model == "parent-model"


def test_planned_case_type_is_exported() -> None:
    assert PlannedCase.__dataclass_fields__["seat_order"]


def test_a_store_error_waits_for_started_cases_and_still_marks_needs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = Harness(monkeypatch)
    real_save = h.store.save_judgement
    seen: list[str] = []

    async def flaky_save(case_id: str, judgement: dict[str, Any]) -> None:
        seen.append(case_id)
        if len(seen) == 3:  # the second case's first judgement
            raise RuntimeError("database went away")
        await real_save(case_id, judgement)

    monkeypatch.setattr(h.store, "save_judgement", flaky_save)
    with pytest.raises(RuntimeError, match="database went away"):
        h.go()
    judged = [c for c in h.store.cases.values() if c["state"] == "judged"]
    # Controls ran in the first phase; the cases phase never started.
    assert judged and all(c["planned"].is_control for c in judged)
    assert not any(not c["planned"].is_control for c in judged)
    # Judges agree on does_not for the judged controls, so no person is needed.
    assert all(c["needs_person"] is None for c in h.store.cases.values())


# -- corrective retry and attempt diagnostics -------------------------------------------

LIMIT_ARTEFACT = "def check_limit():\n    value = compute_limit()\n    assert value == 42\n"
MARK_REPLY = "OKAPI_REPLY_MARKER"
MARK_ARTEFACT = "ZEBRAFINCH_ARTEFACT_MARKER"
MARKED_ARTEFACT = (
    f"def check_marker():\n    value = compute_{MARK_ARTEFACT}()\n    assert value == 42\n"
)


def _judge_once(
    monkeypatch: pytest.MonkeyPatch, replies: list[str], artefact: str = LIMIT_ARTEFACT
) -> tuple[dict[str, Any], str, list[str], list[int], Harness]:
    """One judgement on the grant's provider; reply n answers attempt n."""
    h = Harness(monkeypatch, lambda _m, _p, attempt, _c: replies[attempt - 1])
    judge = JudgeSpec("j1", "anthropic", "judge-model-one")
    prompt = jm.judge_prompt("A stated property.", "A unit test file.", artefact)
    result = asyncio.run(jm.judge_with_retry(h.run, judge, prompt, artefact, 500))
    prompts = [r.messages[0]["content"] for r in h.router.requests]
    caps = [r.policy.max_tokens for r in h.router.requests]
    return result, prompt, prompts, caps, h


def _with_note(code: str, prompt: str) -> str:
    return f"{CORRECTIVE_NOTES[code]}\n\n{prompt}"


def test_rejected_evidence_is_retried_with_a_corrective_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = [
        verdict_reply("tests", "assert value == 41"),
        verdict_reply("tests", "assert value == 42"),
    ]
    result, prompt, prompts, caps, h = _judge_once(monkeypatch, replies)
    assert result["status"] == "ok" and result["verdict"] == "tests"
    assert [a["outcome"] for a in result["usage"]["attempts"]] == ["invalid", "ok"]
    note = CORRECTIVE_NOTES["evidence_not_found"]
    assert prompts == [prompt, _with_note("evidence_not_found", prompt)]
    assert note not in prompts[0]
    for words in (
        "one contiguous span",
        "character for character",
        "no ellipsis",
        "no paraphrase",
        "line numbers or quotation marks",
        "one line or one sentence",
    ):
        assert words in note
    assert caps == [500, 500]
    # Both calls are billed and metered, as before.
    assert h.run.tally.calls == 2 and len(h.metered) == 2


@pytest.mark.parametrize(
    ("bad_reply", "code"),
    [
        (f"{MARK_REPLY} is not json", "not_json"),
        (json.dumps([MARK_REPLY]), "not_object"),
        (verdict_reply(MARK_REPLY, "assert value == 42"), "unknown_verdict"),
        (
            json.dumps({"verdict": "tests", "evidence": " ", "missing": MARK_REPLY}),
            "evidence_missing",
        ),
        (verdict_reply("tests", f"{MARK_REPLY} value = compute"), "evidence_not_found"),
    ],
    ids=lambda v: v if v in CORRECTIVE_NOTES else "",
)
def test_the_corrective_note_never_repeats_the_reply_or_the_artefact(
    monkeypatch: pytest.MonkeyPatch, bad_reply: str, code: str
) -> None:
    replies = [bad_reply, verdict_reply("tests", "assert value == 42")]
    result, prompt, prompts, _caps, _h = _judge_once(monkeypatch, replies, MARKED_ARTEFACT)
    assert result["status"] == "ok"
    assert prompts[1] == _with_note(code, prompt)
    note = prompts[1][: -len(prompt)]
    assert MARK_REPLY not in prompts[1]
    assert MARK_ARTEFACT not in note
    assert prompts[1].count(MARK_ARTEFACT) == prompt.count(MARK_ARTEFACT)
    first = result["usage"]["attempts"][0]
    assert first["outcome"] == "invalid" and first["reason"] == code
    stored = json.dumps(result["usage"])
    assert MARK_REPLY not in stored and MARK_ARTEFACT not in stored


def test_three_rejected_replies_fail_with_a_reason_code_per_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = [
        # Collapsed: "assert value == 41" (18 chars); "assert value == 4" (17) occurs.
        verdict_reply("tests", "assert   value == 41"),
        verdict_reply("perhaps", "assert value == 42"),
        # 32 chars; "value = compute_limit() " (24) occurs; has an ellipsis.
        verdict_reply("partly", "value = compute_limit() … assert"),
    ]
    result, prompt, prompts, caps, h = _judge_once(monkeypatch, replies)
    assert result["status"] == "failed" and result["verdict"] is None
    assert result["failure_reason"] == "evidence not found in the artefact"
    assert result["usage"]["attempts"] == [
        {
            "max_tokens": 500,
            "outcome": "invalid",
            "reason": "evidence_not_found",
            "evidence_chars": 18,
            "longest_match_chars": 17,
            # The run "assert value == 4" is followed by "1" in the evidence
            # and by "2" in the artefact.
            "diverges": "after",
            "evidence_char_class": "digit",
            "artefact_char_class": "digit",
            "has_ellipsis": False,
        },
        {"max_tokens": 500, "outcome": "invalid", "reason": "unknown_verdict"},
        {
            "max_tokens": 500,
            "outcome": "invalid",
            "reason": "evidence_not_found",
            "evidence_chars": 32,
            "longest_match_chars": 24,
            # "value = compute_limit() " is followed by the ellipsis in the
            # evidence and by "assert" in the artefact.
            "diverges": "after",
            "evidence_char_class": "other",
            "artefact_char_class": "letter",
            "has_ellipsis": True,
        },
    ]
    # Each retry carries the note for the rejection just before it.
    assert prompts == [
        prompt,
        _with_note("evidence_not_found", prompt),
        _with_note("unknown_verdict", prompt),
    ]
    assert caps == [500, 500, 500]
    assert h.run.tally.calls == 3 and len(h.metered) == 3


def test_an_empty_reply_still_doubles_the_cap_and_adds_no_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = [
        "",
        verdict_reply("tests", "not in it"),
        verdict_reply("tests", "assert value == 42"),
    ]
    result, prompt, prompts, caps, _h = _judge_once(monkeypatch, replies)
    assert result["status"] == "ok"
    assert [a["outcome"] for a in result["usage"]["attempts"]] == ["empty", "invalid", "ok"]
    assert caps == [500, 1000, 1000]
    assert prompts == [prompt, prompt, _with_note("evidence_not_found", prompt)]


def test_the_latest_note_stays_after_an_empty_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    replies = ["nope", "", verdict_reply("tests", "assert value == 42")]
    result, prompt, prompts, caps, _h = _judge_once(monkeypatch, replies)
    assert result["status"] == "ok"
    assert caps == [500, 500, 1000]
    assert prompts == [prompt, _with_note("not_json", prompt), _with_note("not_json", prompt)]


def test_longest_match_chars_is_exact_and_bounded() -> None:
    assert longest_match_chars("assert value == 41", "x assert value == 42") == 17
    assert longest_match_chars("abc", "") == 0
    assert longest_match_chars("", "abc") == 0
    assert longest_match_chars("zzabczz", "--abc--") == 3
    long = "y" * (EVIDENCE_DIAGNOSTIC_CHARS * 3)
    assert longest_match_chars(long, long) == EVIDENCE_DIAGNOSTIC_CHARS


def test_longest_match_returns_the_earliest_longest_run() -> None:
    assert longest_match("xxabcxxabcd", "--abcd--") == (7, 4)
    assert longest_match("abq abz", "abz abq") == (0, 3)
    assert longest_match("", "abc") == (0, 0)
    assert longest_match("qq", "abc") == (0, 0)


# -- a long exact run of the evidence is accepted in its place ---------------------------

#: No spaces, so any prefix of it collapses to itself; "#" never occurs in it.
RUN_SOURCE = "the_quick_brown_fox_jumps_over_the_lazy_dog_while_seven_wizards_hex_jolly_quiz_boxes"
RUN_ARTEFACT = f"{RUN_SOURCE} end\n"
#: Exactly 60 characters.
LINE_60 = "assert client.redeem(code).status_code == 400 # second usage"
LINE_ARTEFACT = f"def test_redeem_twice():\n    {LINE_60}\n    assert audit_rows() == 1\n"


def test_the_threshold_constants() -> None:
    assert (EVIDENCE_MIN_RUN_CHARS, EVIDENCE_MIN_RUN_SHARE) == (40, 0.5)
    assert len(LINE_60) == 60 and "#" not in RUN_ARTEFACT


@pytest.mark.parametrize(
    ("run_chars", "tail_chars", "accepted"),
    [
        (39, 1, False),  # run one short of the minimum
        (40, 1, True),  # exactly the minimum length
        (40, 40, True),  # exactly the minimum length and exactly half
        (50, 50, True),  # exactly half
        (40, 41, False),  # long enough, but under half of the evidence
        (60, 100, False),  # long enough, but under half of the evidence
    ],
)
def test_the_run_rule_boundaries(run_chars: int, tail_chars: int, accepted: bool) -> None:
    run = RUN_SOURCE[:run_chars]
    reply = verdict_reply("tests", run + "#" * tail_chars)
    if accepted:
        parsed, trim = check_verdict(reply, RUN_ARTEFACT)
        assert parsed["evidence"] == run and run in RUN_ARTEFACT
        assert trim["evidence_trimmed"] is True
        assert (trim["evidence_chars"], trim["longest_match_chars"]) == (
            run_chars + tail_chars,
            run_chars,
        )
    else:
        with pytest.raises(JudgementError, match="evidence not found") as info:
            check_verdict(reply, RUN_ARTEFACT)
        assert info.value.code == "evidence_not_found"
        assert info.value.detail["longest_match_chars"] == run_chars
        assert info.value.detail["evidence_chars"] == run_chars + tail_chars


def test_a_long_exact_run_is_accepted_on_the_first_attempt_and_stored_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    altered = "; then retried twice"  # 20 characters not in the artefact
    assert len(altered) == 20
    reply = verdict_reply("partly", LINE_60 + altered, "the audit row")
    result, prompt, prompts, _caps, h = _judge_once(monkeypatch, [reply], LINE_ARTEFACT)
    assert result["status"] == "ok" and result["verdict"] == "partly"
    assert result["evidence"] == LINE_60 and result["evidence"] in LINE_ARTEFACT
    assert result["missing"] == "the audit row"
    assert prompts == [prompt] and h.run.tally.calls == 1
    assert result["usage"]["attempts"] == [
        {
            "max_tokens": 500,
            "outcome": "ok",
            "evidence_trimmed": True,
            "evidence_chars": 80,
            "longest_match_chars": 60,
            # The run is followed by ";" in the evidence and, in the collapsed
            # artefact, by the space the line break became.
            "diverges": "after",
            "evidence_char_class": "punct",
            "artefact_char_class": "space",
        }
    ]
    # The judgement keeps its usual fields; the trim is on the attempt only.
    assert set(result) == {
        "judge_id",
        "provider",
        "model",
        "verdict",
        "evidence",
        "missing",
        "status",
        "failure_reason",
        "usage",
        "cost_usd",
    }


def test_exact_evidence_is_kept_as_given_with_a_plain_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reply = verdict_reply("tests", "  assert   audit_rows() == 1 ")
    result, _prompt, _prompts, _caps, _h = _judge_once(monkeypatch, [reply], LINE_ARTEFACT)
    assert result["status"] == "ok"
    assert result["evidence"] == "assert   audit_rows() == 1"
    assert result["usage"]["attempts"] == [{"max_tokens": 500, "outcome": "ok"}]
    assert check_verdict(reply, LINE_ARTEFACT)[1] == {}


@pytest.mark.parametrize(
    ("artefact", "evidence", "accepted", "expected"),
    [
        # The run ends the evidence; the artefact starts with it.
        (
            f"{RUN_SOURCE[:45]} and more",
            "“" + RUN_SOURCE[:45],
            True,
            ("before", "quote", "end"),
        ),
        # The run starts the evidence; the artefact ends with it.
        (f"lead in {RUN_SOURCE[:45]}", RUN_SOURCE[:45] + "*", True, ("after", "emphasis", "end")),
        # Short runs are rejected but still described.
        ("abc def ghi", "`def ghi", False, ("before", "backtick", "space")),
        ("call(x)", "call9", False, ("after", "digit", "bracket")),
        ("path = 'a'", "path \\ 'a'", False, ("after", "backslash", "punct")),
    ],
)
def test_where_the_run_stops_is_described_by_class_only(
    artefact: str, evidence: str, accepted: bool, expected: tuple[str, str, str]
) -> None:
    reply = verdict_reply("tests", evidence)
    if accepted:
        _parsed, detail = check_verdict(reply, artefact)
        assert detail["evidence_trimmed"] is True
    else:
        with pytest.raises(JudgementError) as info:
            check_verdict(reply, artefact)
        detail = info.value.detail
    got = (detail["diverges"], detail["evidence_char_class"], detail["artefact_char_class"])
    assert got == expected


def test_char_classes() -> None:
    cases = {
        "a": "letter",
        "é": "letter",
        "7": "digit",
        " ": "space",
        "'": "quote",
        '"': "quote",
        "‘": "quote",
        "”": "quote",
        "`": "backtick",
        "\\": "backslash",
        "*": "emphasis",
        "_": "emphasis",
        "~": "emphasis",
        "(": "bracket",
        "}": "bracket",
        "<": "bracket",
        ";": "punct",
        "#": "punct",
        "…": "other",
        "": "end",
    }
    assert {ch: char_class(ch) for ch in cases} == cases


CLASS_NAMES = {
    "letter",
    "digit",
    "space",
    "quote",
    "backtick",
    "backslash",
    "emphasis",
    "bracket",
    "punct",
    "other",
    "end",
}


@pytest.mark.parametrize("trimmed", [True, False], ids=["trimmed", "rejected"])
def test_run_diagnostics_hold_no_reply_or_artefact_text(
    monkeypatch: pytest.MonkeyPatch, trimmed: bool
) -> None:
    artefact = f"def check():\n    value = compute_{MARK_ARTEFACT}_and_more(limit=3)\n"
    run = f"value = compute_{MARK_ARTEFACT}_and_more(limit=3)"
    evidence = (run if trimmed else run[:30]) + f" {MARK_REPLY}"
    replies = [verdict_reply("tests", evidence)] * 3
    result, *_ = _judge_once(monkeypatch, replies, artefact)
    attempts = result["usage"]["attempts"]
    assert result["status"] == ("ok" if trimmed else "failed")
    if trimmed:
        assert result["evidence"] == run
    for attempt in attempts:
        assert attempt["evidence_char_class"] in CLASS_NAMES
        assert attempt["artefact_char_class"] in CLASS_NAMES
        assert attempt["diverges"] in {"after", "before"}
    stored = json.dumps(result["usage"])
    assert MARK_REPLY not in stored and MARK_ARTEFACT not in stored
    assert "compute" not in stored and "limit" not in stored


def test_a_trimmed_control_reply_counts_as_its_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(model: str, prompt: str, attempt: int, cap: int) -> str:
        artefact = " ".join(prompt.split("Artefact:\n", 1)[1].split())
        if model == "judge-model-one":
            # The whole artefact, then words that are not in it.
            return verdict_reply("does_not", artefact + " and then some more")
        return verdict_reply("does_not", first_line_of_artefact(prompt))

    h = Harness(monkeypatch, reply)
    result = h.go()
    scores = {s["id"]: s for s in result["judges"]}
    assert scores["j1"]["controls_caught"] == 3 and scores["j1"]["counted"] is True
    assert result["summary"]["stopped_after_controls"] == []
    j1 = h.judgements_for("j1")
    assert j1 and all(j["status"] == "ok" and j["verdict"] == "does_not" for _, j in j1)
    assert all(j["usage"]["attempts"][0]["evidence_trimmed"] is True for _, j in j1)
    # Stored evidence is the artefact's own text, never the added words.
    assert all("some more" not in j["evidence"] for _, j in j1)
