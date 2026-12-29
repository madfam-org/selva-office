"""Coding workflow graph -- plan, implement, test, review, push."""

from __future__ import annotations

import json as _json
import logging
import re
import shlex
import sys
from pathlib import Path
from typing import Any, TypedDict, cast

from langchain_core.messages import AIMessage
from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from ..event_emitter import instrumented_node
from ..tools.bash_tool import BashResult, BashTool
from ..ui_audit import (
    approval_summary,
    finalize_after_review,
    route_after_ui_audit,
    run_ui_audit,
    skill_context,
)
from .base import BaseGraphState, check_permission
from .base import run_async as _run_async

logger = logging.getLogger(__name__)

# The test node's command. It runs in the worktree via BashTool's working
# directory, so it carries no ``cd`` or shell operators. It names the
# interpreter running this worker rather than whatever ``python`` comes first
# on the child's PATH, so the tests run with the same interpreter and
# installed packages as the worker itself.
TEST_COMMAND = f"{shlex.quote(sys.executable)} -m pytest --tb=short -q"


# -- State --------------------------------------------------------------------


class CodingState(BaseGraphState, TypedDict, total=False):
    """Extended state for the coding workflow."""

    code_changes: list[dict[str, Any]]
    test_results: dict[str, Any] | None
    branch_name: str | None
    iteration: int
    worktree_path: str | None
    repo_path: str | None
    # Impeccable UI/UX gate (see selva_workers.ui_audit)
    ui_ux_task: bool
    impeccable_command: str
    impeccable_reference: str
    ui_audit: dict[str, Any] | None


# -- Node functions -----------------------------------------------------------


@instrumented_node
def plan(state: CodingState) -> CodingState:
    """Generate an implementation plan from the task description.

    Calls the inference router to produce a structured plan.  Falls back
    to a deterministic static plan when no LLM provider is configured or
    the response cannot be parsed.
    """
    messages = state.get("messages", [])
    task_description = ""
    for msg in messages:
        # langchain BaseMessage.content is `str | list[str | dict]` — only
        # str content contributes to the plan prompt; list-shaped content
        # (multimodal blocks) is skipped.
        content = getattr(msg, "content", None)
        if isinstance(content, str):
            task_description += content + "\n"

    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()
        from ..prompts import build_experience_context, build_plan_prompt

        # Retrieve experience context for prompt enrichment
        experience_ctx = ""
        try:
            agent_id = state.get("agent_id", "unknown")
            experience_ctx = _run_async(
                build_experience_context(
                    agent_id=agent_id,
                    agent_role="coder",
                    task_description=task_description.strip(),
                )
            )
        except Exception:
            logger.debug("Failed to retrieve experience context", exc_info=True)

        skill_ctx = skill_context(dict(state), "plan")
        repo_path = state.get("repo_path")
        locale = state.get("locale", "en")
        system_prompt = build_plan_prompt(
            task_description.strip(),
            repo_path=repo_path,
            skill_ctx=skill_ctx,
            experience_ctx=experience_ctx,
            locale=locale,
        )
        llm_response = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": task_description.strip()}],
                system_prompt=system_prompt,
                task_type="planning",
                response_format={"type": "json_object"},
            )
        )
        plan_output = _json.loads(llm_response)
        if not isinstance(plan_output.get("steps"), list):
            raise ValueError("Invalid plan format")
    except Exception:
        # Fallback: static plan when LLM unavailable or response unparseable.
        plan_output = {
            "description": task_description.strip(),
            "steps": [
                "Analyze requirements from task description",
                "Identify files to create or modify",
                "Implement changes in isolated worktree",
                "Write or update tests",
                "Run test suite and validate",
            ],
        }

    plan_message = AIMessage(
        content=f"Implementation plan generated with {len(plan_output['steps'])} steps.",
        additional_kwargs={"plan": plan_output, "action_category": "file_read"},
    )

    # Create a worktree for isolated work when a repo_path is available.
    worktree_path = state.get("worktree_path")
    repo_path = state.get("repo_path")
    if repo_path and not worktree_path:
        try:
            from ..tools.git_tool import GitTool

            git_tool = GitTool()
            task_id = state.get("task_id", "unknown")
            worktree_path = _run_async(git_tool.create_worktree(repo_path, f"selva/task-{task_id}"))
            logger.info("Created worktree at %s", worktree_path)
        except Exception:
            logger.warning("Failed to create coding worktree")

    task_id = state.get("task_id", "unknown")
    branch = state.get("branch_name") or f"selva/task-{task_id}"

    return {
        **state,
        "messages": [*messages, plan_message],
        "status": "planning",
        "code_changes": [],
        "iteration": state.get("iteration", 0),
        "worktree_path": worktree_path,
        "branch_name": branch,
    }


