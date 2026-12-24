"""The MCP tool ``fleet_census``: counts of the platform operator's own agents and skills.

What must hold: no name can leave (the output schema has no free text), the tool
does not exist until it is switched on, its scope opens it and nothing else
does, another organization is never counted, and a failed read is an error and
never a zero. Synthetic organizations, clients and agents only.

Organization isolation under row-level security is proven on PostgreSQL in
``test_rls_strict_mode.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_mcp_endpoint import (
    _CLIENT,
    _ORG,
    _OTHER_ORG,
    _call,
    _mcp_env,  # noqa: F401 - autouse: switch on, reader bound, JWKS patched
    _post,
    _rpc,
    _token,
)

import nexus_api.services.fleet_census as census_mod
from nexus_api.config import Settings, get_settings
from nexus_api.mcp.tools import TOOLS
from nexus_api.models import Agent
from nexus_api.routers.agents import AgentUpdate
from nexus_api.schemas.fleet_census import (
    AgentsByState,
    FleetCensus,
    SkillsByAudience,
    SkillsByTier,
)
from selva_orchestrator.types import AgentStatus
from selva_skills import SkillAudience, SkillRegistry, SkillTier

_PLATFORM_ORG = "synthetic-operator"
_SCOPE = "selva:fleet-read"
_COGS = "selva-cogs:read"
_NAMES = ("Synthetic Alpha", "Synthetic Beta", "Synthetic Gamma", "Synthetic Tenant Agent")
_CENSUS = _rpc("tools/call", {"name": "fleet_census", "arguments": {}})


@pytest.fixture(autouse=True)
def _fleet_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """The tool on, the operator's identifiers set, and a skill registry of our own."""
    monkeypatch.setattr(get_settings(), "selva_mcp_fleet_census_org", _ORG, raising=False)
    monkeypatch.setenv("PLATFORM_ORG_ID", _PLATFORM_ORG)
    core, community = tmp_path / "core", tmp_path / "community"
    for folder, name, audience in (
        (core, "synthetic-one", "platform"),
        (core, "synthetic-two", "tenant"),
        (community, "synthetic-three", "tenant"),
    ):
        (folder / name).mkdir(parents=True)
        (folder / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Synthetic.\naudience: {audience}\n---\nBody.\n"
        )
    registry = SkillRegistry(core, community, community_enabled=True)
    monkeypatch.setattr(census_mod, "get_skill_registry", lambda: registry)
    yield


async def _seed(db: AsyncSession) -> None:
    rows = [
        (_NAMES[0], _PLATFORM_ORG, "idle", datetime(2026, 9, 1, 18, tzinfo=UTC)),
        (_NAMES[1], _PLATFORM_ORG, "legacy-state", datetime(2026, 9, 2, 18, tzinfo=UTC)),
        # 03:00 UTC is still the day before in Mexico City.
        (_NAMES[2], _ORG, "paused", datetime(2026, 9, 11, 3, tzinfo=UTC)),
        (_NAMES[3], _OTHER_ORG, "working", datetime(2026, 9, 20, 18, tzinfo=UTC)),
        (_NAMES[3], "default", "error", datetime(2026, 9, 21, 18, tzinfo=UTC)),
    ]
    db.add_all(
        Agent(name=name, org_id=org, status=state, created_at=at, updated_at=at)
        for name, org, state, at in rows
    )
    await db.commit()


