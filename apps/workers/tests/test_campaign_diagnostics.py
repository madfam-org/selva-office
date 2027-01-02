"""Draft text belongs in the task review, outside diagnostic previews and learning."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from madfam_inference.types import Sensitivity
from selva_workers import inference, learning
from selva_workers.graphs.campaign import build_campaign_graph


@pytest.fixture
def effects(monkeypatch):
    settings = SimpleNamespace(
        nexus_api_url="stub://local", memory_persist_dir="unused", event_emit_timeout_seconds=3
    )
    monkeypatch.setattr("selva_workers.config.get_settings", lambda: settings)
    event = AsyncMock()
    meter = AsyncMock()
    monkeypatch.setattr("selva_workers.event_emitter.emit_event", event)
    monkeypatch.setattr("selva_workers.metering.meter_inference_call", meter)
    router = SimpleNamespace(
        complete=AsyncMock(
            return_value=SimpleNamespace(
                content="private reply",
                provider="fixture",
                model="synthetic",
                usage={"total_tokens": 5},
            )
        )
    )
    monkeypatch.setattr(inference, "get_model_router", lambda: router)
    return router, event, meter


@pytest.mark.parametrize("fails", [True, False])
def test_campaign_suppresses_text_without_changing_inference(effects, fails):
    router, event, meter = effects
    if fails:
        router.complete.side_effect = RuntimeError("private failure")
    else:
        router.complete.return_value.content = json.dumps(
            {
                "variants": [
                    {"subject": "A", "body": "private a", "cta": "Ver", "claim_keys_used": ["a"]},
                    {"subject": "B", "body": "private b", "cta": "Ver", "claim_keys_used": ["a"]},
                ]
            }
        )
    state = {
        "org_id": "fixture",
        "tulana_pack": {
            "sku_key": "private sku",
            "audience": "private group",
            "ga_readiness": "ready",
            "last_verified_at": "2026-01-01T00:00:00Z",
            "proof_points": [{"label": "A", "source": "Fixture"}],
            "do_not_claim": ["unavailable"],
            "claims": [{"feature_key": "a", "campaign_safe": True}],
        },
    }
    with (
        inference.with_task_org("fixture") as failures,
        patch.object(inference, "logger") as logger,
        patch("httpx.AsyncClient", side_effect=AssertionError("unexpected handoff")) as http,
    ):
        result = build_campaign_graph().compile().invoke(state)
    http.assert_not_called()
    router.complete.assert_awaited_once()
    req = router.complete.await_args.args[0]
    assert req.policy.org_id == "fixture"
    assert req.policy.sensitivity == Sensitivity.INTERNAL
    assert req.policy.task_type == "research"
    assert "private sku" in str(req.messages)
    assert "private" not in str((logger.mock_calls, event.mock_calls, failures))
    replies = [c.kwargs for c in event.await_args_list if c.kwargs["event_type"] == "llm.response"]
    if fails:
        assert result["status"] == "error"
        assert result["result"] == {"error": "campaign_inference_failed"}
        assert len(failures) == 1
        assert failures[0]["task_type"] == "research"
        assert replies == []
        meter.assert_not_awaited()
    else:
        assert result["status"] == "completed"
        assert result["result"]["variants"][0]["body"] == "private a"
        assert len(replies) == 1
        assert replies[0]["payload"] is None
        assert replies[0]["token_count"] == 5
        meter.assert_awaited_once()
        assert meter.await_args.kwargs["org_id"] == "fixture"
        assert meter.await_args.kwargs["usage"] == {"total_tokens": 5}
        assert failures == []


def test_other_graphs_keep_existing_previews_and_failure_details(effects):
    router, event, meter = effects
    request = [{"role": "user", "content": "sample request"}]
    with inference.with_task_org("fixture") as failures, patch.object(inference, "logger"):
        answer = asyncio.run(inference.call_llm(router, request, task_type="research"))
        assert answer == "private reply"
        assert event.await_args.kwargs["payload"] == {
            "prompt_snippet": "sample request",
            "response_text": "private reply",
        }
        meter.assert_awaited_once()
        router.complete.side_effect = RuntimeError("sample failure")
        with pytest.raises(inference.LLMCallError, match="sample failure"):
            asyncio.run(inference.call_llm(router, request, task_type="research"))
        assert failures[0]["error"] == "RuntimeError: sample failure"


@pytest.fixture
def stores(monkeypatch, effects):
    experience, memory = AsyncMock(), AsyncMock()
    module = SimpleNamespace(
        ExperienceRecord=SimpleNamespace,
        ExperienceStore=MagicMock(return_value=SimpleNamespace(record=experience)),
        get_embedding_provider=MagicMock(),
        get_memory_manager=MagicMock(return_value=SimpleNamespace(store_memory=memory)),
    )
    monkeypatch.setitem(sys.modules, "selva_memory", module)
    return experience, memory


@pytest.mark.parametrize("kind", ["campaign", "research"])
@pytest.mark.parametrize("status", ["completed", "failed"])
def test_campaign_learning_records_outcome_without_copy(stores, kind, status):
    experience, memory = stores
    result = (
        {"review_required": True, "variants": [{"body": "private body"}]}
        if status == "completed"
        else {"error": "campaign_inference_failed", "llm_errors": ["private failure"]}
    )
    asyncio.run(
        learning.record_experience(
            "agent",
            "role",
            "private task",
            kind,
            result,
            status,
            feedback="private feedback",
            error_message="private details",
        )
    )
    experience.assert_awaited_once()
    memory.assert_awaited_once()
    record = experience.await_args.args[0]
    assert record.score == (1.0 if status == "completed" else 0.0)
    assert f"status={status}" in record.outcome
    if kind == "campaign":
        assert "private" not in str((vars(record), memory.await_args))
        expected = "review" if status == "completed" else "campaign_inference_failed"
        assert expected in record.approach
    else:
        assert "private task" in record.task_pattern
        assert "private" in record.approach
        assert "private feedback" in record.outcome
        assert "private task" in memory.await_args.kwargs["text"]


@pytest.mark.parametrize("kind", ["campaign", "research"])
def test_only_campaign_skips_failure_reflexion(stores, kind):
    experience, _ = stores
    with (
        patch.object(inference, "get_model_router") as factory,
        patch.object(inference, "call_llm", AsyncMock(return_value="fixture")) as llm,
    ):
        asyncio.run(
            learning.generate_reflexion("agent", "role", "private task", kind, "private details")
        )
    if kind == "campaign":
        factory.assert_not_called()
        llm.assert_not_awaited()
        experience.assert_not_awaited()
    else:
        factory.assert_called_once()
        llm.assert_awaited_once()
        experience.assert_awaited_once()