@instrumented_node
def implement(state: CodingState) -> CodingState:
    """Write code changes based on the implementation plan.

    Calls the inference router with the current plan step context.
    Only apply actual generated files inside the task's worktree.
    """
    messages = state.get("messages", [])
    iteration = state.get("iteration", 0) + 1
    worktree_path = state.get("worktree_path")

    # Permission check before writing files.
    from selva_permissions.types import PermissionLevel

    perm = check_permission(state, "file_write")
    if perm.level == PermissionLevel.DENY:
        deny_msg = AIMessage(content="File write denied by permission engine.")
        return {
            **state,
            "messages": [*messages, deny_msg],
            "status": "blocked",
        }

    if not worktree_path:
        return _failed(state, "No coding worktree available.")

    max_retries = 2
    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()
        plan_msg = next(
            (
                m
                for m in reversed(messages)
                if "plan" in (getattr(m, "additional_kwargs", None) or {})
            ),
            None,
        )
        plan_steps = plan_msg.additional_kwargs["plan"]["steps"] if plan_msg else []
        step_idx = min(iteration - 1, len(plan_steps) - 1) if plan_steps else 0
        current_step = plan_steps[step_idx] if plan_steps else "Implement changes"

        from ..prompts import build_implement_prompt

        skill_ctx = skill_context(dict(state), "implement")
        locale = state.get("locale", "en")
        system_prompt = build_implement_prompt(
            step=current_step,
            iteration=iteration,
            repo_path=state.get("repo_path"),
            worktree_path=worktree_path,
            skill_ctx=skill_ctx,
            locale=locale,
        )

        last_error: str | None = None
        for attempt in range(1 + max_retries):
            user_content = f"Implement step {iteration}: {current_step}"
            if last_error and attempt > 0:
                user_content = (
                    f"Your previous response was not valid JSON: {last_error}. "
                    "Return ONLY a JSON object with key 'files' containing an "
                    "array of objects with 'path' and 'content' keys.\n\n"
                    f"Original request: Implement step {iteration}: {current_step}"
                )

            raw = _run_async(
                call_llm(
                    router,
                    messages=[{"role": "user", "content": user_content}],
                    system_prompt=system_prompt,
                    task_type="coding",
                    response_format={"type": "json_object"},
                )
            )

            try:
                parsed = _json.loads(raw)
                if isinstance(parsed, dict) and isinstance(parsed.get("files"), list):
                    code_output = raw
                    break
                last_error = "Response missing 'files' array"
            except _json.JSONDecodeError as exc:
                last_error = str(exc)
                logger.warning(
                    "LLM returned invalid JSON (attempt %d/%d): %s",
                    attempt + 1,
                    1 + max_retries,
                    last_error,
                )
        else:
            return _failed(state, "No valid implementation after bounded refinement.")
    except Exception:
        return _failed(state, "Implementation unavailable.")

    # A missing content field must not become an empty write.
    files = parsed["files"]
    if not files or any(
        not isinstance(item, dict)
        or not isinstance(item.get("path"), str)
        or not item["path"].strip()
        or not isinstance(item.get("content"), str)
        for item in files
    ):
        return _failed(state, "Incomplete implementation.")
    try:
        files_written = _write_files_to_worktree(
            worktree_path, code_output, state, placeholder_ok=False
        )
    except (OSError, ValueError):
        return _failed(state, "Implementation write failed.")
    if len(files_written) != len(files):
        return _failed(state, "Incomplete implementation.")

    summary = code_output[:500]

    change_record: dict[str, Any] = {
        "iteration": iteration,
        "files_modified": files_written,
        "summary": summary,
    }

    impl_message = AIMessage(
        content=f"Code changes applied (iteration {iteration}): "
        f"{len(files_written)} files written.",
        additional_kwargs={"action_category": "file_write"},
    )

    existing_changes = state.get("code_changes", [])

    return {
        **state,
        "messages": [*messages, impl_message],
        "status": "implementing",
        "test_results": None,
        "code_changes": [*existing_changes, change_record],
        "iteration": iteration,
    }


