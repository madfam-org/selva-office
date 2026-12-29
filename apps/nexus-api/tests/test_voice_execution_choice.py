"""Voice dispatch has no workflow field and a smaller supported set."""

import pytest
from pydantic import ValidationError

from nexus_api.routers.voice import VoiceDispatchRequest

SUPPORTED = ("coding", "research", "deployment", "puppeteer", "meeting")


def test_voice_schema_requires_explicit_executable_kind():
    schema = VoiceDispatchRequest.model_json_schema()
    assert "graph_type" in schema["required"]
    assert set(schema["properties"]["graph_type"]["enum"]) == set(SUPPORTED)
    with pytest.raises(ValidationError):
        VoiceDispatchRequest(text="Example")


@pytest.mark.parametrize(
    "kind",
    [None, "", " ", "crm", "sequential", "parallel", "project", "custom", "billing", "other"],
)
def test_voice_rejects_invalid_kind_before_dispatch(kind):
    with pytest.raises(ValidationError):
        VoiceDispatchRequest(text="Example", graph_type=kind)


@pytest.mark.parametrize("kind", SUPPORTED)
def test_supported_voice_kind_is_unchanged(kind):
    assert VoiceDispatchRequest(text="Example", graph_type=kind).graph_type == kind
