"""Plan a bounded sequence and advance only after each verified child completion."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.graph import END, StateGraph

from ..child_tasks import ChildUnconfirmedError, confirmed_ids, run_child, valid_plan
from ..event_emitter import instrumented_node
from .base import BaseGraphState
from .base import run_async as _run_async


class ProjectState(BaseGraphState, total=False):
    org_id: str
    children_claimed: bool
    child_deadline: float
    goal: str
    milestones: list[dict[str, Any]]
    current_milestone: int
    dispatched_tasks: list[dict[str, Any]]
    completed_tasks: list[dict[str, Any]]
    adjustments: list[str]
    iteration: int
    max_iterations: int


def _stop(state: ProjectState) -> ProjectState:
    return {
        **state,
        "messages": [
            *state.get("messages", []),
            AIMessage(content="Project completion unconfirmed"),
        ],
        "status": "error",
        "result": {"error": "project_incomplete"},
    }


@instrumented_node
def analyze(state: ProjectState) -> ProjectState:
    """Analyze the strategic goal and identify constraints, resources, and risks."""
    messages = state.get("messages", [])
    goal = state.get("goal", state.get("description", ""))

    locale = state.get("locale", "")
    if not locale:
        wf_vars = state.get("workflow_variables", {})
        locale = wf_vars.get("locale", "en") if isinstance(wf_vars, dict) else "en"

    if not state.get("children_claimed") or not isinstance(goal, str) or not goal.strip():
        return _stop(state)

    async def _analyze() -> str:
        try:
            from selva_workers.inference import call_llm, get_model_router

            router = get_model_router()
            if locale == "es-MX":
                prompt = (
                    "Usted es un asesor estrategico para MADFAM, un ecosistema "
                    "tecnologico soberano.\n"
                    "Analice este objetivo e identifique:\n"
                    "1. Restricciones y dependencias clave\n"
                    "2. Recursos disponibles (agentes, infraestructura, servicios)\n"
                    "3. Riesgos y estrategias de mitigacion\n"
                    "4. Metricas de exito\n\n"
                    f"Objetivo: {goal}\n\n"
                    'Responda en JSON: {"constraints": [...], "resources": [...], '
                    '"risks": [...], "metrics": [...]}'
                )
            else:
                prompt = (
                    "You are a strategic advisor for MADFAM, a sovereign tech ecosystem.\n"
                    "Analyze this goal and identify:\n"
                    "1. Key constraints and dependencies\n"
                    "2. Available resources (agents, infrastructure, services)\n"
                    "3. Risks and mitigation strategies\n"
                    "4. Success metrics\n\n"
                    f"Goal: {goal}\n\n"
                    'Respond in JSON: {"constraints": [...], "resources": [...], '
                    '"risks": [...], "metrics": [...]}'
                )
            return await call_llm(
                router,
                messages=[{"role": "user", "content": prompt}],
                task_type="planning",
            )
        except Exception:
            return ""

    analysis = _run_async(_analyze())
    try:
        parsed = json.loads(analysis)
    except (ValueError, TypeError):
        return _stop(state)
    if (
        not isinstance(parsed, dict)
        or not all(
            isinstance(parsed.get(key), list)
            for key in ("constraints", "resources", "risks", "metrics")
        )
        or not parsed["metrics"]
    ):
        return _stop(state)
    return {
        **state,
        "goal": goal,
        "messages": [*messages, AIMessage(content=f"Analysis complete:\n{analysis}")],
        "status": "analyzed",
    }


@instrumented_node
def decompose(state: ProjectState) -> ProjectState:
    """Decompose the goal into ordered milestones with explicit execution kinds."""
    if state.get("status") != "analyzed":
        return _stop(state)
    messages = state.get("messages", [])
    goal = state.get("goal", "")
    locale = state.get("locale", "")
    if not locale:
        wf_vars = state.get("workflow_variables", {})
        locale = wf_vars.get("locale", "en") if isinstance(wf_vars, dict) else "en"

    async def _decompose() -> list[dict[str, Any]]:
        try:
            from selva_workers.inference import call_llm, get_model_router

            router = get_model_router()
            if locale == "es-MX":
                prompt = (
                    "Descomponga este objetivo en 3-7 hitos secuenciales.\n"
                    "Cada hito debe tener un tipo explicito y una descripcion completa.\n\n"
                    f"Objetivo: {goal}\n\n"
                    'Responda en arreglo JSON: [{"title": str, "description": str, '
                    '"graph_type": str (coding|research), '
                    '"required_skills": [str]}]'
                )
            else:
                prompt = (
                    "Decompose this goal into 3-7 sequential milestones.\n"
                    "Give each milestone an explicit type and a self-contained description.\n\n"
                    f"Goal: {goal}\n\n"
                    'Respond in JSON array: [{"title": str, "description": str, '
                    '"graph_type": str (coding|research), '
                    '"required_skills": [str]}]'
                )
            resp = await call_llm(
                router,
                messages=[{"role": "user", "content": prompt}],
                task_type="planning",
            )
            planned = json.loads(resp)
            return planned if isinstance(planned, list) and valid_plan(planned, 7) else []
        except Exception:
            return []

    milestones = _run_async(_decompose())
    if not milestones:
        return _stop(state)
    return {
        **state,
        "milestones": milestones,
        "current_milestone": 0,
        "iteration": 0,
        "dispatched_tasks": [],
        "completed_tasks": [],
        "messages": [*messages, AIMessage(content=f"Planned {len(milestones)} milestones")],
        "status": "planned",
    }


@instrumented_node
def dispatch_batch(state: ProjectState) -> ProjectState:
    """Submit one milestone once. A lost reply must never start a replacement."""
    milestones = state.get("milestones", [])
    slot = state.get("current_milestone", 0)
    sent = state.get("dispatched_tasks", [])
    done = state.get("completed_tasks", [])
    if (
        state.get("status") not in ("planned", "milestone_complete")
        or not valid_plan(milestones, 7)
        or not len(done) == slot == len(sent) < len(milestones)
        or slot >= state.get("max_iterations", 7)
    ):
        return _stop(state)

    try:
        receipt = _run_async(run_child(state, "project", milestones[slot], slot))
    except ChildUnconfirmedError:
        return _stop(state)
    return {
        **state,
        "dispatched_tasks": [*sent, receipt],
        "status": "confirming",
    }


@instrumented_node
def monitor(state: ProjectState) -> ProjectState:
    """Check the evidence for the entire completed prefix before advancing."""
    slot = state.get("current_milestone", 0)
    sent = state.get("dispatched_tasks", [])
    if state.get("status") != "confirming" or len(sent) != slot + 1:
        return _stop(state)
    prefix = {
        **state,
        "milestones": state.get("milestones", [])[: slot + 1],
        "completed_tasks": sent,
    }
    if not confirmed_ids(prefix, "project"):
        return _stop(state)
    return {
        **state,
        "completed_tasks": sent,
        "current_milestone": slot + 1,
        "iteration": slot + 1,
        "status": "milestone_complete",
    }


@instrumented_node
def report(state: ProjectState) -> ProjectState:
    """Never publish an empty, partial, repeated or simulated receipt."""
    ids = confirmed_ids(state, "project")
    if state.get("status") != "milestone_complete" or not ids:
        return _stop(state)

    summary = f"Completed {len(ids)} of {len(ids)} milestones."
    return {
        **state,
        "messages": [*state.get("messages", []), AIMessage(content=summary)],
        "status": "completed",
        "result": {"summary": summary, "completed_count": len(ids), "child_task_ids": ids},
    }


def should_continue(state: ProjectState) -> str:
    current = state.get("current_milestone", 0)
    if (
        state.get("status") != "milestone_complete"
        or current >= len(state.get("milestones", []))
        or current >= state.get("max_iterations", 7)
    ):
        return "report"
    return "dispatch_batch"


def build_project_graph() -> StateGraph:
    """Build the project orchestration graph."""
    graph = StateGraph(ProjectState)

    graph.add_node("analyze", analyze)
    graph.add_node("decompose", decompose)
    graph.add_node("dispatch_batch", dispatch_batch)
    graph.add_node("monitor", monitor)
    graph.add_node("report", report)

    graph.set_entry_point("analyze")
    graph.add_edge("analyze", "decompose")
    graph.add_edge("decompose", "dispatch_batch")
    graph.add_edge("dispatch_batch", "monitor")
    graph.add_conditional_edges(
        "monitor",
        should_continue,
        {"dispatch_batch": "dispatch_batch", "report": "report"},
    )
    graph.add_edge("report", END)

    return graph
