"""One-shot, tenant-scoped parent start and child completion checks.

Only read requests may repeat. On an uncertain write, stop and let an operator
reconcile the parent and its children. Never infer success from HTTP acceptance.
"""

from __future__ import annotations

import asyncio
import math
import os
import time
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx

from selva_workflows.evidence import has_execution_evidence

from .auth import get_worker_auth_headers

POLL_DELAY = 2.0
MAX_POLLS = 60
_PARENT_KINDS = ("project", "puppeteer")
_CHILD_KINDS = ("coding", "research")
_PENDING = ("pending", "queued", "running")


class ChildUnconfirmedError(Exception):
    """No safe way to continue. Never include private API or model text."""


class ChildInFlightError(ChildUnconfirmedError):
    """Publication or execution is in flight. Leave the stream entry pending."""


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _task_id(value: object) -> str:
    if not isinstance(value, str) or not value or str(UUID(value)) != value:
        raise ChildUnconfirmedError
    return value


def valid_plan(items: object, limit: int) -> bool:
    """Validate every slot before starting the first one."""
    if not isinstance(items, list) or not 1 <= len(items) <= limit:
        return False
    for item in items:
        if not isinstance(item, dict) or item.get("graph_type") not in _CHILD_KINDS:
            return False
        description = item.get("description")
        skills = item.get("required_skills", [])
        if not isinstance(description, str) or not description.strip() or len(description) > 2000:
            return False
        if not isinstance(skills, list) or not all(_text(skill) for skill in skills):
            return False
    return True


def _client(org_id: object) -> httpx.AsyncClient:
    from .config import get_settings

    url = os.environ.get("NEXUS_API_URL", "").rstrip("/")
    token = get_settings().worker_api_token
    if (
        not isinstance(org_id, str)
        or org_id != org_id.strip()
        or org_id in ("", "platform", "default", "a2a-external")
        or not url.startswith(("https://", "http://"))
        or not token.strip()
        or token.strip() == "dev-bypass"
    ):
        raise ChildUnconfirmedError
    return httpx.AsyncClient(
        base_url=f"{url}/api/v1/swarms/",
        headers=get_worker_auth_headers(org_id=org_id),
        timeout=10,
        follow_redirects=False,
    )


def _read(response: httpx.Response, expected: tuple[int, ...] = (200,)) -> dict[str, Any]:
    if response.status_code not in expected:
        raise ChildUnconfirmedError
    data = response.json()
    if not isinstance(data, dict):
        raise ChildUnconfirmedError
    return data


def _check_parent(data: dict[str, Any], task_id: str, graph: str, status: str) -> None:
    if (
        graph not in _PARENT_KINDS
        or data.get("id") != task_id
        or data.get("graph_type") != graph
        or data.get("status") != status
        or data.get("completed_at") is not None
    ):
        raise ChildUnconfirmedError


async def _visible(client: httpx.AsyncClient, path: str) -> dict[str, Any]:
    # Enqueue can publish just before commit. Retry visibility only.
    for attempt in range(3):
        response = await client.get(path)
        if response.status_code != 404 or attempt == 2:
            return _read(response)
        await asyncio.sleep(min(POLL_DELAY, 0.25))
    raise ChildUnconfirmedError


async def claim_parent(task_id: str, org_id: object, graph: str) -> bool:
    """Require the API to commit the queued → running transition exactly once."""
    try:
        path = f"tasks/{_task_id(task_id)}"
        async with asyncio.timeout(20), _client(org_id) as client:
            _check_parent(await _visible(client, path), task_id, graph, "queued")
            claimed = await client.patch(path, json={"action": "start_once", "graph_type": graph})
            _check_parent(_read(claimed), task_id, graph, "running")
            return True
    except (ChildUnconfirmedError, httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError):
        return False


def _slot(row: dict[str, Any]) -> object:
    payload = row.get("payload")
    envelope = payload.get("_selva_envelope") if isinstance(payload, dict) else None
    return envelope.get("idempotency_key") if isinstance(envelope, dict) else None


def _check_child(
    row: dict[str, Any], parent: str, plan: dict[str, Any], key: str, *, failed: bool = False
) -> str:
    job_id = _task_id(row.get("id"))
    if (
        job_id == parent
        or row.get("parent_task_id") != parent
        or row.get("graph_type") != plan["graph_type"]
        or row.get("description") != plan["description"]
        or row.get("creator_id") != "service:worker"
        or _slot(row) != key
        or row.get("status") not in (("failed",) if failed else (*_PENDING, "completed"))
        or (row.get("status") in _PENDING and row.get("completed_at") is not None)
    ):
        raise ChildUnconfirmedError
    return job_id


