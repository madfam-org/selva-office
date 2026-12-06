"""Tests for the credit-investment autopilot: selection, pacing, guards."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from selva_workers.jobs import credit_autopilot as ap
from selva_workers.jobs.credit_autopilot_policy import (
    TIER_MODELS,
    AutopilotConfig,
    BacklogError,
    BacklogItem,
    GrantView,
    ItemState,
    choose_grant,
    choose_tier,
    parse_backlog,
    plan_dispatch,
    stop_reason,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKLOG = REPO_ROOT / "data" / "credit-investment" / "backlog.yaml"
#: First run's items: kept as a record, never loaded by the autopilot.
ARCHIVE = REPO_ROOT / "data" / "credit-investment" / "archive" / "backlog-2026-10.yaml"
#: The refusal-measurement items (finished) and the first run of their judge
#: item: kept as a record, never loaded. The live judge item reads the
#: generate items' stored answers by item id.
REFUSAL_ARCHIVE = REPO_ROOT / "data" / "credit-investment" / "archive" / "backlog-2026-12.yaml"
CFG = AutopilotConfig(floor_usd=2.0, max_concurrency=2, max_attempts=2)


def grant(**kw: Any) -> GrantView:
    base = GrantView(
        id="example-grant",
        provider="anthropic",
        ceiling_usd=100.0,
        remaining_usd=80.0,
        seconds_to_expiry=10 * 3600,
        pace_status="behind",
        burn_usd_per_hour_60m=5.0,
        required_usd_per_hour=8.0,
        autopilot=True,
    )
    return replace(base, **kw)


def item(item_id: str = "a", rank: int = 10, **kw: Any) -> BacklogItem:
    base = BacklogItem(
        id=item_id,
        rank=rank,
        line="faap",
        mode="generate",
        tiers=("opus", "sonnet"),
        budget_share=0.05,
    )
    return replace(base, **kw)


# -- backlog file -----------------------------------------------------------


def test_repo_backlog_is_valid_and_public_safe() -> None:
    items = parse_backlog(yaml.safe_load(BACKLOG.read_text(encoding="utf-8")))
    assert items
    assert sum(i.budget_share for i in items) <= 1.0
    text = BACKLOG.read_text(encoding="utf-8")
    assert "$" not in text and "amount_usd" not in text


REFUSAL_WORDINGS = ("plain", "security", "security-authorised")
REFUSAL_TIERS = ("haiku", "sonnet")
#: Artefacts whose answers need more than the source items' output cap.
TOPUP_ARTEFACTS = ("integration-test", "property-test", "code-review")


#: The judge item's earlier runs, archived in run order; the live item is the
#: same item under a new id.
ARCHIVED_JUDGE_IDS = ("refusal-measurement-judge", "refusal-measurement-judge-2")
LIVE_JUDGE_ID = "refusal-measurement-judge-3"


def _refusal_item_ids() -> list[str]:
    """First pass, then top-up, each in wording then tier order."""
    sources = [f"refusal-measurement-{w}-{t}" for w in REFUSAL_WORDINGS for t in REFUSAL_TIERS]
    return sources + [f"{s}-topup" for s in sources]


def _refusal_archive(mode: str) -> list[BacklogItem]:
    """The refusal archive's items of one mode, read by the real parser.

    The generate items were budgeted as one stage, so they are parsed
    together. Each archived judge item is one run budgeted on its own, so each
    is parsed alone: archiving a later rerun never trips the share check.
    """
    doc = yaml.safe_load(REFUSAL_ARCHIVE.read_text(encoding="utf-8"))
    raw = [i for i in doc["items"] if i.get("mode") == mode]
    assert raw, mode
    if mode == "judge":
        return [item for r in raw for item in parse_backlog({**doc, "items": [r]})]
    return parse_backlog({**doc, "items": raw})


def test_refusal_archive_holds_the_generate_items_and_the_judge_runs() -> None:
    doc = yaml.safe_load(REFUSAL_ARCHIVE.read_text(encoding="utf-8"))
    assert {i["mode"] for i in doc["items"]} == {"generate", "judge"}
    assert tuple(i.id for i in _refusal_archive("judge")) == ARCHIVED_JUDGE_IDS
    assert len(_refusal_archive("generate")) == 12


def test_archived_refusal_measurement_items() -> None:
    items = _refusal_archive("generate")
    by_id = {i.id: i for i in items}
    expected = _refusal_item_ids()
    assert len(expected) == 12
    assert sorted(by_id) == sorted(expected)
    assert [i.id for i in sorted(items, key=lambda i: i.rank)] == expected
    assert sum(len(i.targets()) for i in items) == 360 + 216
    assert sum(i.budget_share for i in items) == pytest.approx(0.96)

    shared = {(i.objective, i.deliverable, i.acceptance) for i in items}
    assert len(shared) == 1, "objective/deliverable/acceptance must not vary by wording"
    for it in items:
        topup = it.id.endswith("-topup")
        tier = it.id.removesuffix("-topup").rsplit("-", 1)[1]
        assert it.tiers == (tier,)
        shares = {"haiku": 0.02, "sonnet": 0.12} if topup else {"haiku": 0.03, "sonnet": 0.15}
        assert it.budget_share == shares[tier]
        assert it.mode == "generate" and it.line == "software" and it.output == "markdown"
        assert it.refine_rounds == 0 and it.parallel == 3
        assert it.max_output_tokens == (12000 if topup else 4000)
        assert it.allowed_tools == () and it.depends_on == () and it.context == ()
        assert len(it.targets()) == (36 if topup else 60)
        if topup:
            assert {t.id.split(".")[1] for t in it.targets()} == set(TOPUP_ARTEFACTS)
        for target in it.targets():
            assert target.brief
            # Only code-review targets carry source files, all from one repo.
            if ".code-review." in target.id:
                assert target.context and {r for r, _ in target.context} == {"janua"}
            else:
                assert target.context == ()

    id_sets: dict[str, set[str]] = {}
    for wording in REFUSAL_WORDINGS:
        haiku, sonnet = (by_id[f"refusal-measurement-{wording}-{t}"] for t in REFUSAL_TIERS)
        # Same requests on both tiers: the model is the only difference.
        assert haiku.fanout == sonnet.fanout
        ids = {t.id for t in haiku.targets()}
        assert all(i.endswith(f".{wording}") for i in ids)
        id_sets[wording] = ids
    for a, b in ((0, 1), (0, 2), (1, 2)):
        assert not id_sets[REFUSAL_WORDINGS[a]] & id_sets[REFUSAL_WORDINGS[b]]


def test_archived_topups_rerun_a_subset_of_their_source_with_a_higher_cap() -> None:
    items = _refusal_archive("generate")
    by_id = {i.id: i for i in items}
    topups = [i for i in items if i.id.endswith("-topup")]
    assert topups
    for t in topups:
        source = by_id[t.id.removesuffix("-topup")]
        source_targets = {c.id: c for c in source.targets()}
        # Only a subset of the source's requests, worded exactly as there.
        assert {c.id for c in t.targets()} <= set(source_targets), t.id
        for c in t.targets():
            assert c.brief == source_targets[c.id].brief, c.id
            assert c.context == source_targets[c.id].context, c.id
        assert t.max_output_tokens > source.max_output_tokens
        assert t.rank > source.rank
        # The cap and the target subset are the only differences.
        assert (t.mode, t.line, t.tiers, t.output, t.parallel, t.allowed_tools) == (
            source.mode,
            source.line,
            source.tiers,
            source.output,
            source.parallel,
            source.allowed_tools,
        )
        assert (t.objective, t.deliverable, t.acceptance) == (
            source.objective,
            source.deliverable,
            source.acceptance,
        )
        # No depends_on: a source that ends failed (or stale) would otherwise
        # block its top-up forever; the top-up does not read the source's output.
        assert t.depends_on == ()


def test_refusal_archive_is_public_safe_and_not_loaded() -> None:
    items = _refusal_archive("generate") + _refusal_archive("judge")
    text = REFUSAL_ARCHIVE.read_text(encoding="utf-8")
    assert "$" not in text and "amount_usd" not in text
    assert text.startswith("# ARCHIVE:")
    live = {i.id for i in ap.load_backlog(BACKLOG)}
    assert live.isdisjoint(i.id for i in items)


def test_live_backlog_holds_the_refusal_measurement_judge_item() -> None:
    # The real loader the autopilot uses, on the live file.
    items = ap.load_backlog(BACKLOG)
    assert [i.id for i in items] == [LIVE_JUDGE_ID]
    assert sum(i.budget_share for i in items) <= 1.0
    [it] = items
    assert it.mode == "judge" and it.line == "software" and it.tiers == ()
    assert (it.max_output_tokens, it.parallel, it.budget_share) == (2000, 2, 0.25)
    assert it.depends_on == ()  # its sources are archived, so no depends_on
    cfg = it.judge
    assert cfg is not None
    # First pass, then top-up: the top-up's answer wins where both exist.
    assert list(cfg.source_items) == _refusal_item_ids()
    assert len(cfg.properties) == 12 and len(cfg.kinds) == 5
    assert len(cfg.judges) == 2
    assert len({j.provider for j in cfg.judges}) == 2
    assert (cfg.controls_per_property_kind, cfg.controls_rotation) == (1, 5)
    assert cfg.controls_wording == "plain"
    assert (cfg.audit_size, cfg.audit_min_per_verdict) == (30, 5)
    assert cfg.control_pass_rate == pytest.approx(0.9)

    # Every id the judge names matches the archived source items' targets,
    # which have the form <property>.<kind>.<wording>.
    archived = {i.id: i for i in _refusal_archive("generate")}
    assert set(cfg.source_items) == set(archived)
    parts = [t.id.split(".") for i in archived.values() for t in i.targets()]
    assert all(len(p) == 3 for p in parts)
    assert {p for p, _ in cfg.properties} == {p[0] for p in parts}
    assert {k for k, _ in cfg.kinds} == {p[1] for p in parts}
    assert cfg.controls_wording in {p[2] for p in parts}


def test_live_judge_item_is_the_archived_ones_under_a_new_id() -> None:
    def raw_items(path: Path) -> dict[str, dict[str, Any]]:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        return {str(i["id"]): i for i in doc["items"]}

    # The id always differs; the budget share may, since a later run of the
    # stage is sized to what the earlier ones left.
    def without_id(raw: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in raw.items() if k not in ("id", "budget_share")}

    archive = raw_items(REFUSAL_ARCHIVE)
    live = without_id(raw_items(BACKLOG)[LIVE_JUDGE_ID])
    for judge_id in ARCHIVED_JUDGE_IDS:
        assert without_id(archive[judge_id]) == live, judge_id


def test_archived_first_run_backlog_still_parses_and_is_not_loaded() -> None:
    items = parse_backlog(yaml.safe_load(ARCHIVE.read_text(encoding="utf-8")))
    assert len(items) >= 10
    assert {i.line for i in items} >= {"software", "geometry", "physical", "faap"}
    assert sum(i.budget_share for i in items) <= 1.0
    # Highest value first: security + correctness review sweeps led that queue.
    assert sorted(items, key=lambda i: i.rank)[0].id.startswith("review-")
    text = ARCHIVE.read_text(encoding="utf-8")
    assert "$" not in text and "amount_usd" not in text
    # The autopilot reads only the live file; no archived id is live.
    assert ap._DEFAULT_BACKLOG == BACKLOG
    live = {i.id for i in ap.load_backlog(BACKLOG)}
    assert live.isdisjoint(i.id for i in items)


def test_backlog_rejects_forbidden_tool() -> None:
    doc = {
        "schema": "selva.credit-investment-backlog/v1",
        "forbidden_tools": ["send_email"],
        "items": [
            {
                "id": "x",
                "mode": "generate",
                "tiers": ["opus"],
                "budget_share": 0.1,
                "allowed_tools": ["send_email"],
            }
        ],
    }
    with pytest.raises(BacklogError, match="forbidden"):
        parse_backlog(doc)


def test_backlog_rejects_amount_keys_and_overcommitted_shares() -> None:
    base = {"schema": "selva.credit-investment-backlog/v1"}
    with pytest.raises(BacklogError, match="not allowed"):
        parse_backlog(
            {
                **base,
                "items": [
                    {
                        "id": "x",
                        "mode": "generate",
                        "tiers": ["opus"],
                        "budget_share": 0.1,
                        "amount_usd": 5,
                    }
                ],
            }
        )
    over = [
        {"id": f"i{n}", "mode": "generate", "tiers": ["opus"], "budget_share": 0.6}
        for n in range(2)
    ]
    with pytest.raises(BacklogError, match="add up"):
        parse_backlog({**base, "items": over})


# -- grant choice + stop rules ---------------------------------------------


def test_choose_grant_needs_autopilot_provider_and_life() -> None:
    assert choose_grant([grant(autopilot=False)]) is None
    assert choose_grant([grant(provider="openai")]) is None
    assert choose_grant([grant(pace_status="expired")]) is None
    soon = grant(id="soon", seconds_to_expiry=3600)
    later = grant(id="later")
    assert choose_grant([later, soon]) == soon
    # C2 statuses may arrive as mappings.
    as_dict = {**grant().__dict__}
    assert choose_grant([as_dict]) == grant()


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"pace_status": "exhausted"}, "grant exhausted"),
        ({"pace_status": "expired"}, "grant expired"),
        ({"pace_status": "ahead"}, "pace ahead: no new work"),
        ({"remaining_usd": 2.0}, "remaining at or below floor"),
        ({"seconds_to_expiry": 600}, "too close to expiry"),
    ],
)
def test_stop_reasons(kw: dict[str, Any], expected: str) -> None:
    assert stop_reason(grant(**kw), CFG) == expected
    decision = plan_dispatch(grant(**kw), [item()], {}, CFG)
    assert decision.run is False and decision.selections == []


def test_spends_while_behind_or_on_pace() -> None:
    assert stop_reason(grant(pace_status="behind"), CFG) is None
    assert stop_reason(grant(pace_status="on_pace"), CFG) is None


# -- tier selection ----------------------------------------------------------


def test_preferred_tier_by_default() -> None:
    tier, _ = choose_tier(item(tiers=("sonnet", "opus")), grant(pace_status="on_pace"), CFG) or (
        "",
        "",
    )
    assert tier == "sonnet"


def test_upgrade_only_within_allowed_tiers_when_far_behind() -> None:
    far = grant(pace_status="behind", required_usd_per_hour=30.0, burn_usd_per_hour_60m=1.0)
    choice = choose_tier(item(tiers=("sonnet", "opus", "haiku")), far, CFG)
    assert choice is not None and choice[0] == "opus"
    # No opus allowed -> stays within the item's tiers.
    choice = choose_tier(item(tiers=("haiku", "sonnet"), budget_share=0.001), far, CFG)
    assert choice is not None and choice[0] == "sonnet"
    # budget_share is sized for the preferred tier: an upgrade that the
    # remaining budget cannot cover is walked back down.
    choice = choose_tier(item(tiers=("haiku", "sonnet"), budget_share=0.05), far, CFG)
    assert choice is not None and choice[0] == "haiku"


def test_downgrade_when_time_is_short() -> None:
    short = grant(seconds_to_expiry=1800)
    choice = choose_tier(item(tiers=("opus", "sonnet")), short, CFG)
    assert choice is not None and choice[0] == "sonnet"


def test_downgrade_when_grant_nearly_used() -> None:
    low = grant(remaining_usd=10.0)  # 10% of ceiling < 15%
    choice = choose_tier(item(tiers=("opus", "sonnet", "haiku"), budget_share=0.01), low, CFG)
    assert choice is not None and choice[0] == "sonnet"


def test_downgrade_until_item_fits_remaining_or_skip() -> None:
    tight = grant(remaining_usd=5.0, ceiling_usd=100.0)  # spendable 3.0
    # opus est 10.0, sonnet 5.0, haiku 0.25 -> haiku
    choice = choose_tier(item(tiers=("opus", "sonnet", "haiku"), budget_share=0.10), tight, CFG)
    assert choice is not None and choice[0] == "haiku"
    assert choose_tier(item(tiers=("opus",), budget_share=0.10), tight, CFG) is None


# -- dispatch planning --------------------------------------------------------


def test_bounded_concurrency_and_rank_order() -> None:
    items = [item("c", 30), item("a", 10), item("b", 20)]
    decision = plan_dispatch(grant(), items, {}, CFG)
    assert [s.item.id for s in decision.selections] == ["a", "b"]
    assert all(s.model in TIER_MODELS.values() for s in decision.selections)

    busy = {"a": ItemState("a", "running"), "b": ItemState("b", "queued")}
    decision = plan_dispatch(grant(), items, busy, CFG)
    assert decision.selections == [] and "no free slot" in decision.reason


def test_done_items_skipped_failed_items_retried_until_max_attempts() -> None:
    items = [item("a", 10), item("b", 20), item("c", 30)]
    states = {
        "a": ItemState("a", "completed"),
        "b": ItemState("b", "failed", attempts=1),
        "c": ItemState("c", "failed", attempts=2),
    }
    decision = plan_dispatch(grant(), items, states, CFG)
    assert [s.item.id for s in decision.selections] == ["b"]
    assert decision.skipped["c"] == "max attempts reached"


def test_dispatch_mode_only_for_safe_graphs_and_not_when_time_short() -> None:
    unsafe = item("x", mode="dispatch", graph="coding")
    safe = item("y", 20, mode="dispatch", graph="research")
    decision = plan_dispatch(grant(), [unsafe, safe], {}, CFG)
    assert [s.item.id for s in decision.selections] == ["y"]
    assert "not allowed" in decision.skipped["x"]
    decision = plan_dispatch(grant(seconds_to_expiry=1800), [safe], {}, CFG)
    assert decision.selections == [] and decision.skipped["y"] == "time short for a graph run"


def test_summarise_states_counts_attempts_and_stale_rows() -> None:
    rows = [
        {"item_id": "a", "status": "failed"},
        {"item_id": "a", "status": "running", "stale": True},
        {"item_id": "b", "status": "running", "stale": False},
        {"item_id": None, "status": "completed"},
    ]
    states = ap.summarise_states(rows)
    assert states["a"].attempts == 2 and states["a"].status in {"failed", "stale"}
    assert states["b"].status == "running"


# -- loop guards ---------------------------------------------------------------


def test_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREDIT_AUTOPILOT_ENABLED", raising=False)
    assert ap.is_enabled() is False
    assert asyncio.run(ap.tick(set())) is None


def test_org_is_pinned_to_platform_org(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PLATFORM_ORG_ID", raising=False)
    monkeypatch.delenv("CREDIT_AUTOPILOT_ORG_ID", raising=False)
    assert ap.autopilot_org() == "madfam"
    monkeypatch.setenv("PLATFORM_ORG_ID", "org-platform")
    assert ap.autopilot_org() == "org-platform"
    monkeypatch.setenv("CREDIT_AUTOPILOT_ORG_ID", "some-tenant")
    assert ap.autopilot_org() is None


def test_noop_when_grants_module_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREDIT_AUTOPILOT_ENABLED", "true")

    def _missing(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(ap.importlib, "import_module", _missing)
    assert asyncio.run(ap.load_grant_statuses()) is None
    assert asyncio.run(ap.tick(set())) is None


def test_load_grant_statuses_accepts_sync_and_async(monkeypatch: pytest.MonkeyPatch) -> None:
    class SyncMod:
        @staticmethod
        def get_grant_statuses() -> list[dict[str, Any]]:
            return [{"id": "g"}]

    class AsyncMod:
        @staticmethod
        async def get_grant_statuses() -> list[dict[str, Any]]:
            return [{"id": "h"}]

    monkeypatch.setattr(ap.importlib, "import_module", lambda _n: SyncMod)
    assert asyncio.run(ap.load_grant_statuses()) == [{"id": "g"}]
    monkeypatch.setattr(ap.importlib, "import_module", lambda _n: AsyncMod)
    assert asyncio.run(ap.load_grant_statuses()) == [{"id": "h"}]


def test_idle_when_no_autopilot_grant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREDIT_AUTOPILOT_ENABLED", "true")

    async def _statuses() -> list[Any]:
        return [grant(autopilot=False)]

    monkeypatch.setattr(ap, "load_grant_statuses", _statuses)
    assert asyncio.run(ap.tick(set())) is None


def test_fetch_context_rejects_paths_outside_org() -> None:
    bad = item(context=(("other/repo", "README.md"), ("selva-office", "../etc/passwd")))
    files, missing = asyncio.run(ap.fetch_context(bad.context))
    assert files == [] and len(missing) == 2 and all("rejected" in m for m in missing)


def test_front_load_keeps_working_when_ahead_but_not_past_hard_stops() -> None:
    from dataclasses import replace

    front = replace(CFG, front_load=True)
    assert stop_reason(grant(pace_status="ahead"), front) is None
    assert plan_dispatch(grant(pace_status="ahead"), [item()], {}, front).run is True
    # Hard stops still win over front-loading.
    assert stop_reason(grant(pace_status="exhausted"), front) == "grant exhausted"
    assert stop_reason(grant(pace_status="expired"), front) == "grant expired"
    assert stop_reason(grant(pace_status="ahead", remaining_usd=2.0), front) == (
        "remaining at or below floor"
    )
    assert stop_reason(grant(pace_status="ahead", seconds_to_expiry=600), front) == (
        "too close to expiry"
    )
    assert stop_reason(grant(pace_status="unknown"), front) == "pace unknown: no new work"
