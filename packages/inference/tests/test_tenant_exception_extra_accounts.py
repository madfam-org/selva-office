"""A task exception may name a tenant's own extra Anthropic account.

A client that contracts its own Anthropic API organization gets its key into
Selva as an extra account (``anthropic-<suffix>``, see
``madfam_inference.credentials``). These tests pin down how a tenant's task
exception may route to it, and only to it:

- the policy book lists such accounts by name in ``extra_provider_accounts``
  — an explicit allow-list, never a pattern — and an exception may name only
  a listed one; an unlisted extra account is refused at load exactly like an
  unknown provider (the floor stays);
- malformed allow-list entries are dropped loudly, and a malformed block
  accepts nothing;
- without the allow-list (and when validated without context) behaviour is
  exactly as before;
- at routing time an extra account named by an exception is used only when
  it is registered (its key is mounted); absent key ⇒ no provider ⇒ error,
  never a wider chain. The grant guard still applies to it (covered by
  ``test_multi_credential.py``).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from madfam_inference.base import InferenceProvider, UsageCallback
from madfam_inference.router import ModelRouter
from madfam_inference.tenant_policy import (
    EXTRA_ACCOUNTS_CONTEXT_KEY,
    TaskException,
    TenantPolicyBook,
    load_tenant_policies,
)
from madfam_inference.types import (
    InferenceRequest,
    InferenceResponse,
    RoutingPolicy,
    Sensitivity,
)

TENANT = "00000000-0000-4000-8000-0000000000aa"  # synthetic org id
TASK = "family-feedback"
ACCOUNT = "anthropic-tenant-e6cb"
MODEL = "claude-sonnet-5-5"


def _exception(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "sensitivity_floor": "internal",
        "allowed_providers": [ACCOUNT],
        "requires_header": "X-Pseudonymized: true",
        "models": {ACCOUNT: MODEL},
        "authorized_on": "2026-12-11",
    }
    fields.update(overrides)
    return fields


_ABSENT = object()


def _write(tmp_path: Path, exception: dict[str, Any], extra: Any = _ABSENT) -> Path:
    book: dict[str, Any] = {
        "tenants": {
            TENANT: {
                "sensitivity_floor": "restricted",
                "allowed_task_types": ["summarization", TASK],
                "task_exceptions": {TASK: exception},
            }
        }
    }
    if extra is not _ABSENT:
        book["extra_provider_accounts"] = extra
    path = tmp_path / "tenant-policies.yaml"
    path.write_text(yaml.safe_dump(book))
    load_tenant_policies.cache_clear()
    return path


@pytest.fixture(autouse=True)
def _clear_policy_cache():
    load_tenant_policies.cache_clear()
    yield
    load_tenant_policies.cache_clear()


def _floor(book: TenantPolicyBook):
    policy = book.for_org(TENANT)
    assert policy is not None, "a refused exception must never drop the tenant"
    assert policy.sensitivity_floor is Sensitivity.RESTRICTED
    return policy


# ---------------------------------------------------------------------------
# 1. Schema: the allow-list arrives as validation context
# ---------------------------------------------------------------------------


class TestSchema:
    def test_without_context_an_extra_account_is_refused_as_before(self) -> None:
        with pytest.raises(ValidationError, match="extra_provider_accounts"):
            TaskException.model_validate(_exception())

    def test_with_the_account_listed_it_is_accepted(self) -> None:
        exception = TaskException.model_validate(
            _exception(), context={EXTRA_ACCOUNTS_CONTEXT_KEY: [ACCOUNT]}
        )
        assert exception.allowed_providers == [ACCOUNT]
        assert exception.models == {ACCOUNT: MODEL}

    def test_listing_one_account_does_not_admit_another(self) -> None:
        with pytest.raises(ValidationError):
            TaskException.model_validate(
                _exception(
                    allowed_providers=["anthropic-other"], models={"anthropic-other": MODEL}
                ),
                context={EXTRA_ACCOUNTS_CONTEXT_KEY: [ACCOUNT]},
            )

    def test_built_in_providers_still_pass_with_a_context(self) -> None:
        exception = TaskException.model_validate(
            _exception(
                allowed_providers=[ACCOUNT, "anthropic"],
                models={ACCOUNT: MODEL, "anthropic": MODEL},
            ),
            context={EXTRA_ACCOUNTS_CONTEXT_KEY: [ACCOUNT]},
        )
        assert exception.allowed_providers == [ACCOUNT, "anthropic"]

    def test_unknown_providers_are_still_refused_with_a_context(self) -> None:
        with pytest.raises(ValidationError):
            TaskException.model_validate(
                _exception(allowed_providers=["gemini"], models={"gemini": "x"}),
                context={EXTRA_ACCOUNTS_CONTEXT_KEY: [ACCOUNT]},
            )


# ---------------------------------------------------------------------------
# 2. Loader: explicit allow-list, fail closed, loud
# ---------------------------------------------------------------------------


class TestLoader:
    def test_listed_account_loads_and_is_announced(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = _write(tmp_path, _exception(), extra=[ACCOUNT])
        with caplog.at_level(logging.INFO, logger="madfam_inference.tenant_policy"):
            book = load_tenant_policies(path)
        assert book.extra_provider_accounts == [ACCOUNT]
        policy = _floor(book)
        assert policy.task_exceptions[TASK].allowed_providers == [ACCOUNT]
        messages = [r.getMessage() for r in caplog.records]
        assert any("extra provider accounts" in m and ACCOUNT in m for m in messages)
        assert any("in force" in m and ACCOUNT in m for m in messages)

    def test_absent_allow_list_refuses_the_exception_but_keeps_the_floor(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = _write(tmp_path, _exception())
        with caplog.at_level(logging.ERROR, logger="madfam_inference.tenant_policy"):
            book = load_tenant_policies(path)
        assert book.extra_provider_accounts == []
        assert _floor(book).task_exceptions == {}
        assert any("NOT in force" in r.getMessage() for r in caplog.records)

    def test_an_unlisted_account_is_refused(self, tmp_path: Path) -> None:
        path = _write(tmp_path, _exception(), extra=["anthropic-ops"])
        assert _floor(load_tenant_policies(path)).task_exceptions == {}

    @pytest.mark.parametrize(
        "entry",
        [
            "anthropic-*",  # a pattern is not a name: no wildcard
            "anthropic",  # the built-in provider is not an extra account
            "openai-tenant-e6cb",  # only the anthropic family carries extra accounts
            "Anthropic-Tenant-E6CB",  # names are lowercase
            "anthropic-",  # empty suffix
            "",
            3,
            None,
        ],
    )
    def test_malformed_entries_are_dropped_loudly(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, entry: Any
    ) -> None:
        path = _write(tmp_path, _exception(), extra=[entry])
        with caplog.at_level(logging.ERROR, logger="madfam_inference.tenant_policy"):
            book = load_tenant_policies(path)
        assert book.extra_provider_accounts == []
        assert _floor(book).task_exceptions == {}
        assert any("NOT accepted" in r.getMessage() for r in caplog.records)

    def test_a_wildcard_entry_never_admits_the_account(self, tmp_path: Path) -> None:
        path = _write(tmp_path, _exception(), extra=["anthropic-*", "*"])
        assert _floor(load_tenant_policies(path)).task_exceptions == {}

    @pytest.mark.parametrize("block", [ACCOUNT, {ACCOUNT: True}, 7])
    def test_a_block_that_is_not_a_list_accepts_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, block: Any
    ) -> None:
        path = _write(tmp_path, _exception(), extra=block)
        with caplog.at_level(logging.ERROR, logger="madfam_inference.tenant_policy"):
            book = load_tenant_policies(path)
        assert book.extra_provider_accounts == []
        assert _floor(book).task_exceptions == {}
        assert any("must be a list" in r.getMessage() for r in caplog.records)

    def test_duplicates_collapse(self, tmp_path: Path) -> None:
        path = _write(tmp_path, _exception(), extra=[ACCOUNT, ACCOUNT])
        assert load_tenant_policies(path).extra_provider_accounts == [ACCOUNT]

    def test_shipped_production_file_lists_only_the_tenant_account(self, tmp_path: Path) -> None:
        """The shipped manifest lists the account but no exception names it
        yet: the tenant exception is unchanged until the owner's step."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest = repo_root / "infra" / "k8s" / "production" / "tenant-policies.yaml"
        embedded = yaml.safe_load(manifest.read_text())["data"]["tenant-policies.yaml"]
        path = tmp_path / "tenant-policies.yaml"
        path.write_text(embedded)
        book = load_tenant_policies(path)
        assert book.extra_provider_accounts == [ACCOUNT]
        named = [
            name
            for policy in book.tenants.values()
            for exception in policy.task_exceptions.values()
            for name in exception.allowed_providers
        ]
        assert ACCOUNT not in named


