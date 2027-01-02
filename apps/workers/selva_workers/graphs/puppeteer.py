"""Puppeteer workflow graph -- decompose, assign, execute in parallel, aggregate, feedback."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, TypedDict

from langchain_core.messages import AIMessage
from langgraph.graph import END, StateGraph

from ..child_tasks import ChildUnconfirmedError, confirmed_ids, run_child, valid_plan
from ..event_emitter import instrumented_node
from .base import BaseGraphState
from .base import run_async as _run_async

logger = logging.getLogger(__name__)


# -- State --------------------------------------------------------------------


class PuppeteerState(BaseGraphState, TypedDict, total=False):
    """State for the puppeteer workflow."""

    org_id: str
    children_claimed: bool
    child_deadline: float
    subtasks: list[dict[str, Any]]
    subtask_results: list[dict[str, Any]]
    aggregated_result: dict[str, Any] | None
    max_parallel: int
    selected_agents: list[str]


# -- Node functions -----------------------------------------------------------


def _stop(state: PuppeteerState) -> PuppeteerState:
    return {
        **state,
        "messages": [
            *state.get("messages", []),
            AIMessage(content="Subtask completion unconfirmed"),
        ],
        "result": {"error": "subtasks_incomplete"},
        "aggregated_result": None,
        "status": "error",
    }


def _remote(state: PuppeteerState) -> bool:
    return (
        state.get("children_claimed") is True
        or os.environ.get("PUPPETEER_DISPATCH_SUBTASKS") == "true"
    )


def _valid_local(items: object) -> bool:
    return (
        isinstance(items, list)
        and 1 <= len(items) <= 5
        and all(
            isinstance(item, dict)
            and isinstance(item.get("description"), str)
            and bool(item["description"].strip())
            for item in items
        )
    )


@instrumented_node
def decompose(state: PuppeteerState) -> PuppeteerState:
    """Validate every subtask before scheduling any work."""
    messages = state.get("messages", [])
    description = state.get("description", "")
    remote = _remote(state)
    if not description.strip() or (remote and not state.get("children_claimed")):
        return _stop(state)

    # Try LLM-based decomposition
    try:
        import json as json_mod

        from selva_workers.inference import call_llm, get_model_router

        router = get_model_router()

        # Retrieve experience context for prompt enrichment
        experience_suffix = ""
        try:
            from selva_workers.prompts import build_experience_context

            agent_id = state.get("agent_id", "unknown")
            experience_suffix = _run_async(
                build_experience_context(
                    agent_id=agent_id,
                    agent_role="planner",
                    task_description=description,
                )
            )
        except Exception:
            logger.debug("Failed to retrieve experience context", exc_info=True)

        fields = (
            "description, graph_type (coding or research), optional required_skills (string list)"
            if remote
            else "description and type"
        )
        prompt = (
            "Decompose this task into 2-5 independent subtasks. "
            f"Return a JSON array of objects with these fields: {fields}.\n\n"
            f"Task: {description}"
        )
        if experience_suffix:
            prompt += f"\n\n{experience_suffix}"
        response = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": prompt}],
                system_prompt=("You are a task decomposition assistant. Return valid JSON only."),
                task_type="planning",
            )
        )

        subtasks = json_mod.loads(response)
    except Exception:
        return _stop(state)
    if not (valid_plan(subtasks, 5) if remote else _valid_local(subtasks)):
        return _stop(state)

    decompose_msg = AIMessage(content=f"Created {len(subtasks)} subtask(s) from description")
    return {
        **state,
        "messages": [*messages, decompose_msg],
        "subtasks": subtasks,
        "status": "decomposed",
    }


@instrumented_node
def assign(state: PuppeteerState) -> PuppeteerState:
    """Assign agents to subtasks using Thompson Sampling."""
    messages = state.get("messages", [])
    subtasks = state.get("subtasks", [])

    if state.get("status") == "error" or not subtasks:
        return _stop(state)
    if _remote(state):
        # Dispatch chooses the actual agent. Do not train on a local guess.
        return {**state, "selected_agents": [], "status": "assigned"}

    # Use bandit for agent selection
    try:
        from selva_orchestrator import PuppeteerOrchestrator

        orchestrator = PuppeteerOrchestrator()
        # Get available candidates from state
        agent_id = state.get("agent_id", "unknown")
        candidates = [agent_id] if agent_id != "unknown" else []

        selected = orchestrator.select_agents(len(subtasks), candidates or None)
        assign_msg = AIMessage(content=f"Assigned {len(selected)} agents via Thompson Sampling")
        return {
            **state,
            "messages": [*messages, assign_msg],
            "selected_agents": selected,
            "status": "assigned",
        }
    except Exception:
        logger.debug("Bandit assignment unavailable, using single agent fallback")

    # Fallback: assign the primary agent to all subtasks
    agent_id = state.get("agent_id", "unknown")
    assign_msg = AIMessage(content=f"Assigned agent {agent_id} to all {len(subtasks)} subtasks")
    return {
        **state,
        "messages": [*messages, assign_msg],
        "selected_agents": [agent_id] * len(subtasks),
        "status": "assigned",
    }


@instrumented_node
def execute_parallel(state: PuppeteerState) -> PuppeteerState:
    """Execute subtasks in parallel with semaphore-based concurrency control."""
    messages = state.get("messages", [])
    subtasks = state.get("subtasks", [])
    max_parallel = state.get("max_parallel", 3)

    remote = _remote(state)
    if (
        state.get("status") == "error"
        or type(max_parallel) is not int
        or max_parallel < 1
        or not (valid_plan(subtasks, 5) if remote else _valid_local(subtasks))
    ):
        return _stop(state)

    async def _execute_subtasks() -> list[dict[str, Any]]:
        if remote:
            # Do not submit more budgeted work after a refusal or lost reply.
            # Await each receipt before consuming the next dispatch slot.
            verified: list[dict[str, Any]] = []
            for index, subtask in enumerate(subtasks):
                receipt = await run_child(state, "puppeteer", subtask, index)
                if any(r["task_id"] == receipt["task_id"] for r in verified):
                    raise ChildUnconfirmedError
                verified.append(receipt)
            return verified

        semaphore = asyncio.Semaphore(max_parallel)

        async def _run_subtask_locally(subtask: dict[str, Any], index: int) -> dict[str, Any]:
            """Execute subtask in-process via LLM."""
            async with semaphore:
                try:
                    from selva_workers.inference import call_llm, get_model_router

                    router = get_model_router()
                    prompt = (
                        "Execute this subtask and provide a result summary:\n\n"
                        f"{subtask.get('description', '')}"
                    )
                    response = await call_llm(
                        router,
                        messages=[{"role": "user", "content": prompt}],
                        task_type="fast_coding",
                    )
                    if isinstance(response, str) and response.strip():
                        return {"index": index, "result": response, "success": True}
                except Exception:
                    logger.debug("Local subtask unavailable")
                return {"index": index, "success": False}

        tasks = [_run_subtask_locally(st, i) for i, st in enumerate(subtasks)]
        return list(await asyncio.gather(*tasks))

    try:
        results = _run_async(_execute_subtasks())
    except ChildUnconfirmedError:
        return _stop(state)
    if not all(r.get("success") is True for r in results):
        return _stop({**state, "subtask_results": results})

    exec_msg = AIMessage(
        content=(
            f"Executed {len(results)} subtasks "
            f"({sum(1 for r in results if r.get('success'))} succeeded)"
        )
    )
    return {
        **state,
        "messages": [*messages, exec_msg],
        "subtask_results": list(results),
        "status": "executed",
    }


@instrumented_node
def aggregate(state: PuppeteerState) -> PuppeteerState:
    """Aggregate subtask results into a unified result."""
    messages = state.get("messages", [])
    results = state.get("subtask_results", [])

    plan = state.get("subtasks", [])
    if (
        state.get("status") != "executed"
        or not results
        or len(results) != len(plan)
        or any(r.get("success") is not True or r.get("index") != i for i, r in enumerate(results))
    ):
        return _stop(state)
    if _remote(state):
        ids = confirmed_ids(state, "puppeteer")
        if not ids:
            return _stop(state)
        # Keep child artifacts with their tasks, out of a second model call.
        summary = {
            "summary": f"Verified {len(ids)} subtasks.",
            "subtask_count": len(ids),
            "success_count": len(ids),
            "completed_count": len(ids),
            "child_task_ids": ids,
        }
        return {**state, "aggregated_result": summary, "result": summary, "status": "aggregated"}
    if not all(isinstance(r.get("result"), str) and r["result"].strip() for r in results):
        return _stop(state)

    # Try LLM-based aggregation
    try:
        from selva_workers.inference import call_llm, get_model_router

        router = get_model_router()
        results_text = "\n".join(
            f"Subtask {r['index']}: {r.get('result', 'no result')}" for r in results
        )
        prompt = f"Aggregate these subtask results into a coherent summary:\n\n{results_text}"
        response = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": prompt}],
                task_type="planning",
            )
        )

        if not isinstance(response, str) or not response.strip():
            return _stop(state)
        aggregated: dict[str, Any] = {
            "summary": response,
            "subtask_count": len(results),
            "success_count": sum(1 for r in results if r.get("success")),
        }
    except Exception:
        return _stop(state)

    agg_msg = AIMessage(content=f"Aggregated {len(results)} results")
    return {
        **state,
        "messages": [*messages, agg_msg],
        "aggregated_result": aggregated,
        "result": aggregated,
        "status": "aggregated",
    }


@instrumented_node
def feedback(state: PuppeteerState) -> PuppeteerState:
    """Record outcomes in the bandit for future learning."""
    messages = state.get("messages", [])
    results = state.get("subtask_results", [])
    selected_agents = state.get("selected_agents", [])

    if (
        state.get("status") != "aggregated"
        or not results
        or len(results) != len(state.get("subtasks", []))
        or not state.get("aggregated_result")
        or any(r.get("success") is not True for r in results)
    ):
        return _stop(state)
    if _remote(state):
        ids = confirmed_ids(state, "puppeteer")
        if not ids or (state.get("result") or {}).get("child_task_ids") != ids:
            return _stop(state)
        return {**state, "status": "completed"}

    # Calculate reward based on success rate
    success_rate = sum(1 for r in results if r.get("success")) / len(results) if results else 0.0

    # Update bandit
    try:
        from selva_orchestrator import PuppeteerOrchestrator

        orchestrator = PuppeteerOrchestrator()
        for agent_id in set(selected_agents):
            if agent_id != "unknown":
                orchestrator.record_outcome(agent_id, success_rate)

        feedback_msg = AIMessage(
            content=(
                f"Recorded feedback: {success_rate:.0%} success rate "
                f"for {len(set(selected_agents))} agents"
            )
        )
    except Exception:
        feedback_msg = AIMessage(content="Feedback unavailable")

    return {
        **state,
        "messages": [*messages, feedback_msg],
        "status": "completed",
    }


# -- Graph construction -------------------------------------------------------


def build_puppeteer_graph() -> StateGraph:
    """Construct the puppeteer workflow state graph.

    Flow::

        decompose -> assign (bandit) -> execute_parallel -> aggregate -> feedback -> END
    """
    graph = StateGraph(PuppeteerState)

    graph.add_node("decompose", decompose)
    graph.add_node("assign", assign)
    graph.add_node("execute_parallel", execute_parallel)
    graph.add_node("aggregate", aggregate)
    graph.add_node("feedback", feedback)

    graph.set_entry_point("decompose")
    graph.add_edge("decompose", "assign")
    graph.add_edge("assign", "execute_parallel")
    graph.add_edge("execute_parallel", "aggregate")
    graph.add_edge("aggregate", "feedback")
    graph.add_edge("feedback", END)

    return graph
