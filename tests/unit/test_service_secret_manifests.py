"""The secrets services share are mounted where they are used, and rotate together.

A service that calls nexus-api needs the worker token in its manifest, staging
needs its own copy of every secret, and ``rotate-secret.sh`` must restart each
Deployment that reads the key it changes. Nothing else ties the three together.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = ROOT / "infra" / "k8s" / "production"
STAGING = ROOT / "infra" / "k8s" / "overlays" / "staging"
ROTATE_SCRIPT = (ROOT / "scripts" / "rotate-secret.sh").read_text()

Env = dict[str, dict[str, Any]]


def _deployments(folder: Path) -> dict[str, Env]:
    """Each Deployment in the folder, with the env of its containers by name."""
    found: dict[str, Env] = {}
    for path in sorted(folder.glob("*.yaml")):
        for doc in yaml.safe_load_all(path.read_text()):
            if not isinstance(doc, dict) or doc.get("kind") != "Deployment" or "spec" not in doc:
                continue
            containers = doc["spec"]["template"]["spec"]["containers"]
            found[doc["metadata"]["name"]] = {
                entry["name"]: entry for c in containers for entry in c.get("env", [])
            }
    return found


def _secret(entry: dict[str, Any]) -> dict[str, Any]:
    return (entry.get("valueFrom") or {}).get("secretKeyRef") or {}


def _shell_map(name: str) -> dict[str, str]:
    body = re.search(rf"declare -rA {name}=\((.*?)\n\)", ROTATE_SCRIPT, re.S)
    assert body, name
    return dict(re.findall(r'\[([\w-]+)\]="([^"]*)"', body.group(1)))


BASE = _deployments(PRODUCTION)
OVERLAY = _deployments(STAGING)
ROTATED_KEYS = _shell_map("ENV_KEY_FOR_TARGET")


def test_the_office_room_signs_in_with_the_worker_token() -> None:
    token = BASE["colyseus"]["WORKER_API_TOKEN"]
    assert token == BASE["gateway"]["WORKER_API_TOKEN"]
    assert _secret(token) == {"name": "selva-secrets", "key": "WORKER_API_TOKEN"}


@pytest.mark.parametrize("target", sorted(ROTATED_KEYS))
def test_rotation_restarts_every_deployment_that_reads_the_key(target: str) -> None:
    key = ROTATED_KEYS[target]
    readers = {
        name: {e["name"] for e in env.values() if _secret(e).get("key") == key}
        for name, env in BASE.items()
    }
    readers = {name: variables for name, variables in readers.items() if variables}
    assert set(_shell_map("DEPLOYMENTS_FOR_TARGET")[target].split()) == set(readers)
    # The script looks for the new value under the key's own name in each pod.
    assert all(variables == {key} for variables in readers.values()), readers


@pytest.mark.parametrize("name", sorted(OVERLAY))
def test_staging_replaces_every_required_production_secret(name: str) -> None:
    required = {
        variable
        for variable, entry in BASE[name].items()
        if _secret(entry).get("name") == "selva-secrets" and not _secret(entry).get("optional")
    }
    replaced = {
        variable
        for variable, entry in OVERLAY[name].items()
        if _secret(entry).get("name") == "selva-staging-secrets"
    }
    assert required <= replaced


@pytest.mark.parametrize("name", ["colyseus", "gateway", "workers"])
def test_staging_services_call_the_staging_api(name: str) -> None:
    # The shared config map names the production address.
    assert OVERLAY[name]["NEXUS_API_URL"]["value"] == (
        "http://nexus-api.selva-staging.svc.cluster.local"
    )
