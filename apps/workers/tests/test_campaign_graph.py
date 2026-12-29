"""Campaign plans stop at grounded, unscheduled drafts for human review."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from selva_workers import inference
from selva_workers.graphs.campaign import (
    build_campaign_graph,
    guard_campaign_draft,
    load_tulana_pack,
    plan_lane,
)


def _pack() -> dict:
    return {
        "sku_key": "example",
        "audience": "reviewers",
        "ga_readiness": "ready",
        "last_verified_at": "2026-01-01T00:00:00Z",
        "proof_points": [{"label": "A", "source": "Fixture"}],
        "do_not_claim": ["external approval"],
        "claims": [
            {"feature_key": "public", "feature_label": "Example", "campaign_safe": True},
            {"feature_key": "excluded", "feature_label": "Hidden", "campaign_safe": False},
        ],
    }


def _variants() -> list[dict]:
    return [
        {"subject": "Uno", "body": "Primero", "cta": "Ver", "claim_keys_used": ["public"]},
        {"subject": "Dos", "body": "Segundo", "cta": "Ver", "claim_keys_used": ["public"]},
    ]


@pytest.fixture
def offline(monkeypatch):
    settings = SimpleNamespace(nexus_api_url="stub://local", event_emit_timeout_seconds=3)
    monkeypatch.setattr("selva_workers.config.get_settings", lambda: settings)
    monkeypatch.setattr("selva_workers.event_emitter.emit_event", AsyncMock())
    monkeypatch.setattr("selva_workers.auth.get_worker_auth_headers", lambda **kwargs: {})
    router = MagicMock()
    llm = AsyncMock(return_value=json.dumps({"variants": _variants()}))
    monkeypatch.setattr(inference, "get_model_router", router)
    monkeypatch.setattr(inference, "call_llm", llm)
    return router, llm


def _run(pack, *, variables=None, **flags):
    state = {
        "org_id": "fixture",
        "messages": [],
        "tulana_pack": pack,
        "workflow_variables": variables or {},
        "payload": flags,
        "draft_variants": ["stale"],
        "result": {"variants": ["stale"]},
    }
    with patch("httpx.AsyncClient", side_effect=AssertionError("unexpected handoff")) as client:
        output = build_campaign_graph().compile().invoke(state)
    client.assert_not_called()
    return output


class TestGuardCampaignDraft:
    def test_scrubs_do_not_claim_phrase(self) -> None:
        draft = "Great product. Do not claim external legal approval. Buy now."
        scrubbed, violations = guard_campaign_draft(
            draft,
            ["Do not claim external legal approval"],
        )
        assert "legal approval" not in scrubbed.lower() or scrubbed == "Great product. Buy now."
        assert "Do not claim external legal approval" in violations

    def test_clean_draft_has_no_violations(self) -> None:
        scrubbed, violations = guard_campaign_draft(
            "Evidence-backed positioning for credential issuers.",
            ["Do not claim external legal approval"],
        )
        assert violations == []
        assert "Evidence-backed" in scrubbed


class TestCampaignGraphStructure:
    def test_build_campaign_graph(self) -> None:
        graph = build_campaign_graph()
        assert graph is not None

    def test_campaign_in_graph_builders(self) -> None:
        from selva_workers.__main__ import GRAPH_BUILDERS

        assert "campaign" in GRAPH_BUILDERS


class TestCampaignNodes:
    def test_load_tulana_pack_missing_payload(self, offline) -> None:
        result = load_tulana_pack({"messages": [], "payload": {}})
        assert result["status"] == "error"

    def test_plan_lane_sets_lane_id(self, offline) -> None:
        state = {
            "messages": [],
            "tulana_pack": {
                "sku_key": "avala__issuer",
                "audience": "credential issuers",
                "ga_readiness": "near_ready",
            },
        }
        result = plan_lane(state)
        assert result["campaign_lane"] == "avala__issuer::credential issuers::near_ready"

    def test_campaign_timeout_configured(self) -> None:
        from selva_redis_pool.timeout import DEFAULT_TIMEOUTS

        assert DEFAULT_TIMEOUTS["campaign"] == 300


@pytest.mark.parametrize(
    "flags",
    [
        {},
        {"auto_schedule_social": False},
        {"auto_schedule_social": True},
        {"auto_schedule_platform": "email", "auto_schedule_social": True},
        {"auto_schedule_platform": "bluesky", "auto_schedule_social": True},
        {"auto_schedule_platform": "unknown"},
    ],
)
def test_verified_drafts_end_in_review(offline, flags) -> None:
    _, llm = offline
    state = _run(_pack(), **flags)
    llm.assert_awaited_once()
    request = llm.await_args.kwargs
    assert request["task_type"] == "research"
    assert "es-MX" in request["system_prompt"]
    assert "Hidden" not in str(request["messages"])
    assert "excluded" not in str(request["messages"])
    assert state["status"] == "completed"
    result = state["result"]
    assert result["review_required"] is True
    assert result["language"] == "es-MX"
    assert len(result["variants"]) == 2
    assert [v["body"] for v in result["variants"]] == ["Primero", "Segundo"]
    assert all(v["claim_keys_used"] == ["public"] for v in result["variants"])
    assert not {"published", "delivered", "approved", "scheduled"} & result.keys()


def test_draft_copy_scrubs_each_field_and_keeps_variants_distinct(offline) -> None:
    _, llm = offline
    variants = _variants()
    for key in ("subject", "preheader", "body", "cta"):
        variants[0][key] = "EXTERNAL approval " + variants[0].get(key, "Brief")
    llm.return_value = json.dumps({"variants": variants})
    state = _run(_pack(), variables={"language": "en"})
    assert state["status"] == "completed"
    assert state["result"]["language"] == "en"
    assert "English" in llm.await_args.kwargs["system_prompt"]
    assert "external approval" not in str(state["draft_variants"]).lower()
    assert "external approval" in state["guardrail_violations"]
    assert state["result"]["variants"][0]["body"] == "Primero"
    assert state["result"]["variants"][1]["body"] == "Segundo"


@pytest.mark.parametrize(
    "changes",
    [
        {"sku_key": " "},
        {"rank": 0},
        {"generated_at": "bad"},
        {"value_prop": 100},
        {"claims": [{"feature_key": "", "campaign_safe": True}]},
        {"audience": " "},
        {"ga_readiness": "blocked"},
        {"ga_readiness": "other"},
        {"policy_state": "blocked"},
        {"last_verified_at": "yesterday"},
        {"proof_points": []},
        {"proof_points": [{"source": "fixture", "label": ""}]},
        {"do_not_claim": [" "]},
        {"claims": []},
        {"claims": [{"feature_key": "x", "campaign_safe": "false"}]},
        {"claims": [{"feature_key": "x"}]},
        {"claims": [{"feature_key": "x", "campaign_safe": True, "blocking_reasons": ["hold"]}]},
        {"claims": [_pack()["claims"][0], {"feature_key": "public"}]},
    ],
)
def test_invalid_pack_stops_before_model(offline, changes) -> None:
    router, llm = offline
    state = _run(_pack() | changes)
    assert state["status"] == "error"
    assert state["result"]["error"] == "invalid_campaign_pack"
    assert "variants" not in state["result"]
    assert not state["draft_variants"]
    router.assert_not_called()
    llm.assert_not_awaited()


def test_explicit_waiver_still_requires_safe_claims(offline) -> None:
    _, llm = offline
    pack = _pack() | {"policy_state": "waived_by_operator", "proof_points": []}
    assert _run(pack)["status"] == "completed"
    assert _run(pack | {"claims": []})["status"] == "error"
    llm.assert_awaited_once()


def test_payload_cannot_restore_pack_over_missing_worker_field(offline) -> None:
    router, _ = offline
    assert _run(None, tulana_pack=_pack())["status"] == "error"
    assert _run(_pack(), variables={"language": "other"})["status"] == "error"
    router.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        {"claim_keys_used": []},
        {"claim_keys_used": ["public", "excluded"]},
        {"claim_keys_used": ["other"]},
        {"claim_keys_used": "public"},
        {"subject": " "},
        {"body": "external    approval"},
        {"claim_keys_used": ["public", "public"]},
        {"body": "external approval"},
        {"cta": None},
        {"body": {"unexpected": "field"}},
        {"approved": True},
    ],
)
def test_unverified_output_rejects_both_drafts(offline, change) -> None:
    _, llm = offline
    variants = _variants()
    variants[1].update(change)
    llm.return_value = json.dumps({"variants": variants})
    state = _run(_pack())
    assert state["status"] == "error"
    assert state["result"] == {"error": "invalid_campaign_draft"}
    assert not state["draft_variants"]


@pytest.mark.parametrize(
    "reply",
    [
        "unstructured",
        json.dumps({"variants": _variants()}).replace('"body":', '"body":"conflict", "body":'),
        json.dumps({"variants": ["A", "B"]}),
        json.dumps({"variants": [_variants()[0]]}),
        json.dumps({"variants": [_variants()[0]] * 2}),
    ],
)
def test_malformed_model_response_never_becomes_a_template(offline, reply) -> None:
    _, llm = offline
    llm.return_value = reply
    state = _run(_pack(), auto_schedule_social=True)
    assert state["status"] == "error"
    assert state["result"] == {"error": "invalid_campaign_draft"}
    assert not state["draft_variants"]


def test_model_error_has_no_template_or_error_text(offline) -> None:
    _, llm = offline
    llm.side_effect = RuntimeError("fixture provider text")
    state = _run(_pack(), auto_schedule_social=True)
    llm.assert_awaited_once()
    assert state["status"] == "error"
    assert state["result"] == {"error": "campaign_inference_failed"}
    assert not state["draft_variants"]
    assert "fixture provider text" not in str(state)


@pytest.mark.parametrize("valid", [True, False])
def test_process_campaign_task_projects_the_review_outcome(monkeypatch, valid) -> None:
    """Use the real task projection, graph, and worker status mapping."""
    import asyncio

    from langgraph.checkpoint.memory import InMemorySaver

    from selva_workers import __main__ as worker

    settings = SimpleNamespace(
        nexus_api_url="stub://local",
        redis_url="stub://unused",
        approval_timeout=1,
        event_emit_timeout_seconds=3,
    )
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    monkeypatch.setattr("selva_workers.config.get_settings", lambda: settings)
    monkeypatch.setattr(worker, "checkpointer", InMemorySaver())
    monkeypatch.setattr(worker, "InterruptHandler", lambda **kw: SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(worker, "_fetch_agent_skills", AsyncMock(return_value=[]))
    monkeypatch.setattr(worker, "_emit_event", AsyncMock())
    monkeypatch.setattr(worker, "_publish_agent_status", AsyncMock())
    monkeypatch.setattr("selva_workers.event_emitter.emit_event", AsyncMock())
    monkeypatch.setattr("selva_workers.auth.get_worker_auth_headers", lambda **kwargs: {})
    for hook in (
        "record_experience",
        "update_bandit_reward",
        "update_agent_performance",
        "generate_reflexion",
    ):
        monkeypatch.setattr(f"selva_workers.learning.{hook}", AsyncMock())
    write = AsyncMock(return_value=True)
    monkeypatch.setattr(worker, "_update_task_status", write)
    llm = AsyncMock(return_value=json.dumps({"variants": _variants()}))
    monkeypatch.setattr(inference, "get_model_router", MagicMock())
    monkeypatch.setattr(inference, "call_llm", llm)
    task = {
        "task_id": "fixture",
        "org_id": "fixture",
        "source": "tulana-campaign-import",
        "description": "Plan a campaign",
        "graph_type": "campaign",
        "assigned_agent_ids": [],
        "payload": {"auto_schedule_social": False, "tulana_pack": _pack() if valid else None},
    }
    with patch("httpx.AsyncClient", side_effect=AssertionError("unexpected handoff")) as client:
        asyncio.run(worker.process_task(task))
    client.assert_not_called()
    assert [call.args[2] for call in write.await_args_list] == [
        "running",
        "completed" if valid else "failed",
    ]
    result = write.await_args.args[3]
    if valid:
        llm.assert_awaited_once()
        assert result["review_required"] is True
        assert result["language"] == "es-MX"
        assert len(result["variants"]) == 2
    else:
        llm.assert_not_awaited()
        assert result == {"error": "invalid_campaign_pack"}
