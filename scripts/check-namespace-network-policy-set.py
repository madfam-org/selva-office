#!/usr/bin/env python3
"""
check-namespace-network-policy-set.py — the namespace's NetworkPolicies land
as one complete set or not at all.

WHY
===
`infra/k8s/production/network-policies.yaml` closes the namespace with
`selva-default-deny` and opens it again with a fixed list of allow policies.
The first policy that selects a pod makes that pod refuse everything no
policy allows, so a partial set is an outage: without the DNS allowance no
pod resolves a name, without the tunnel allowance the public routes stop,
and so on. This check fails CI when:

  1. the set file is missing a policy of the set, or carries one that is not
     in the set (a new allowance is added here and in the file together);
  2. the production kustomization does not list the set file, while some
     other manifest in that kustomization defines a NetworkPolicy (a lone
     policy elsewhere would select pods without the rest of the set);
  3. a NetworkPolicy `from`/`to` peer uses `podSelector.matchLabels`. The
     kustomization's `commonLabels` are added to every such `matchLabels`,
     so a selector naming pods in another namespace would carry this
     project's labels and match nothing. Use `matchExpressions` or `{}`.

USAGE
=====
    python3 scripts/check-namespace-network-policy-set.py

Exit codes: 0 pass, 1 a rule above failed, 2 could not read the manifests.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PROD = ROOT / "infra" / "k8s" / "production"
SET_FILE = "network-policies.yaml"

EXPECTED = {
    "selva-default-deny",
    "selva-allow-same-namespace",
    "selva-allow-ingress-tunnel",
    "selva-allow-ingress-monitoring",
    "selva-allow-egress-dns",
    "selva-allow-egress-data",
    "selva-allow-egress-https",
    "selva-allow-egress-kube-api",
    "selva-allow-egress-phynd-crm",
}


def load_docs(path: Path) -> list[dict]:
    with path.open() as fh:
        return [d for d in yaml.safe_load_all(fh) if isinstance(d, dict)]


def peer_matchlabels(policy: dict) -> list[str]:
    bad = []
    spec = policy.get("spec") or {}
    for direction, key in (("ingress", "from"), ("egress", "to")):
        for rule in spec.get(direction) or []:
            for peer in rule.get(key) or []:
                selector = peer.get("podSelector") or {}
                if selector.get("matchLabels"):
                    bad.append(f"{direction}.{key}.podSelector.matchLabels")
    return bad


def main() -> int:
    failures: list[str] = []
    try:
        kustomization = yaml.safe_load((PROD / "kustomization.yaml").read_text())
        set_docs = load_docs(PROD / SET_FILE)
    except (OSError, yaml.YAMLError) as exc:
        print(f"ERROR: could not read the manifests: {exc}", file=sys.stderr)
        return 2

    resources = kustomization.get("resources") or []
    names = {d["metadata"]["name"] for d in set_docs if d.get("kind") == "NetworkPolicy"}
    missing, extra = EXPECTED - names, names - EXPECTED
    if missing:
        failures.append(f"{SET_FILE} is missing {sorted(missing)}: a partial set is an outage")
    if extra:
        failures.append(
            f"{SET_FILE} has {sorted(extra)}, not in this check's set: add a new allowance "
            "here and in the file in the same change"
        )

    other_policies = []
    for res in resources:
        path = PROD / res
        if res == SET_FILE or not path.is_file():
            continue
        try:
            docs = load_docs(path)
        except yaml.YAMLError as exc:
            print(f"ERROR: could not parse {path}: {exc}", file=sys.stderr)
            return 2
        other_policies += [
            f"{res}:{d['metadata']['name']}" for d in docs if d.get("kind") == "NetworkPolicy"
        ]
    if other_policies and SET_FILE not in resources:
        failures.append(
            f"NetworkPolicies {other_policies} are deployed without {SET_FILE}: "
            "a policy outside the set selects pods with no DNS, tunnel or data allowance"
        )

    for doc in set_docs:
        if doc.get("kind") != "NetworkPolicy":
            continue
        for where in peer_matchlabels(doc):
            failures.append(
                f"{doc['metadata']['name']}: {where} gets the kustomization's commonLabels "
                "and would match nothing; use matchExpressions"
            )

    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1
    listed = "listed" if SET_FILE in resources else "not listed"
    print(
        f"OK: {len(names)} policies, the complete set; "
        f"{SET_FILE} is {listed} in the production kustomization"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