def _write_files_to_worktree(
    worktree_path: str | None,
    code_output: str | None,
    state: CodingState,
    *,
    placeholder_ok: bool = True,
) -> list[str]:
    """Parse LLM JSON output and write files to the worktree.

    Returns a list of relative paths written.  When *placeholder_ok* is
    ``True`` (no LLM configured) a placeholder file is written as a
    fallback.  When ``False`` (LLM was available but produced garbage),
    the caller should treat an empty return as an error.
    """
    if not worktree_path:
        return []

    wt = Path(worktree_path)
    files_written: list[str] = []

    if code_output:
        try:
            parsed = _json.loads(code_output)
            for entry in parsed.get("files", []):
                rel_path = entry.get("path", "")
                content = entry.get("content", "")
                if not rel_path or not isinstance(content, str):
                    continue
                # Security: reject absolute paths and directory traversals.
                if rel_path.startswith("/") or ".." in rel_path.split("/"):
                    logger.warning("Rejected unsafe path: %s", rel_path)
                    continue
                target = wt / rel_path
                if not target.resolve().is_relative_to(wt.resolve()):
                    logger.warning("Rejected path escaping worktree: %s", rel_path)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
                files_written.append(rel_path)
        except (_json.JSONDecodeError, KeyError, TypeError):
            logger.warning("Failed to parse LLM code output as JSON")

    # Placeholder only when no LLM was configured (not when LLM failed).
    if not files_written and placeholder_ok:
        desc = state.get("description", "Agent task")
        placeholder = wt / "SELVA_PLACEHOLDER.md"
        placeholder.write_text(f"# Selva Placeholder\n\nTask: {desc}\n")
        files_written.append("SELVA_PLACEHOLDER.md")

    return files_written


def _failed(state: CodingState, reason: str) -> CodingState:
    return {
        **state,
        "status": "error",
        "messages": [*state.get("messages", []), AIMessage(content=reason)],
        "result": {"error": reason},
    }


def _succeeded(outcome: BashResult) -> bool:
    return (
        type(outcome.return_code) is int
        and outcome.return_code == 0
        and outcome.timed_out is False
        and outcome.success is True
    )


def _verified_tests(state: CodingState) -> bool:
    results = state.get("test_results") or {}
    return (
        results.get("source") == "pytest"
        and type(results.get("iteration")) is int
        and results["iteration"] == state.get("iteration")
        and type(results.get("return_code")) is int
        and results["return_code"] == 0
        and results.get("passed") is True
        and results.get("timed_out") is False
    )


@instrumented_node
def test(state: CodingState) -> CodingState:
    """Require actual pytest evidence, scoped to this task and iteration."""
    iteration = state.get("iteration", 0)
    worktree_path = state.get("worktree_path")
    if not worktree_path:
        return _failed({**state, "test_results": None}, "No test worktree available.")

    try:
        # A shared mutable cwd can attribute one concurrent job's tests to another.
        runner = BashTool(allowed_cwd=worktree_path)
        outcome = _run_async(runner.execute(TEST_COMMAND))
        summary = outcome.stdout.rstrip().rsplit("\n", 1)[-1].strip("= ")
        failed = bool(re.search(r"\b[1-9]\d* (?:failed|errors?)\b", summary))
        passed = (
            _succeeded(outcome)
            and not failed
            and bool(re.search(r"(?:^|, )[1-9]\d* passed\b", summary))
        )
        results = {
            "source": "pytest",
            "iteration": iteration,
            "return_code": outcome.return_code,
            "timed_out": outcome.timed_out,
            "passed": passed,
            "raw_output": outcome.stdout,
        }
        if not passed:
            results["stderr"] = outcome.stderr
    except Exception:
        unavailable = {"source": "unavailable", "iteration": iteration, "passed": False}
        return _failed({**state, "test_results": unavailable}, "Test runner unavailable.")

    updated: CodingState = {**state, "test_results": results}
    # A missing executable/module can also exit 1. Only refine a genuine failure.
    if not passed and not (
        failed
        and type(outcome.return_code) is int
        and outcome.return_code == 1
        and outcome.timed_out is False
        and iteration < 3
    ):
        return _failed(updated, "No passing test evidence.")
    test_message = AIMessage(
        content=f"Tests {'passed' if passed else 'failed'} (iteration {iteration}, source=pytest).",
        additional_kwargs={"action_category": "bash_execute", "test_results": results},
    )
    return {
        **updated,
        "messages": [*state.get("messages", []), test_message],
        "status": "testing",
    }


