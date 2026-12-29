"""Review-only planning requires its own choice on a validated import."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from nexus_api.schemas.tulana_campaign import TulanaImportRequest

PACK = {
    "sku_key": "demo",
    "audience": "reviewers",
    "ga_readiness": "ready",
    "last_verified_at": "2026-01-01T00:00:00Z",
    "proof_points": [{"label": "Fixture", "source": "Example"}],
    "do_not_claim": ["unverified"],
}
ENDPOINT = "/api/v1/campaigns/import-tulana-pack"
REVIEW = {"planning_mode": "review_only"}


@pytest.mark.parametrize("flags", [{}, {"dispatch_tasks": False}, {"planning_mode": None}])
def test_ordinary_import_does_not_request_planning(flags) -> None:
    request = TulanaImportRequest.model_validate_json(json.dumps({"packs": [PACK], **flags}))
    assert request.planning_mode is None
    assert "dispatch_tasks" not in request.model_dump()


def test_contract_only_advertises_the_new_choice() -> None:
    properties = TulanaImportRequest.model_json_schema()["properties"]
    assert "dispatch_tasks" not in properties
    assert "review_only" in json.dumps(properties["planning_mode"])
    request = TulanaImportRequest.model_validate({"packs": [PACK], **REVIEW})
    assert request.planning_mode == "review_only"
    assert TulanaImportRequest.model_validate_json(request.model_dump_json()) == request


@pytest.mark.parametrize(
    "value", [True, 1, 0, 1.0, "1", "0", "true", "false", "on", "yes", None, []]
)
def test_legacy_field_accepts_only_literal_false(value: object) -> None:
    body = json.dumps({"packs": [PACK], "dispatch_tasks": value})
    with pytest.raises(ValidationError) as err:
        TulanaImportRequest.model_validate_json(body)
    assert [item["loc"] for item in err.value.errors()] == [("dispatch_tasks",)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "flags",
    [
        {"dispatch_tasks": True},
        {"dispatch_tasks": "true"},
        {"dispatch_tasks": True, **REVIEW},
        {"dispatch_tasks": False, **REVIEW},
        {"planning_mode": True},
        {"planning_mode": 1},
        {"planning_mode": "schedule"},
        {"planning_mode": "REVIEW_ONLY"},
        {"planning_mode": ["review_only"]},
    ],
)
async def test_rejects_ambiguous_planning_before_import_or_dispatch(
    client, auth_headers, flags
) -> None:
    with (
        patch("nexus_api.routers.campaigns.import_tulana_packs") as rank,
        patch("nexus_api.routers.campaigns._dispatch_planning_tasks") as dispatch,
    ):
        response = await client.post(
            ENDPOINT, json={"packs": [PACK], **flags}, headers=auth_headers
        )
    rank.assert_not_called()
    dispatch.assert_not_called()
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("flags", [{}, {"dispatch_tasks": False}, REVIEW])
async def test_only_explicit_review_dispatches_accepted_packs(client, auth_headers, flags) -> None:
    rejected = {**PACK, "sku_key": "excluded", "do_not_claim": []}
    with patch("nexus_api.routers.campaigns._dispatch_planning_tasks") as dispatch:
        dispatch.return_value = ["review-id"]
        response = await client.post(
            ENDPOINT, json={"packs": [PACK, rejected], **flags}, headers=auth_headers
        )
    assert response.status_code == 200
    result = response.json()
    assert result["ranked_sku_keys"] == ["demo"]
    assert [r["sku_key"] for r in result["rejected"]] == ["excluded"]
    if flags == REVIEW:
        dispatch.assert_awaited_once()
        accepted = dispatch.await_args.kwargs["import_result"].accepted
        assert [pack.sku_key for pack in accepted] == ["demo"]
        assert result["dispatched_task_ids"] == ["review-id"]
    else:
        dispatch.assert_not_called()
        assert result["dispatched_task_ids"] == []


@pytest.mark.asyncio
async def test_no_review_task_for_an_empty_selection(client, auth_headers) -> None:
    with patch("nexus_api.routers.campaigns._dispatch_planning_tasks") as dispatch:
        response = await client.post(
            ENDPOINT, json={"packs": [{**PACK, "do_not_claim": []}], **REVIEW}, headers=auth_headers
        )
    assert response.status_code == 200
    assert response.json()["dispatched_task_ids"] == []
    dispatch.assert_not_called()


@pytest.mark.asyncio
async def test_review_choice_reaches_the_task_and_outbox(client, auth_headers) -> None:
    from nexus_api.routers import campaigns

    with (
        patch.object(campaigns, "SwarmTask", wraps=campaigns.SwarmTask) as task,
        patch.object(campaigns, "SwarmTaskOutbox", wraps=campaigns.SwarmTaskOutbox) as outbox,
        patch.object(campaigns, "get_redis_pool") as queue,
    ):
        publish = AsyncMock(return_value="fixture-event")
        queue.return_value.execute_with_retry = publish
        response = await client.post(
            ENDPOINT, json={"packs": [PACK], **REVIEW}, headers=auth_headers
        )
    assert response.status_code == 200
    task.assert_called_once()
    outbox.assert_called_once()
    publish.assert_awaited_once()
    envelope = outbox.call_args.kwargs["payload"]
    assert json.loads(publish.await_args.args[2]["data"]) == envelope
    assert envelope["payload"] == task.call_args.kwargs["payload"]
    assert envelope["payload"]["planning_mode"] == "review_only"
    assert envelope["payload"]["campaign_category"] == "sku_campaign_planning"
    assert response.json()["dispatched_task_ids"] == [envelope["task_id"]]
