"""Research workflow graph -- query formulation, search, synthesis, report."""

from __future__ import annotations

import logging
import os
from typing import Any, Literal, TypedDict
from urllib.parse import urlsplit

from langchain_core.messages import AIMessage
from langgraph.graph import END, StateGraph

from ..event_emitter import instrumented_node
from .base import BaseGraphState
from .base import run_async as _run_async

logger = logging.getLogger(__name__)


# -- State --------------------------------------------------------------------


class ResearchState(BaseGraphState, TypedDict, total=False):
    """Extended state for the research workflow."""

    query: str
    sources: list[dict[str, Any]]
    synthesis: str | None
    # Old checkpoints may carry dummy sources or fallback text under the same status.
    verified_stage: Literal["query", "search", "synthesis"] | None


def _fail(state: ResearchState, reason: str) -> ResearchState:
    return {
        **state,
        "status": "error",
        "result": {"error": reason},
        "verified_stage": None,
        "sources": [],
        "synthesis": None,
    }


def _web_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


# -- Node functions -----------------------------------------------------------


@instrumented_node
def formulate_query(state: ResearchState) -> ResearchState:
    """Refine the requested query. Never send raw text as a fallback to web search."""
    messages = state.get("messages", [])
    if not os.environ.get("SEARCH_API_KEY", "").strip():
        return _fail(state, "research_search_unconfigured")

    # Workers put the description in query with no messages. Only message-based
    # callers previously supplied their text to the optional experience lookup.
    query = (state.get("query") or "").strip()
    raw_text = (
        query
        or " ".join(
            msg.content
            for msg in messages
            if hasattr(msg, "content") and isinstance(msg.content, str)
        ).strip()
    )
    if not raw_text:
        return _fail(state, "research_query_missing")

    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()

        # Retrieve experience context for prompt enrichment
        experience_ctx = ""
        if not query:
            try:
                from ..prompts import build_experience_context

                agent_id = state.get("agent_id", "unknown")
                experience_ctx = _run_async(
                    build_experience_context(
                        agent_id=agent_id,
                        agent_role="researcher",
                        task_description=raw_text,
                    )
                )
            except Exception:
                logger.debug("Failed to retrieve experience context", exc_info=True)

        skill_ctx = state.get("agent_system_prompt", "")
        locale = state.get("locale", "en")
        if locale == "es-MX":
            base_prompt = (
                "Reescriba esto como una consulta de busqueda optima. "
                "Devuelva unicamente la consulta."
            )
        else:
            base_prompt = "Rewrite this into an optimal search query. Return only the query."
        parts = [p for p in [skill_ctx, experience_ctx, base_prompt] if p]
        system_prompt = "\n\n".join(parts)
        refined_query = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": raw_text}],
                system_prompt=system_prompt,
                task_type="research",
            )
        )
    except Exception:
        return _fail(state, "research_query_failed")
    if not isinstance(refined_query, str) or not refined_query.strip():
        return _fail(state, "research_query_failed")

    query_message = AIMessage(
        content=f"Search query formulated: {refined_query[:200]}",
        additional_kwargs={"action_category": "api_call"},
    )

    return {
        **state,
        "messages": [*messages, query_message],
        "query": refined_query.strip(),
        "status": "querying",
        "verified_stage": "query",
        "sources": [],
        "synthesis": None,
        "result": None,
    }


@instrumented_node
def search(state: ResearchState) -> ResearchState:
    """Only provider results with attributable source material can support a report."""
    messages = state.get("messages", [])
    query = state.get("query", "")
    if state.get("verified_stage") != "query" or not query.strip():
        return _fail(state, "research_unverified_checkpoint")
    api_key = os.environ.get("SEARCH_API_KEY", "")
    if not api_key.strip():
        return _fail(state, "research_search_unconfigured")

    try:
        from ..search.web import WebSearchProvider

        provider = WebSearchProvider(api_key=api_key)
        results = _run_async(provider.search(query))
        sources = [
            {"title": r.title.strip(), "url": r.url.strip(), "snippet": r.snippet.strip()}
            for r in results
            if r.title.strip() and r.snippet.strip() and _web_url(r.url.strip())
        ]
    except Exception:
        return _fail(state, "research_search_failed")
    if not sources:
        return _fail(state, "research_search_failed")

    search_message = AIMessage(
        content=f"Search complete: {len(sources)} sources found.",
        additional_kwargs={"action_category": "api_call", "source_count": len(sources)},
    )

    return {
        **state,
        "messages": [*messages, search_message],
        "sources": sources,
        "status": "searching",
        "verified_stage": "search",
    }