@instrumented_node
def review(state: CodingState) -> CodingState:
    """Self-review the accumulated code changes.

    Calls the inference router to perform an LLM-powered code review.
    Falls back to an auto-approve summary when no LLM is available.
    """
    messages = state.get("messages", [])
    code_changes = state.get("code_changes", [])

    try:
        from ..inference import call_llm, get_model_router

        router = get_model_router()
        from ..prompts import build_review_prompt

        changes_text = "\n".join(c.get("summary", "") for c in code_changes)
        skill_ctx = skill_context(dict(state), "review")
        locale = state.get("locale", "en")
        system_prompt = build_review_prompt(
            changes_text,
            skill_ctx=skill_ctx,
            locale=locale,
        )
        review_text = _run_async(
            call_llm(
                router,
                messages=[{"role": "user", "content": f"Review these changes:\n{changes_text}"}],
                system_prompt=system_prompt,
                task_type="review",
                response_format={"type": "json_object"},
            )
        )
        review_summary = _json.loads(review_text)
    except Exception:
        review_summary = {
            "changes_reviewed": len(code_changes),
            "issues_found": 0,
            "recommendation": "approve",
        }

    reviewed = review_summary.get("changes_reviewed", 0)
    issues = review_summary.get("issues_found", 0)
    review_message = AIMessage(
        content=f"Code review complete: {reviewed} change sets reviewed, {issues} issues found.",
        additional_kwargs={"action_category": "file_read", "review": review_summary},
    )

    updated: dict[str, Any] = {
        **state,
        "messages": [*messages, review_message],
        "status": "reviewed",
    }
    # Impeccable gate: record justified/unjustified findings (block mode may
    # set status="blocked", which ends the graph before the push gate).
    updated.update(finalize_after_review(dict(state), review_summary))
    return cast(CodingState, updated)


@instrumented_node
def ui_audit(state: CodingState) -> CodingState:
    """Run the pinned impeccable detector on changed UI files (UI/UX tasks)."""
    return cast(CodingState, run_ui_audit(dict(state)))


@instrumented_node
def push_gate(state: CodingState) -> CodingState:
    """Interrupt execution before git push to require human approval.

    Uses LangGraph's ``interrupt()`` to pause the graph.  The Tactician
    must walk to the agent's Review Station and press 'A' to approve.
    """
    worktree_path = state.get("worktree_path")
    branch = state.get("branch_name")
    if not (
        worktree_path and branch and state.get("status") == "reviewed" and _verified_tests(state)
    ):
        return _failed(state, "Missing current review, tests or push target.")
    code_changes = state.get("code_changes", [])

    approval_context = {
        "action": "git_push",
        "branch": branch,
        "change_count": len(code_changes),
        "test_results": state.get("test_results"),
    }
    ui_gate = approval_summary(dict(state))
    if ui_gate is not None:
        approval_context["ui_audit"] = ui_gate

    # This call pauses graph execution and emits an interrupt event.
    decision = interrupt(approval_context)

    if not isinstance(decision, dict) or decision.get("approved") is not True:
        feedback = decision.get("feedback") if isinstance(decision, dict) else None
        deny_message = AIMessage(
            content=f"Push denied. Feedback: {feedback or 'No feedback provided'}",
            additional_kwargs={"action_category": "git_push"},
        )
        return {
            **state,
            "messages": [*state.get("messages", []), deny_message],
            "status": "denied",
            "result": {"error": "Push denied."},
        }

    # Never replay a failed or ambiguous operation, or discard its worktree.
    try:
        from ..config import get_settings as _get_worker_settings
        from ..tools.git_tool import GitTool

        settings = _get_worker_settings()
        git_tool = GitTool()
        identity = (settings.git_author_name, settings.git_author_email)
        if (
            git_tool.prepare_publication(
                worktree_path, branch, identity, approved=decision["approved"]
            )
            is not True
        ):
            return _failed(
                state, "Dedicated worker Git integration unavailable. Worktree retained."
            )
        commit_msg = f"selva: {state.get('description', 'agent changes')[:200]}"
        commit_result = _run_async(
            git_tool.commit(
                worktree_path,
                commit_msg,
                identity=identity,
            )
        )
        if not _succeeded(commit_result):
            return _failed(state, "Git commit failed.")
        push_result = _run_async(git_tool.push(worktree_path, branch))
        if not _succeeded(push_result):
            return _failed(state, "Git push not confirmed.")
    except Exception:
        return _failed(state, "Git operation not confirmed.")

    # A PR is best effort and is not part of the push acknowledgement.
    retained: str | None = worktree_path
    if _create_pr_after_push(git_tool, worktree_path, branch, state):
        try:
            if _succeeded(_run_async(git_tool.cleanup_worktree(worktree_path))):
                retained = None
        except Exception:
            logger.warning("Worktree cleanup not confirmed.")
    push_message = AIMessage(
        content=f"Push approved and acknowledged for branch '{branch}'.",
        additional_kwargs={"action_category": "git_push"},
    )
    return {
        **state,
        "messages": [*state.get("messages", []), push_message],
        "status": "pushed",
        "worktree_path": retained,
        "result": {
            "coding": {
                "test_source": "pytest",
                "test_exit": 0,
                "tests_passed": True,
                "approved": True,
                "commit_exit": commit_result.return_code,
                "push_exit": push_result.return_code,
                "pushed": True,
            },
        },
    }


