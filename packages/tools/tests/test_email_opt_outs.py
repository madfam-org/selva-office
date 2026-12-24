"""A person who opted out is never sent marketing email.

The first class runs the whole tool with only the network replaced, so it shows
what leaves for Resend. Addresses are made up.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from unittest.mock import AsyncMock

import httpx
import pytest

from selva_tools import email_opt_outs
from selva_tools.builtins import marketing_tools
from selva_tools.email_opt_outs import marketing_email_refusal, unsubscribe_url

SECRET = "unsubscribe-secret-for-tests-only"
EMAIL = "persona@example.com"
# madfam-site reads the links and tests the same known answer.
LINK = (
    "https://madfam.io/unsubscribe"
    "?t=cGVyc29uYUBleGFtcGxlLmNvbQ.pPO8TChH4UiljeC0nvtQW54lQmHjGiqRtPmIG_278EI"
)

Reply = Callable[[httpx.Request], httpx.Response]


def consent(status: str | None = None, suppressed: bool = False) -> Reply:
    return lambda _: httpx.Response(200, json={"consent_status": status, "suppressed": suppressed})


def unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"no route for {EMAIL}", request=request)


ALLOWED = [
    pytest.param(consent(None), id="no record"),
    pytest.param(consent("granted"), id="consent granted"),
]
REFUSED = [
    pytest.param(consent(None, suppressed=True), "opted out", id="opted out"),
    pytest.param(consent("granted", suppressed=True), "opted out", id="opted out after consent"),
    pytest.param(consent("revoked"), "withdrew", id="consent withdrawn"),
    pytest.param(consent("pending_double_opt_in"), "not confirmed", id="sign-up not confirmed"),
    pytest.param(consent("something_new"), "could not be checked", id="unknown status"),
    pytest.param(unreachable, "could not be checked", id="unreachable"),
    pytest.param(lambda _: httpx.Response(503), "could not be checked", id="503"),
    pytest.param(lambda _: httpx.Response(401), "could not be checked", id="401"),
    pytest.param(lambda _: httpx.Response(200, text="<html>"), "could not be checked", id="a page"),
    pytest.param(lambda _: httpx.Response(200, json=[]), "could not be checked", id="a list"),
    pytest.param(lambda _: httpx.Response(200, json={}), "could not be checked", id="empty"),
    pytest.param(
        lambda _: httpx.Response(200, json={"suppressed": False}),
        "could not be checked",
        id="no status",
    ),
]


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> dict:
    """PhyndCRM answers with ``reply``; every request is kept by host."""
    state: dict = {"reply": consent(), "crm": [], "resend": []}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.resend.com":
            state["resend"].append(request)
            return httpx.Response(200, json={"id": "email-1"})
        assert request.url.host == "crm.test"
        state["crm"].append(request)
        return state["reply"](request)

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    monkeypatch.setenv("PHYND_CRM_URL", "http://crm.test/")
    monkeypatch.setenv("PHYND_CONSENT_EVENTS_SECRET", SECRET)
    monkeypatch.setenv("RESEND_API_KEY", "rk-test")
    monkeypatch.setattr(
        marketing_tools, "_fetch_voice_mode", AsyncMock(return_value="dyad_selva_plus_user")
    )
    monkeypatch.setattr(
        marketing_tools,
        "_fetch_tenant_identity",
        AsyncMock(return_value={"user_email": "a@example.com", "user_name": "A", "org_name": "M"}),
    )
    return state


async def send(to_email: str = EMAIL):  # noqa: ANN201
    return await marketing_tools.SendMarketingEmailTool().execute(
        to_email=to_email, subject="Hola", body_html="<p>Hola</p>", org_id="org-1"
    )


@pytest.mark.asyncio
class TestNothingLeavesWithoutTheCheck:
    @pytest.mark.parametrize(("reply", "reason"), REFUSED)
    async def test_refused(self, network: dict, reply: Reply, reason: str) -> None:
        network["reply"] = reply
        result = await send()
        assert result.success is False
        assert reason in (result.error or "")
        assert network["crm"]
        assert network["resend"] == []

    @pytest.mark.parametrize("reply", ALLOWED)
    async def test_allowed(self, network: dict, reply: Reply) -> None:
        network["reply"] = reply
        result = await send()
        assert result.success is True, result.error
        assert len(network["resend"]) == 1

    @pytest.mark.parametrize("name", ["PHYND_CRM_URL", "PHYND_CONSENT_EVENTS_SECRET"])
    async def test_refused_while_unconfigured(
        self, network: dict, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> None:
        monkeypatch.setenv(name, " ")
        result = await send()
        assert result.success is False
        assert network["resend"] == []

    @pytest.mark.parametrize("to", ["Persona<persona@example.com>", "<persona@example.com>"])
    async def test_only_a_bare_address_which_the_list_can_match(
        self, network: dict, to: str
    ) -> None:
        result = await send(to)
        assert result.success is False
        assert "Invalid email" in (result.error or "")
        assert network["resend"] == []


@pytest.mark.asyncio
class TestTheQuestionAsked:
    async def test_signed_for_the_tenant_madfam_io_writes_to(self, network: dict) -> None:
        assert await marketing_email_refusal(" Persona@Example.com ") is None
        (request,) = network["crm"]
        assert str(request.url) == "http://crm.test/api/v1/consent/check"
        assert json.loads(request.content) == {"identifier": EMAIL, "channel": "email"}
        expected = hmac.new(SECRET.encode(), request.content, hashlib.sha256).hexdigest()
        assert request.headers["x-webhook-signature"] == expected
        assert request.headers["x-forwarded-host"] == "crm.madfam.io"

    async def test_one_more_try_after_a_passing_failure(self, network: dict) -> None:
        replies = iter([lambda _: httpx.Response(503), consent()])
        network["reply"] = lambda request: next(replies)(request)
        assert await marketing_email_refusal(EMAIL) is None
        assert len(network["crm"]) == 2

    async def test_the_address_is_not_logged(
        self, network: dict, caplog: pytest.LogCaptureFixture
    ) -> None:
        network["reply"] = unreachable
        assert await marketing_email_refusal(EMAIL)
        ours = [r.getMessage() for r in caplog.records if r.name == email_opt_outs.__name__]
        assert ours
        assert "persona" not in " ".join(ours)


class TestUnsubscribeUrl:
    def test_matches_the_answer_madfam_site_tests(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PHYND_CONSENT_EVENTS_SECRET", SECRET)
        assert unsubscribe_url(EMAIL) == LINK
        assert unsubscribe_url(" Persona@Example.com ") == LINK

    def test_is_the_bare_page_without_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PHYND_CONSENT_EVENTS_SECRET", raising=False)
        assert unsubscribe_url(EMAIL) == "https://madfam.io/unsubscribe"