@instrumented_node
def synthesize(state: ResearchState) -> ResearchState:
    """Synthesize collected sources into a coherent analysis."""
    messages = state.get("messages", [])
    sources = state.get("sources", [])
    if state.get("verified_stage") != "search" or not sources:
        return _fail(state, "research_unverified_checkpoint")

    source_summaries = "\n".join(
        f"- {s.get('title', 'Unknown')}: {s.get('snippet', '')}" for s in sources
    )

    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()
        locale = state.get("locale", "en")
        if locale == "es-MX":
            prompt = f"Sintetice estas fuentes:\n{source_summaries}"
        else:
            prompt = f"Synthesize these sources:\n{source_summaries}"
        skill_ctx = state.get("agent_system_prompt", "")
        if locale == "es-MX":
            base_prompt = (
                "Usted es un analista de investigacion. Sintetice las fuentes "
                "en un analisis coherente."
            )
        else:
            base_prompt = "You are a research analyst. Synthesize sources into a coherent analysis."
        system_prompt = f"{skill_ctx}\n\n{base_prompt}" if skill_ctx else base_prompt
        synthesis_text = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": prompt}],
                system_prompt=system_prompt,
                task_type="research",
            )
        )
    except Exception:
        return _fail(state, "research_synthesis_failed")
    if not isinstance(synthesis_text, str) or not synthesis_text.strip():
        return _fail(state, "research_synthesis_failed")

    synthesis_message = AIMessage(
        content="Synthesis complete.",
        additional_kwargs={"action_category": "file_read"},
    )

    return {
        **state,
        "messages": [*messages, synthesis_message],
        "synthesis": synthesis_text,
        "status": "synthesizing",
        "verified_stage": "synthesis",
    }


@instrumented_node
def format_report(state: ResearchState) -> ResearchState:
    """Only a completed search, synthesis and nonempty report establish success."""
    messages = state.get("messages", [])
    synthesis = state.get("synthesis")
    sources = state.get("sources", [])
    if state.get("verified_stage") != "synthesis" or not sources or not synthesis:
        return _fail(state, "research_unverified_checkpoint")

    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()
        skill_ctx = state.get("agent_system_prompt", "")
        locale = state.get("locale", "en")
        if locale == "es-MX":
            base_prompt = (
                "Formatee la sintesis de investigacion en un reporte estructurado con secciones."
            )
            user_content = f"Formatee esto como un reporte:\n{synthesis}"
        else:
            base_prompt = "Format the research synthesis into a structured report with sections."
            user_content = f"Format this into a report:\n{synthesis}"
        system_prompt = f"{skill_ctx}\n\n{base_prompt}" if skill_ctx else base_prompt
        formatted = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": user_content}],
                system_prompt=system_prompt,
                task_type="research",
            )
        )
    except Exception:
        return _fail(state, "research_report_failed")
    if not isinstance(formatted, str) or not formatted.strip():
        return _fail(state, "research_report_failed")

    report_sections = {
        "executive_summary": formatted.strip()[:500],
        "detailed_findings": formatted,
        "sources": [{"title": s["title"], "url": s["url"]} for s in sources],
        "source_count": len(sources),
        "research_evidence": {"search": "web", "synthesis": "llm", "report": "llm"},
    }

    report_message = AIMessage(
        content="Research report formatted and ready for delivery.",
        additional_kwargs={"action_category": "file_read", "report": report_sections},
    )

    return {
        **state,
        "messages": [*messages, report_message],
        "status": "completed",
        "verified_stage": None,
        "result": report_sections,
    }


# -- Graph construction -------------------------------------------------------


def _continue(state: ResearchState) -> str:
    return END if state["status"] == "error" else "next"


def build_research_graph() -> StateGraph[ResearchState, None, ResearchState, ResearchState]:
    """Construct and compile the research workflow state graph.

    Flow::

        formulate_query -> search -> synthesize -> format_report -> END

    Stop at the first unavailable step without calling downstream providers.
    """
    graph: StateGraph[ResearchState, None, ResearchState, ResearchState] = StateGraph(ResearchState)

    graph.add_node("formulate_query", formulate_query)
    graph.add_node("search", search)
    graph.add_node("synthesize", synthesize)
    graph.add_node("format_report", format_report)

    graph.set_entry_point("formulate_query")
    graph.add_conditional_edges("formulate_query", _continue, {"next": "search", END: END})
    graph.add_conditional_edges("search", _continue, {"next": "synthesize", END: END})
    graph.add_conditional_edges("synthesize", _continue, {"next": "format_report", END: END})
    graph.add_edge("format_report", END)

    return graph