def _create_pr_after_push(
    git_tool,  # noqa: ANN001
    worktree_path: str,
    branch: str,
    state: CodingState,
) -> bool:
    """Create a GitHub PR after a successful push (fire-and-forget).

    Failures are logged but never raised — PR creation is best-effort.
    """
    try:
        description = state.get("description", "Agent changes")
        code_changes = state.get("code_changes", [])
        file_count = sum(len(c.get("files_modified", [])) for c in code_changes)
        title = f"selva: {description[:60]}"
        body = (
            f"## Selva Agent PR\n\n"
            f"**Task**: {state.get('task_id', 'unknown')}\n"
            f"**Description**: {description}\n"
            f"**Files changed**: {file_count}\n"
        )
        pr_result = _run_async(
            git_tool.create_pr(
                worktree_path,
                branch,
                title,
                body,
            )
        )
        if _succeeded(pr_result):
            return True
    except Exception:
        logger.warning("PR creation raised after push.")
    logger.warning("PR creation not confirmed. Keeping worktree for review.")
    return False


# -- Conditional edge routing -------------------------------------------------


def _route_after_implement(state: CodingState) -> str:
    """Stop on a missing implementation or denied write."""
    if state.get("status") != "implementing":
        return END
    return "test"


def _route_after_test(state: CodingState) -> str:
    """Decide whether to proceed to review or loop back to implement."""
    if state.get("status") != "testing":
        return END
    if _verified_tests(state):
        return "ui_audit"
    results = state.get("test_results") or {}
    if (
        results.get("source") == "pytest"
        and results.get("return_code") == 1
        and results.get("passed") is False
        and results.get("timed_out") is False
        and results.get("iteration") == state.get("iteration")
        and state.get("iteration", 0) < 3
    ):
        return "implement"
    return END


def _route_after_ui_audit(state: CodingState) -> str:
    """Detector findings loop back to implement once; otherwise review."""
    return route_after_ui_audit(dict(state))


def _route_after_review(state: CodingState) -> str:
    """A blocked UI/UX gate ends the graph; otherwise the push gate."""
    if state.get("status") == "blocked":
        return END
    return "push_gate"


# -- Graph construction -------------------------------------------------------


def build_coding_graph() -> StateGraph:
    """Construct and compile the coding workflow state graph.

    Flow::

        plan -> implement -> test -> (pass?) -> ui_audit -> review -> push_gate -> END
                   ^                   |            |              |
                   +--- (fail) --------+            |              +-> END (UI gate
                   +--- (impeccable findings, once) +                   blocked)

    Unavailable or exhausted tests stop at END without seeking push approval.
    ``ui_audit`` is a no-op unless the task is UI/UX or changed UI files.
    """
    graph = StateGraph(CodingState)

    graph.add_node("plan", plan)
    graph.add_node("implement", implement)
    graph.add_node("test", test)
    graph.add_node("ui_audit", ui_audit)
    graph.add_node("review", review)
    graph.add_node("push_gate", push_gate)

    graph.set_entry_point("plan")
    graph.add_edge("plan", "implement")
    graph.add_conditional_edges(
        "implement",
        _route_after_implement,
        {"test": "test", END: END},
    )
    graph.add_conditional_edges(
        "test",
        _route_after_test,
        {"ui_audit": "ui_audit", "implement": "implement", END: END},
    )
    graph.add_conditional_edges(
        "ui_audit",
        _route_after_ui_audit,
        {"review": "review", "implement": "implement"},
    )
    graph.add_conditional_edges(
        "review",
        _route_after_review,
        {"push_gate": "push_gate", END: END},
    )
    graph.add_edge("push_gate", END)

    return graph