async def _census(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await _post(client, _CENSUS, _token(scope=_SCOPE))
    assert response.status_code == 200
    result: dict[str, Any] = response.json()["result"]
    return result


class TestCounts:
    async def test_counts_own_fleet_only(
        self, client: httpx.AsyncClient, db_session: AsyncSession
    ) -> None:
        """Both identifiers of the operator count; another organization and a stray id do not."""
        await _seed(db_session)
        result = await _census(client)
        assert result["isError"] is False
        data = result["structuredContent"]
        read_at = datetime.fromisoformat(data.pop("read_at"))
        assert abs((datetime.now(UTC) - read_at).total_seconds()) < 60
        assert data == {
            "agents_total": 3,
            "agents_by_state": {
                "idle": 1,
                "working": 0,
                "waiting_approval": 0,
                "paused": 1,
                "error": 0,
                "other": 1,
            },
            "agents_last_changed_on": "2026-09-10",
            "skills_total": 3,
            "skills_by_tier": {"core": 2, "community": 1},
            "skills_by_audience": {"platform": 1, "tenant": 2},
        }

    async def test_same_identifier_twice_is_counted_once(
        self,
        client: httpx.AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        await _seed(db_session)
        monkeypatch.setenv("PLATFORM_ORG_ID", _ORG)
        assert (await _census(client))["structuredContent"]["agents_total"] == 1

    async def test_no_agents_is_a_zero_and_no_date(self, client: httpx.AsyncClient) -> None:
        result = await _census(client)
        assert result["isError"] is False
        assert result["structuredContent"]["agents_total"] == 0
        assert result["structuredContent"]["agents_last_changed_on"] is None


class TestNothingNamedLeaves:
    def test_output_schema_is_closed_and_has_no_free_text(self) -> None:
        """Every object refuses extra keys; every string is a date. A name has no field."""
        schema = TOOLS["fleet_census"].output_schema
        strings: list[str] = []

        def walk(node: Any) -> None:
            if isinstance(node, list):
                for item in node:
                    walk(item)
            if not isinstance(node, dict):
                return
            if "properties" in node:
                assert node["type"] == "object" and node["additionalProperties"] is False
            if "type" in node:
                assert node["type"] in {"object", "integer", "string", "null"}
            if node.get("type") == "string":
                strings.append(node["format"])
            for value in node.values():
                walk(value)

        walk(schema)
        assert sorted(strings) == ["date", "date-time"]

    async def test_answer_holds_no_name_or_organization(
        self, client: httpx.AsyncClient, db_session: AsyncSession
    ) -> None:
        await _seed(db_session)
        response = await _post(client, _CENSUS, _token(scope=_SCOPE))
        jsonschema.validate(
            response.json()["result"]["structuredContent"], TOOLS["fleet_census"].output_schema
        )
        hidden = (*_NAMES, _ORG, _OTHER_ORG, _PLATFORM_ORG, "synthetic-one", "legacy-state")
        assert not [word for word in hidden if word in response.text]

    async def test_extra_field_is_refused(self) -> None:
        with pytest.raises(ValueError, match="extra_forbidden"):
            AgentsByState(**{"idle": 1, "synthetic name": 1})

    def test_vocabularies_match_the_registry(self) -> None:
        states = {state.value for state in AgentStatus}
        assert set(AgentsByState.model_fields) == states | {"other"}
        for state in states:  # what the HTTP API lets anyone store
            assert AgentUpdate(status=state).status == state
        assert set(SkillsByTier.model_fields) == {tier.value for tier in SkillTier}
        assert set(SkillsByAudience.model_fields) == {kind.value for kind in SkillAudience}
        assert TOOLS["fleet_census"].output_schema == FleetCensus.model_json_schema(
            mode="serialization"
        )


class TestSwitch:
    def test_off_by_default(self) -> None:
        assert Settings.model_fields["selva_mcp_fleet_census_org"].default == ""

    @pytest.mark.parametrize("switch", ["", _OTHER_ORG, "true"])
    async def test_off_means_the_tool_does_not_exist(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, switch: str
    ) -> None:
        """Empty, or naming an organization that is not the reader's: absent for every scope."""
        monkeypatch.setattr(get_settings(), "selva_mcp_fleet_census_org", switch)
        both = _token(scope=f"{_COGS} {_SCOPE}")
        listed = (await _post(client, _rpc("tools/list"), both)).json()["result"]["tools"]
        assert [tool["name"] for tool in listed] == ["inference_usage"]
        error = (await _post(client, _CENSUS, both)).json()["error"]
        assert error == {"code": -32602, "message": "Unknown tool: fleet_census"}
        # Its scope alone opens nothing.
        assert (await _post(client, _CENSUS, _token(scope=_SCOPE))).status_code == 403

    async def test_initialize_speaks_of_it_only_while_it_is_on(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def spoken() -> str:
            return str((await _post(client, _rpc("initialize", {}), _token())).json()["result"])

        assert "fleet_census" in await spoken()
        monkeypatch.setattr(get_settings(), "selva_mcp_fleet_census_org", "")
        assert "fleet" not in await spoken()

    async def test_switch_forgives_case_and_spaces(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        org = "abcdef11-1111-4111-8111-111111111111"
        monkeypatch.setattr(get_settings(), "selva_mcp_read_client", f"{_CLIENT}@{org}")
        monkeypatch.setattr(get_settings(), "selva_mcp_fleet_census_org", f" {org.upper()} ")
        token = _token(org_id=org, tenant_id=org, scope=_SCOPE)
        assert (await _post(client, _CENSUS, token)).json()["result"]["isError"] is False

    async def test_whole_mcp_off_is_404(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "selva_mcp_enabled", False)
        assert (await _post(client, _CENSUS, _token(scope=_SCOPE))).status_code == 404

    async def test_rebinding_the_reader_turns_it_off(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reader of another organization never sees the operator's fleet."""
        monkeypatch.setattr(get_settings(), "selva_mcp_read_client", f"{_CLIENT}@{_OTHER_ORG}")
        token = _token(org_id=_OTHER_ORG, tenant_id=_OTHER_ORG, scope=f"{_COGS} {_SCOPE}")
        assert (await _post(client, _CENSUS, token)).json()["error"]["code"] == -32602


class TestScope:
    async def test_cogs_scope_does_not_open_it(self, client: httpx.AsyncClient) -> None:
        listed = (await _post(client, _rpc("tools/list"), _token())).json()["result"]["tools"]
        assert [tool["name"] for tool in listed] == ["inference_usage"]
        result = (await _post(client, _CENSUS, _token())).json()["result"]
        assert result["isError"] is True and "structuredContent" not in result
        assert result["content"][0]["text"] == f"missing_scope: {_SCOPE}"

    async def test_its_scope_opens_nothing_else(self, client: httpx.AsyncClient) -> None:
        token = _token(scope=_SCOPE)
        listed = (await _post(client, _rpc("tools/list"), token)).json()["result"]["tools"]
        assert [tool["name"] for tool in listed] == ["fleet_census"]
        result = (await _post(client, _call(), token)).json()["result"]
        assert result["isError"] is True
        assert result["content"][0]["text"] == f"missing_scope: {_COGS}"

    @pytest.mark.parametrize("scope", ["selva:infer", "selva:fleet-read-all", "selva:fleet"])
    async def test_look_alike_scope_is_403(self, client: httpx.AsyncClient, scope: str) -> None:
        assert (await _post(client, _CENSUS, _token(scope=scope))).status_code == 403

    async def test_takes_no_arguments(self, client: httpx.AsyncClient) -> None:
        body = _rpc("tools/call", {"name": "fleet_census", "arguments": {"org": _OTHER_ORG}})
        result = (await _post(client, body, _token(scope=_SCOPE))).json()["result"]
        assert result["isError"] is True
        assert result["content"][0]["text"] == "invalid_arguments: org: unknown argument"


class TestUnreadableIsNotZero:
    async def _refused(self, client: httpx.AsyncClient, code: str) -> None:
        result = await _census(client)
        assert result["isError"] is True and "structuredContent" not in result
        assert result["content"][0]["text"].startswith(f"{code}: ")

    async def test_database_failure(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _down(**_kwargs: Any) -> None:
            raise OSError("synthetic secret detail")

        monkeypatch.setattr(census_mod, "tenant_session", _down)
        await self._refused(client, "internal_error")

    async def test_skill_folder_missing(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        empty = SkillRegistry(tmp_path / "absent", tmp_path / "absent-too")
        monkeypatch.setattr(census_mod, "get_skill_registry", lambda: empty)
        await self._refused(client, "skills_unreadable")

    async def test_platform_organization_unset(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("PLATFORM_ORG_ID")
        await self._refused(client, "platform_org_unset")


def test_the_shipped_registry_is_readable() -> None:
    """The real skill definitions load, so ``skills_unreadable`` means a broken deployment."""
    skills = SkillRegistry().list_skills()
    assert skills and {skill.tier for skill in skills} == {SkillTier.CORE}
