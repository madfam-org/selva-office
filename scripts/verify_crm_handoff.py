"""Offline CRM refusal check for a separately reviewed Nexus API image.

Run in /app with /app/.venv/bin/python -I -B - and the script on stdin.
The launcher selects a single source profile and verifies the image digest.
It also owns filesystem isolation and network denial.
Exercise pinned image sources without starting Nexus, Redis or any worker.
"""

import asyncio
import hashlib
import json
import logging
import os
import signal
import sys
import warnings
from importlib.abc import SourceLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType, SimpleNamespace

# The default covers #456 plus #459 and the integrated #454 through #459.
# The receipt profile also requires the reviewed API changes in #464, #465
# and #467. The two extra source checks never execute a scheduling path.
INTEGRATED_MAIN = "131a03fec40d42a785683e0cc6ca2d97b68d4603b3cde3458f03cc98d56f2759"
PINS = {
    "main": "cbc8b92f56b928339d870fc1abb396ff52911c0be5da6ff70df859d9d2662cb6",
    "routers.campaigns": "ad3e9f33f0a91ac04e5aa676e95bfa2759ada304cff5e90ba9fcfc8d87b132c0",
    "schemas.tulana_campaign": "62d3876b57ba091eea56e43353f205e03d9826f0a8535097f29841996ba01458",
    "services.tulana_campaign": "2b763f902290154a77e9ffff16949f727da8a937902ee9aa26674cb699926683",
    "idempotency": "de025922cd4d63dfd9add8e9c6f8e93dc8a6fbd1b7d6031778a6c39410412799",
    "routers.scheduled_actions": "6424422d7cec2e5854d3283f9784a5ecbf8ce1d13e347373eb4b47b3776143ab",
}
RECEIPT_PINS = {
    **PINS,
    "main": INTEGRATED_MAIN,
    "routers.campaigns": "73b3d24172a71570ed9d45a49acc087b388958d6a07e94b735b340f9546ffbf2",
    "schemas.tulana_campaign": "d8bf5cd454e318a53c66ae301c27b9e09e4f907b9a9b0fa6755da94ebdec2ab8",
    "campaign_receipts": "6f51f6c95e2b1ea66d7ec17f4ec432413174f2beae30cc97e50a668d12756872",
    "routers.scheduled_actions": "b497488fbad0d4d586fb46a6f55c06bf18f47ab7e715f7e4ac7982122eecdb61",
}
PROFILE = ["--profile", "campaign-receipts"]
PATH = "/api/v1/campaigns/crm-handoff"
REFUSAL = {
    "detail": [
        {
            "loc": ["body"],
            "type": "crm_handoff_unavailable",
            "msg": (
                "Campaign handoff is unavailable. It requires an explicit recipient "
                "and an assigned tenant agent. Nothing was queued or imported."
            ),
        }
    ]
}
RECEIPT = {
    "handoff_id": "fixture-prior",
    "task_id": "fixture-task",
    "status": "queued",
    "message": "Synthetic prior receipt",
}


def require(value):
    if not value:
        raise RuntimeError("check failed")


def check_profile(digests, *, with_receipts):
    # Compare complete profiles. Approval for individual files from different
    # reviews cannot establish that this combination was reviewed.
    if with_receipts:
        require(digests == RECEIPT_PINS)
    else:
        require(digests in (PINS, {**PINS, "main": INTEGRATED_MAIN}))


def sources(*, with_receipts):
    root = Path("apps/nexus-api/nexus_api")
    result = {}
    for name in RECEIPT_PINS:
        path = root / (name.replace(".", "/") + ".py")
        if name == "campaign_receipts" and not with_receipts:
            # Even a dangling helper would be unexpected on the older trees.
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            raise RuntimeError("unexpected receipt module")
        require(path.is_file() and path.resolve() == Path.cwd() / path)
        result[name] = path.read_bytes()
    check_profile(
        {k: hashlib.sha256(data).hexdigest() for k, data in result.items()},
        with_receipts=with_receipts,
    )
    require(result["main"].count(b'app.include_router(campaigns.router, prefix="/api/v1")') == 1)
    return result


blocked = False


def forbidden(*args, **kwargs):
    global blocked
    blocked = True
    raise RuntimeError("unexpected side effect")


def deny_io(event, args):
    if event == "open" and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
        forbidden()
    if event in {
        "socket.connect",
        "socket.bind",
        "socket.getaddrinfo",
        "socket.sendto",
        "sqlite3.connect",
        "subprocess.Popen",
        "os.system",
        "os.remove",
        "os.rename",
        "os.mkdir",
        "os.rmdir",
        "os.truncate",
    }:
        forbidden()