def _check_stamp(row: dict[str, Any]) -> None:
    stamp = row.get("completed_at")
    if not isinstance(stamp, str) or datetime.fromisoformat(stamp).tzinfo is None:
        raise ChildUnconfirmedError


async def finish_parent(
    task_id: str, org_id: object, graph: str, status: str, result: dict, **details: Any
) -> None:
    """Announce a parent outcome only after verifying the committed record."""
    if graph not in _PARENT_KINDS or status not in ("completed", "failed"):
        raise ChildUnconfirmedError
    path = f"tasks/{_task_id(task_id)}"
    try:
        async with asyncio.timeout(25), _client(org_id) as client:
            # One write only. A lost response can still have committed.
            response = None
            with suppress(httpx.HTTPError):
                response = await client.patch(
                    path, json={"status": status, "result": result, **details}
                )
            row = _read(await client.get(path))
            payload = row.get("payload")
            if (
                (response is not None and response.status_code != 200)
                or row.get("id") != task_id
                or row.get("graph_type") != graph
                or row.get("status") != status
                or not isinstance(payload, dict)
                or payload.get("result") != result
            ):
                raise ChildUnconfirmedError
            _check_stamp(row)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError):
        raise ChildUnconfirmedError from None


def _completed(row: dict[str, Any]) -> dict[str, Any]:
    _check_stamp(row)
    payload = row.get("payload")
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict) or not has_execution_evidence(row["graph_type"], result):
        raise ChildUnconfirmedError
    return result


@dataclass
class ChildDelivery:
    """One admitted slot. A reclaimed message can only read its existing result."""

    task_id: str
    org_id: str
    key: str
    parent: str
    plan: dict[str, Any]
    attempted: bool = False

    @classmethod
    def parse(cls, data: object) -> ChildDelivery | None:
        # External task metadata is arbitrary and cannot denote a child.
        if not isinstance(data, dict) or data.get("org_id") == "a2a-external":
            return None
        key = data.get("idempotency_key")
        recorded = _slot(data)
        if not any(isinstance(k, str) and k.startswith("selva-child:") for k in (key, recorded)):
            return None
        try:
            plan = {"graph_type": data.get("graph_type"), "description": data.get("description")}
            if not isinstance(key, str) or key != recorded or not valid_plan([plan], 1):
                raise ChildUnconfirmedError
            _, parent, index = key.split(":")
            if index not in {"0", "1", "2", "3", "4", "5", "6"}:
                raise ChildUnconfirmedError
            return cls(
                _task_id(data.get("task_id")), data.get("org_id", ""), key, _task_id(parent), plan
            )
        except ValueError:
            raise ChildUnconfirmedError from None

    def verify(self, row: dict[str, Any], *, failed: bool = False) -> None:
        if _check_child(row, self.parent, self.plan, self.key, failed=failed) != self.task_id:
            raise ChildUnconfirmedError

    async def claim(self, *, recovered: bool = False) -> bool:
        """Read-only reconciliation on recovery. Never retry an uncertain start."""
        path = f"tasks/{self.task_id}"
        waiting_for_queue = False
        try:
            async with asyncio.timeout(20), _client(self.org_id) as client:
                row = await _visible(client, path)
                # The outbox can publish before its pending → queued update commits.
                # Wait only for this verified slot, before any attempt to start it.
                for attempt in range(3):
                    if row.get("status") != "pending":
                        break
                    self.verify(row)
                    if recovered or attempt == 2:
                        raise ChildInFlightError
                    waiting_for_queue = True
                    await asyncio.sleep(min(POLL_DELAY, 0.25))
                    row = _read(await client.get(path))
                    waiting_for_queue = False
                if row.get("status") == "failed":
                    self.verify(row, failed=True)
                    _check_stamp(row)
                    if not isinstance(row["payload"].get("result"), dict):
                        raise ChildUnconfirmedError
                    return False
                self.verify(row)
                if row["status"] == "completed":
                    _completed(row)
                    return False
                if recovered and row["status"] == "running":
                    raise ChildInFlightError
                if recovered or row["status"] != "queued":
                    raise ChildUnconfirmedError
                claim = {
                    "action": "start_once",
                    "graph_type": self.plan["graph_type"],
                    "idempotency_key": self.key,
                }
                started = _read(await client.patch(path, json=claim))
                self.verify(started)
                if started["status"] != "running":
                    raise ChildUnconfirmedError
                return True
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError) as exc:
            if waiting_for_queue and isinstance(exc, (httpx.HTTPError, TimeoutError)):
                raise ChildInFlightError from None
            raise ChildUnconfirmedError from None

    async def finish(self, status: str, result: dict, **details: Any) -> None:
        """One write. Only an independent read of the same receipt proves delivery."""
        if self.attempted or status not in ("completed", "failed"):
            raise ChildUnconfirmedError
        self.attempted = True
        path = f"tasks/{self.task_id}"
        try:
            async with asyncio.timeout(25), _client(self.org_id) as client:
                # A lost response can still have committed.
                with suppress(httpx.HTTPError):
                    await client.patch(path, json={"status": status, "result": result, **details})
                row = _read(await client.get(path))
                self.verify(row, failed=status == "failed")
                if row["status"] != status or row["payload"].get("result") != result:
                    raise ChildUnconfirmedError
                if status == "completed":
                    _completed(row)
                else:
                    _check_stamp(row)
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError):
            raise ChildUnconfirmedError from None


