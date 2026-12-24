from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env_value(manifest: str, name: str) -> str | None:
    match = re.search(rf"- name: {name}\n\s+value: (\S+)\n", manifest)
    return match.group(1) if match else None


def _registered_client() -> tuple[str, str]:
    manifest = (ROOT / "infra/janua/selva-office.oauth-client.yaml").read_text()
    live = re.search(r"^# Live production client_id: (\S+)", manifest, re.MULTILINE)
    assert live, "oauth-client manifest must name the live Janua client_id"
    return live.group(1), manifest


def test_admin_requests_the_janua_client_that_is_registered() -> None:
    admin = (ROOT / "infra/k8s/production/admin.yaml").read_text()
    live, client = _registered_client()

    assert _env_value(admin, "JANUA_CLIENT_ID") == live
    assert "- https://admin.selva.town/api/auth/callback\n" in client


def test_office_requests_the_janua_client_that_is_registered() -> None:
    live, client = _registered_client()
    office = (ROOT / "infra/k8s/production/office-ui.yaml").read_text()
    dockerfile = (ROOT / "infra/docker/Dockerfile.office-ui").read_text()
    deploy = (ROOT / ".github/workflows/deploy.yml").read_text()

    # `next build` inlines the value, so the build argument is the one that counts.
    assert re.findall(r"NEXT_PUBLIC_JANUA_CLIENT_ID=(.+)", deploy) == [live]
    assert re.findall(r"^ARG NEXT_PUBLIC_JANUA_CLIENT_ID=(.+)", dockerfile, re.M) == [live]
    assert _env_value(office, "NEXT_PUBLIC_JANUA_CLIENT_ID") == live
    assert "- https://app.selva.town/api/auth/callback/janua\n" in client


def test_the_office_checks_the_audience_janua_and_nexus_api_use() -> None:
    _, client = _registered_client()
    configmap = (ROOT / "infra/k8s/production/configmap.yaml").read_text()
    verify = (ROOT / "apps/office-ui/src/lib/verify-session.ts").read_text()

    default = re.search(r"process\.env\.JANUA_AUDIENCE \|\| '([^']+)'", verify)
    assert default
    assert f"\n  audience: {default.group(1)}\n" in client
    assert f'JANUA_CLIENT_ID: "{default.group(1)}"' in configmap


def test_nexus_api_keeps_selva_office_as_token_audience() -> None:
    configmap = (ROOT / "infra/k8s/production/configmap.yaml").read_text()

    assert 'JANUA_CLIENT_ID: "selva-office"' in configmap


def test_staging_admin_does_not_inherit_the_production_client() -> None:
    patch = (ROOT / "infra/k8s/overlays/staging/patch-admin.yaml").read_text()

    assert _env_value(patch, "JANUA_CLIENT_ID") == "selva-office-staging"