def make_app(verified, reads):
    from fastapi import FastAPI
    from pydantic import BaseModel

    # Never resolve the application package, its startup code or a .pyc.
    # Only execute the four CRM modules. The entry point, scheduling router
    # and receipt helper are checked as bytes only.
    def install(name, **bindings):
        module = ModuleType(name)
        vars(module).update(bindings)
        sys.modules[name] = module
        return module

    class VerifiedSource(SourceLoader):
        def get_filename(self, fullname):
            return fullname.removeprefix("probe.") + ".py"

        def get_data(self, path):
            return verified[path.removesuffix(".py")]

    def load(name):
        loader = VerifiedSource()
        module = module_from_spec(spec_from_loader("probe." + name, loader))
        sys.modules[module.__name__] = module
        loader.exec_module(module)
        return module

    async def member():
        return {"org_id": "fixture"}

    async def tenant():
        return SimpleNamespace(org_id="fixture")

    class ReadOnlyCache:
        async def execute_with_retry(self, operation, key, *args, **kwargs):
            if operation != "get" or args or kwargs:
                forbidden()
            reads.append(key)
            if key.endswith(":prior"):
                return json.dumps(RECEIPT)
            if key.endswith(":partial"):
                return json.dumps({k: v for k, v in RECEIPT.items() if k != "status"})
            return None

    install("selva_redis_pool", get_redis_pool=lambda **kw: ReadOnlyCache())
    install(
        "probe.auth",
        get_current_user=member,
        require_non_guest=member,
        require_org_caller=forbidden,
    )
    install("probe.tenant", TenantContext=SimpleNamespace, get_tenant=tenant)
    install("probe.config", get_settings=lambda: SimpleNamespace(redis_url="fixture"))
    install("probe.database", get_db=forbidden)
    install("probe.models", SwarmTask=forbidden, SwarmTaskOutbox=forbidden)
    install(
        "probe.schemas.campaign_copy", CampaignCopyRequest=BaseModel, CampaignCopyResponse=BaseModel
    )
    install(
        "probe.schemas.scheduled_actions",
        CampaignSocialScheduleRequest=BaseModel,
        ScheduledActionBatchResponse=BaseModel,
    )
    install("probe.services.campaign_copy", generate_campaign_copy=forbidden)
    install("probe.services.scheduled_actions", enqueue_campaign_social_schedule=forbidden)
    install("probe.services.tulana_feedback", push_tulana_buyer_signal=forbidden)
    load("idempotency").IdempotencyContext.save = forbidden
    if "campaign_receipts" in verified:
        # The scheduling and feedback handlers share this router. The CRM
        # request must never try to use their separate receipt protocol.
        install(
            "probe.campaign_receipts", CampaignReceipt=forbidden, get_campaign_receipt=forbidden
        )
    load("schemas.tulana_campaign")
    validation = load("services.tulana_campaign")
    validation.import_tulana_packs = forbidden
    campaigns = load("routers.campaigns")
    app = FastAPI(openapi_url=None)
    app.include_router(campaigns.router, prefix="/api/v1")
    return app, campaigns, validation


async def check(*, with_receipts):
    reads = []
    app, campaigns, validation = make_app(sources(with_receipts=with_receipts), reads)
    body = {
        "sku_key": "fixture",
        "audience": "sample",
        "draft_variants": ["sample"],
        "tulana_pack": {
            "sku_key": "fixture",
            "audience": "sample",
            "ga_readiness": "ready",
            "proof_points": [{"label": "sample", "source": "fixture"}],
            "do_not_claim": ["no outcome claims"],
            "policy_state": "approved",
            "last_verified_at": "2026-01-01T00:00:00Z",
        },
    }
    request = campaigns.CrmCampaignHandoffRequest.model_validate(body)
    require(validation.validate_pack(request.tulana_pack, allow_blocked=False).accepted)

    async def expect(payload, key, code, expected):
        reads.clear()
        headers = [(b"content-type", b"application/json")]
        if key:
            headers.append((b"idempotency-key", key.encode()))
        scope = {
            "type": "http",
            "method": "POST",
            "path": PATH,
            "scheme": "https",
            "query_string": b"",
            "headers": headers,
            "http_version": "1.1",
        }
        events = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(payload).encode()}

        async def capture(event):
            events.append(event)

        await app(scope, receive, capture)
        require(scope.get("endpoint") is campaigns.crm_campaign_handoff)
        require(reads == ([f"selva:idem:fixture:POST:{PATH}:{key}"] if key else []))
        start, response = events
        require(start["type"] == "http.response.start" and start["status"] == code)
        require(response["type"] == "http.response.body" and not response.get("more_body"))
        require(json.loads(response["body"]) == expected and not blocked)

    await expect(body, None, 422, REFUSAL)
    await expect(body, "fresh", 422, REFUSAL)
    await expect(body, "partial", 422, REFUSAL)
    invalid = dict(body, tulana_pack=dict(body["tulana_pack"], do_not_claim=[]))
    # The invalid-pack branch uses Starlette's older 422 constant.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="'HTTP_422_UNPROCESSABLE_ENTITY' is deprecated",
            module="fastapi.routing",
        )
        await expect(
            invalid,
            None,
            422,
            {
                "detail": {
                    "message": "Invalid Tulana pack",
                    "errors": ["do_not_claim guardrails are required (non-empty list)"],
                }
            },
        )
    await expect(body, "prior", 201, RECEIPT)


if __name__ == "__main__":
    try:
        require(sys.version_info[:2] == (3, 12) and sys.flags.isolated and sys.dont_write_bytecode)
        require(sys.argv in (["-"], ["-", *PROFILE]))
        with_receipts = sys.argv[1:] == PROFILE
        signal.alarm(30)
        logging.disable(logging.CRITICAL)
        sys.addaudithook(deny_io)
        asyncio.run(check(with_receipts=with_receipts))
        require(not blocked)
    except BaseException:
        print("SELVA_CRM_HANDOFF_OFFLINE_V1_FAILED", file=sys.stderr)
        raise SystemExit(1) from None
    if with_receipts:
        print("SELVA_CRM_HANDOFF_CAMPAIGN_RECEIPTS_V1_OK")
    else:
        print("SELVA_CRM_HANDOFF_OFFLINE_V1_OK")