async def run_child(
    state: Mapping[str, Any], graph: str, plan: dict[str, Any], index: int
) -> dict[str, Any]:
    """Submit once through ordinary dispatch and read the same child's terminal proof."""
    try:
        parent = _task_id(state.get("task_id"))
        deadline = state.get("child_deadline")
        if (
            state.get("children_claimed") is not True
            or not isinstance(deadline, float)
            or not math.isfinite(deadline)
            or deadline <= time.monotonic()
            or not valid_plan([plan], 1)
            or graph not in _PARENT_KINDS
            or not 0 <= index < (7 if graph == "project" else 5)
        ):
            raise ChildUnconfirmedError
        async with (
            asyncio.timeout(deadline - time.monotonic()),
            _client(state.get("org_id")) as client,
        ):
            current = _read(await client.get(f"tasks/{parent}"))
            _check_parent(current, parent, graph, "running")
            if deadline <= time.monotonic():
                raise ChildUnconfirmedError
            key = f"selva-child:{parent}:{index}"
            submitted = await client.post(
                "dispatch",
                headers={"Idempotency-Key": key},
                json={
                    "parent_task_id": parent,
                    "graph_type": plan["graph_type"],
                    "description": plan["description"],
                    "required_skills": plan.get("required_skills", []),
                },
            )
            job_id = _check_child(_read(submitted, (200, 201)), parent, plan, key)
            for attempt in range(MAX_POLLS):
                if attempt:
                    await asyncio.sleep(POLL_DELAY)
                row = _read(await client.get(f"tasks/{job_id}"))
                if _check_child(row, parent, plan, key) != job_id:
                    raise ChildUnconfirmedError
                if row["status"] == "completed":
                    return {
                        "task_id": job_id,
                        "index": index,
                        "success": True,
                        "result": _completed(row),
                    }
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError):
        raise ChildUnconfirmedError from None
    raise ChildUnconfirmedError


def confirmed_ids(state: Mapping[str, Any], graph: str) -> list[str]:
    """Check completeness, order and distinctness again at the parent boundary."""
    if state.get("children_claimed") is not True or graph not in _PARENT_KINDS:
        return []
    project = graph == "project"
    plan = state.get("milestones" if project else "subtasks")
    records = state.get("completed_tasks" if project else "subtask_results")
    if (
        not isinstance(plan, list)
        or not valid_plan(plan, 7 if project else 5)
        or not isinstance(records, list)
        or len(records) != len(plan)
    ):
        return []
    ids: list[str] = []
    for i, record in enumerate(records):
        if (
            not isinstance(record, dict)
            or record.get("success") is not True
            or type(record.get("index")) is not int
            or record["index"] != i
            or not isinstance(record.get("result"), dict)
            or not has_execution_evidence(plan[i]["graph_type"], record["result"])
        ):
            return []
        try:
            job = _task_id(record.get("task_id"))
        except (ValueError, ChildUnconfirmedError):
            return []
        if job == state.get("task_id") or job in ids:
            return []
        ids.append(job)
    return ids
