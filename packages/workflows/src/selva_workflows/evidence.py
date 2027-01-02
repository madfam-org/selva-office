"""Execution receipts shared by child workers and the parent status API."""

from typing import Any


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def has_execution_evidence(graph: str, result: dict[str, Any]) -> bool:
    if result.get("error") or result.get("llm_errors") or result.get("simulated"):
        return False
    if graph == "research":
        sources = result.get("sources")
        return (
            result.get("research_evidence")
            == {"search": "web", "synthesis": "llm", "report": "llm"}
            and _text(result.get("executive_summary"))
            and _text(result.get("detailed_findings"))
            and isinstance(sources, list)
            and bool(sources)
            and type(result.get("source_count")) is int
            and result["source_count"] == len(sources)
            and all(
                isinstance(s, dict) and _text(s.get("url")) and _text(s.get("title"))
                for s in sources
            )
        )
    code = result.get("coding")
    return (
        graph == "coding"
        and isinstance(code, dict)
        and code.get("test_source") == "pytest"
        and all(code.get(flag) is True for flag in ("tests_passed", "approved", "pushed"))
        and all(
            type(code.get(key)) is int and code[key] == 0
            for key in ("test_exit", "commit_exit", "push_exit")
        )
    )
