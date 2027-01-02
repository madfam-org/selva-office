"""Tests for the research graph web search integration."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Unpack
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from selva_workers.search.types import SearchResult

if TYPE_CHECKING:
    from selva_workers.graphs.research import ResearchState


class TestWebSearchProvider:
    """WebSearchProvider returns results from Tavily."""

    @pytest.mark.asyncio
    async def test_returns_results(self) -> None:
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.raise_for_status = MagicMock()
        mock_response.json.return_value = {
            "results": [
                {"title": "Result 1", "url": "https://example.com/1", "content": "Snippet 1"},
                {"title": "Result 2", "url": "https://example.com/2", "content": "Snippet 2"},
            ]
        }
        mock_client = AsyncMock()
        mock_client.post.return_value = mock_response
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("selva_workers.search.web.httpx.AsyncClient", return_value=mock_client):
            from selva_workers.search.web import WebSearchProvider

            provider = WebSearchProvider(api_key="test-key")
            results = await provider.search("test query")

        assert len(results) == 2
        assert all(isinstance(r, SearchResult) for r in results)
        assert results[0].title == "Result 1"

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_api_key(self) -> None:
        from selva_workers.search.web import WebSearchProvider

        provider = WebSearchProvider(api_key="")
        results = await provider.search("test query")
        assert results == []

    @pytest.mark.asyncio
    async def test_returns_empty_on_error(self) -> None:
        mock_client = AsyncMock()
        mock_client.post.side_effect = Exception("API down")
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)

        with patch("selva_workers.search.web.httpx.AsyncClient", return_value=mock_client):
            from selva_workers.search.web import WebSearchProvider

            provider = WebSearchProvider(api_key="test-key")
            results = await provider.search("test query")
            assert results == []

    def test_result_format(self) -> None:
        result = SearchResult(title="Test", url="https://example.com", snippet="A snippet")
        assert result.title == "Test"
        assert result.url == "https://example.com"
        assert result.snippet == "A snippet"


@pytest.fixture
def research_io(monkeypatch):
    """Only the graph runs. No real settings, events, retrieval, models or web calls."""
    monkeypatch.setenv("SEARCH_API_KEY", "fixture")
    settings = SimpleNamespace(
        nexus_api_url="https://fixture.invalid", event_emit_timeout_seconds=1
    )
    monkeypatch.setattr("selva_workers.config.get_settings", lambda: settings)
    monkeypatch.setattr("selva_workers.event_emitter.emit_event", AsyncMock())
    io = SimpleNamespace(
        context=AsyncMock(return_value=""),
        router=MagicMock(),
        model=AsyncMock(side_effect=["refined", "analysis", "finished report"]),
        web=AsyncMock(
            return_value=[
                SearchResult(title="One", url="https://fixture.invalid/one", snippet="evidence")
            ]
        ),
    )
    monkeypatch.setattr("selva_workers.prompts.build_experience_context", io.context)
    monkeypatch.setattr("selva_workers.inference.get_model_router", io.router)
    monkeypatch.setattr("selva_workers.inference.call_llm", io.model)
    monkeypatch.setattr("selva_workers.search.web.WebSearchProvider.search", io.web)
    return io


def _invoke(**updates: Unpack[ResearchState]):
    from selva_workers.graphs.research import build_research_graph

    initial: ResearchState = {"messages": [], "query": "original", "status": "running"}
    initial.update(updates)
    return build_research_graph().compile().invoke(initial)


def _assert_failed(state, reason):
    assert state["status"] == "error"
    assert state["result"] == {"error": reason}
    assert not state.get("sources")
    assert not state.get("synthesis")
    assert not any("report" in msg.additional_kwargs for msg in state.get("messages", []))


@pytest.mark.parametrize("key", ["", "  "])
def test_unconfigured_search_stops_before_model(research_io, monkeypatch, key):
    monkeypatch.setenv("SEARCH_API_KEY", key)
    state = _invoke(result={"detailed_findings": "stale"}, synthesis="old", sources=[{}])
    _assert_failed(state, "research_search_unconfigured")
    research_io.router.assert_not_called()
    research_io.context.assert_not_awaited()
    research_io.web.assert_not_awaited()


def test_missing_input_is_not_a_query(research_io):
    _assert_failed(_invoke(query="  "), "research_query_missing")
    research_io.router.assert_not_called()
    research_io.web.assert_not_awaited()


def test_missing_router_never_sends_raw_query(research_io):
    research_io.router.side_effect = RuntimeError("unavailable")
    _assert_failed(_invoke(), "research_query_failed")
    research_io.model.assert_not_awaited()
    research_io.web.assert_not_awaited()


@pytest.mark.parametrize("stage", ["query", "synthesis", "report"])
@pytest.mark.parametrize("failure", [RuntimeError("private diagnostic"), "   ", None])
def test_model_failure_stops_at_its_stage(research_io, stage, failure):
    replies = ["refined", "analysis", "report"]
    index = ["query", "synthesis", "report"].index(stage)
    replies[index] = failure
    research_io.model.side_effect = replies
    _assert_failed(_invoke(), f"research_{stage}_failed")
    assert research_io.model.await_count == index + 1
    assert research_io.web.await_count == int(index > 0)


@pytest.mark.parametrize(
    "results",
    [
        RuntimeError("private diagnostic"),
        [],
        [SearchResult(title="One", url="", snippet="content")],
        [SearchResult(title="One", url="https://fixture.invalid", snippet="  ")],
        [SearchResult(title="One", url="not a link", snippet="content")],
        [SearchResult(title=" ", url="https://fixture.invalid", snippet="content")],
    ],
)
def test_search_requires_usable_evidence(research_io, results):
    research_io.web.side_effect = [results]
    _assert_failed(_invoke(), "research_search_failed")
    research_io.model.assert_awaited_once()
    research_io.web.assert_awaited_once_with("refined")


@pytest.mark.parametrize("step", ["search", "synthesize", "format_report"])
def test_legacy_partial_state_cannot_issue_completion_evidence(research_io, step):
    from selva_workers.graphs import research

    previous = {
        "query": "old",
        "sources": [{"title": "old", "url": "https://fixture.invalid", "snippet": "old"}],
        "synthesis": "old",
        "result": {"source_count": 1},
    }
    _assert_failed(getattr(research, step)(previous), "research_unverified_checkpoint")
    research_io.router.assert_not_called()
    research_io.web.assert_not_awaited()
    assert previous["result"] == {"source_count": 1}


@pytest.mark.parametrize("worker_input", [True, False])
def test_report_requires_and_preserves_real_stage_outputs(research_io, worker_input):
    from langchain_core.messages import HumanMessage

    research_io.web.return_value.append(SearchResult(title="empty", url="", snippet=""))
    if worker_input:
        state = _invoke()
        research_io.context.assert_not_awaited()
    else:
        research_io.context.side_effect = RuntimeError("optional context unavailable")
        state = _invoke(query="", messages=[HumanMessage(content="original")], locale="es-MX")
        research_io.context.assert_awaited_once()
    calls = research_io.model.await_args_list
    assert len(calls) == 3
    assert all(call.kwargs["task_type"] == "research" for call in calls)
    prompts = [call.kwargs["messages"][0]["content"] for call in calls]
    assert prompts[0] == "original"
    research_io.web.assert_awaited_once_with("refined")
    assert "One: evidence" in prompts[1] and "empty" not in prompts[1]
    assert "analysis" in prompts[2]
    assert state["status"] == "completed"
    assert state["synthesis"] == "analysis"
    assert state["result"] == {
        "executive_summary": "finished report",
        "detailed_findings": "finished report",
        "sources": [{"title": "One", "url": "https://fixture.invalid/one"}],
        "source_count": 1,
        "research_evidence": {"search": "web", "synthesis": "llm", "report": "llm"},
    }
    assert state["messages"][-1].additional_kwargs["report"] == state["result"]


def test_report_preserves_body_with_a_nonblank_summary(research_io):
    report = " " * 501 + "findings"
    research_io.model.side_effect = ["refined", "analysis", report]
    result = _invoke()["result"]
    assert result["executive_summary"] == "findings"
    assert result["detailed_findings"] == report
