"""New executions require a choice. Old cards remain readable and importable."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from selva_sdk import Selva, SelvaSync
from selva_sdk.cli import cli
from selva_sdk.models import DispatchRequest, KanbanTaskImportResponse, TaskResponse

FIXED = (
    "coding",
    "research",
    "crm",
    "deployment",
    "puppeteer",
    "meeting",
    "billing",
    "accounting",
    "sales",
    "intelligence",
    "operations",
    "campaign",
    "calibration",
)
WORKFLOW = "93a8e7e8-7feb-4c0d-9521-7bc35fdfb12f"


def test_model_requires_a_kind_and_keeps_fixed_graphs():
    with pytest.raises(ValidationError):
        DispatchRequest(description="Example")
    for kind in FIXED:
        assert DispatchRequest(description="Example", graph_type=kind).graph_type == kind
    request = DispatchRequest(description="Example", graph_type="custom", workflow_id=WORKFLOW)
    assert request.workflow_id == WORKFLOW


@pytest.mark.asyncio
async def test_missing_kind_never_starts_async_request():
    async with Selva(base_url="http://test", token="fixture") as client:
        with patch.object(client._client, "post", new_callable=AsyncMock) as post:
            with pytest.raises(TypeError):
                await client.dispatch("Example")
            post.assert_not_called()


def test_missing_kind_never_starts_sync_request():
    with patch("selva_sdk.client.Selva") as client:
        sync = SelvaSync(base_url="http://test", token="fixture")
        with pytest.raises(TypeError):
            sync.dispatch("Example")
        client.return_value.dispatch.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["", "  ", "sequential", "parallel", "project", "unknown"])
async def test_unknown_kind_never_starts_request(kind):
    async with Selva(base_url="http://test", token="fixture") as client:
        with patch.object(client._client, "post", new_callable=AsyncMock) as post:
            with pytest.raises(ValidationError):
                await client.dispatch("Example", graph_type=kind)
            post.assert_not_called()


@pytest.mark.parametrize("workflow_id", [None, "", "  ", "invalid"])
def test_custom_requires_a_saved_workflow_reference(workflow_id):
    with pytest.raises(ValidationError):
        DispatchRequest(description="Example", graph_type="custom", workflow_id=workflow_id)


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--graph-type", "sequential"],
        ["--graph-type", "parallel"],
        ["--graph-type", "project"],
        ["--graph-type", "crm"],
        ["--graph-type", "custom"],
        ["--graph-type", "custom", "--workflow-id", "invalid"],
    ],
)
def test_cli_refuses_bad_dispatch_before_client_creation(args):
    with patch("selva_sdk.cli._get_client") as client:
        result = CliRunner().invoke(cli, ["dispatch", "Example", *args])
        assert result.exit_code == 2
        assert "--graph-type" in result.output or "--workflow-id" in result.output
        client.assert_not_called()


def card(kind: str) -> TaskResponse:
    return TaskResponse(
        id="example",
        title="Plan",
        description="Example",
        status="backlog",
        graph_type=kind,
        created_at="2026-01-01T00:00:00",
    )


@pytest.mark.parametrize("kind", ["sequential", "parallel", "older-kind"])
def test_existing_cards_keep_their_type(kind):
    assert card(kind).graph_type == kind


def test_kanban_create_imports_one_manual_card_and_prints_it():
    with patch("selva_sdk.cli._get_client") as client:
        imported = card("sequential")
        api = client.return_value
        api.import_kanban_tasks.return_value = KanbanTaskImportResponse(created=1, tasks=[imported])
        result = CliRunner().invoke(
            cli,
            [
                "kanban",
                "create",
                "Example",
                "--title",
                "Plan",
                "--priority",
                "high",
                "--label",
                "one",
                "--label",
                "two",
                "--due-date",
                "2026-01-02",
            ],
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == imported.model_dump()
        api.import_kanban_tasks.assert_called_once_with(
            [
                {
                    "description": "Example",
                    "title": "Plan",
                    "priority": "high",
                    "labels": ["one", "two"],
                    "due_date": "2026-01-02",
                }
            ]
        )
        api.dispatch.assert_not_called()
        api.close.assert_called_once()


def test_kanban_create_never_resubmits_an_ambiguous_result():
    with patch("selva_sdk.cli._get_client") as client:
        api = client.return_value
        api.import_kanban_tasks.return_value = KanbanTaskImportResponse(created=0, tasks=[])
        result = CliRunner().invoke(cli, ["kanban", "create", "Example"])
        assert result.exit_code == 1
        assert "check the board" in result.output.lower()
        api.import_kanban_tasks.assert_called_once()
        api.dispatch.assert_not_called()
        api.close.assert_called_once()