# ---------------------------------------------------------------------------
# 3. Router: the account is used only when registered; never a wider chain
# ---------------------------------------------------------------------------


class _Recorder(InferenceProvider):
    def __init__(self, provider_name: str) -> None:
        self.name = provider_name
        self.calls: list[str | None] = []

    async def complete(self, request: InferenceRequest) -> InferenceResponse:
        self.calls.append(request.policy.model_override)
        return InferenceResponse(content="ok", model="m", provider=self.name)

    async def stream(
        self, request: InferenceRequest, on_usage: UsageCallback | None = None
    ) -> AsyncIterator[str]:
        self.calls.append(request.policy.model_override)
        yield "ok"

    async def list_models(self) -> list[str]:
        return []


def _request() -> InferenceRequest:
    policy = RoutingPolicy(
        sensitivity=Sensitivity.INTERNAL,
        org_id=TENANT,
        task_type=TASK,
        provider_allowlist=[ACCOUNT],
        provider_models={ACCOUNT: MODEL},
    )
    return InferenceRequest(messages=[{"role": "user", "content": "x"}], policy=policy)


class TestRouting:
    def test_a_registered_account_is_the_allowed_set(self) -> None:
        router = ModelRouter(
            providers={ACCOUNT: _Recorder(ACCOUNT), "anthropic": _Recorder("anthropic")},
        )
        assert router.allowed_providers_for(_request()) == [ACCOUNT]

    def test_without_its_key_the_account_is_not_registered_and_nothing_widens(self) -> None:
        anthropic = _Recorder("anthropic")
        router = ModelRouter(
            providers={"anthropic": anthropic},
        )
        assert router.allowed_providers_for(_request()) == []

    async def test_without_its_key_a_call_fails_instead_of_using_another_account(
        self,
    ) -> None:
        anthropic = _Recorder("anthropic")
        router = ModelRouter(
            providers={"anthropic": anthropic},
        )
        with pytest.raises(Exception):  # noqa: B017 - any refusal; never a call
            await router.complete(_request())
        assert anthropic.calls == []
