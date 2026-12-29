"""Only a JSON boolean can opt an import into campaign planning."""

import json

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


def test_ordinary_import_does_not_request_planning() -> None:
    request = TulanaImportRequest.model_validate_json(json.dumps({"packs": [PACK]}))
    assert request.dispatch_tasks is False


@pytest.mark.parametrize("value", [True, False])
def test_planning_choice_is_preserved(value: bool) -> None:
    body = json.dumps({"packs": [PACK], "dispatch_tasks": value})
    assert TulanaImportRequest.model_validate_json(body).dispatch_tasks is value


@pytest.mark.parametrize("value", [1, 0, 1.0, "1", "0", "true", "false", "on", "yes", None, []])
def test_planning_choice_rejects_non_booleans(value: object) -> None:
    body = json.dumps({"packs": [PACK], "dispatch_tasks": value})
    with pytest.raises(ValidationError) as err:
        TulanaImportRequest.model_validate_json(body)
    assert [item["loc"] for item in err.value.errors()] == [("dispatch_tasks",)]
