"""Verify one reviewed, already local Nexus API image without starting a service.

See docs/campaign-handoff-verification.md for evidence and limits.
"""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

IMAGE = "ghcr.io/madfam-org/selva-nexus-api"
DIGEST = r"sha256:(?!0{64}$)[0-9a-f]{64}"
PROBE = Path(__file__).with_name("verify_crm_handoff.py")
PROBE_SHA256 = "22bd91abd2640f7f9b331fa900abca1ae3b8b2cfde52604fb0c83f2e96b5d07f"
SUCCESS = b"SELVA_CRM_HANDOFF_OFFLINE_V1_OK\n"


PROFILE = ["--profile", "campaign-receipts"]
RECEIPT_SUCCESS = b"SELVA_CRM_HANDOFF_CAMPAIGN_RECEIPTS_V1_OK\n"


class UnverifiedError(Exception):
    pass


def require(condition):
    if not condition:
        raise UnverifiedError


def verify(reference, *, with_receipts=False):
    require(re.fullmatch(re.escape(IMAGE) + "@" + DIGEST, reference))
    require(PROBE.is_file() and not PROBE.is_symlink())
    probe = PROBE.read_bytes()
    require(hashlib.sha256(probe).hexdigest() == PROBE_SHA256)
    with tempfile.TemporaryDirectory(prefix="selva-image-check-") as scratch:
        # A fresh CLI home and explicit local socket keep remote contexts,
        # registry helpers and the caller's service credentials out of the check.
        def local(args, payload=b""):
            result = subprocess.run(
                ["docker", "--config", scratch, "--host", "unix:///var/run/docker.sock", *args],
                input=payload,
                capture_output=True,
                check=True,
                timeout=60,
                cwd=scratch,
                env={"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin", "HOME": scratch},
            )
            require(not result.stderr)
            return result.stdout

        # Reject image-declared volumes too. A read-only root does not make a
        # separately mounted volume read-only.
        raw = local(
            [
                "image",
                "inspect",
                "--format",
                "[{{json .Id}},{{json .Os}},{{json .Architecture}},"
                "{{json .Config.Volumes}},{{json .RepoDigests}},"
                '{{json (index .Config.Labels "org.opencontainers.image.source")}}]',
                reference,
            ]
        )
        record = json.loads(raw)
        require(isinstance(record, list) and len(record) == 6)
        image_id, os_name, arch, volumes, digests, source = record
        require(source == "https://github.com/madfam-org/selva-office")
        require(isinstance(image_id, str) and re.fullmatch(DIGEST, image_id))
        require(os_name == "linux" and arch == "amd64" and volumes in (None, {}))
        require(isinstance(digests, list) and reference in digests)

        cid_file = Path(scratch) / "check.cid"
        tag = Path(scratch).name
        try:
            response = local(
                [
                    "run",
                    "--rm",
                    "--init",
                    f"--cidfile={cid_file}",
                    f"--label=selva.offline-check={tag}",
                    "--interactive",
                    "--pull=never",
                    "--platform=linux/amd64",
                    "--network=none",
                    "--ipc=none",
                    "--no-healthcheck",
                    "--read-only",
                    "--security-opt=no-new-privileges",
                    "--cap-drop=ALL",
                    "--log-driver=none",
                    "--user=1001:1001",
                    "--pids-limit=32",
                    "--cpus=1",
                    "--memory=384m",
                    "--workdir=/app",
                    "--entrypoint=/app/.venv/bin/python",
                    reference,
                    "-I",
                    "-B",
                    "-",
                    *(PROFILE if with_receipts else []),
                ],
                probe,
            )
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            # Stopping the local client can leave the container alive. Never
            # select a container by name, an incomplete ID or the image alone.
            print("Interrupted. Check the disposable runtime before reuse.", file=sys.stderr)
            if cid_file.is_file() and not cid_file.is_symlink():
                cid = cid_file.read_text(encoding="ascii").strip()
                require(re.fullmatch("[a-f0-9]{64}", cid))
                actual = local(
                    [
                        "container",
                        "inspect",
                        "--format",
                        '{{.Id}} {{.Image}} {{index .Config.Labels "selva.offline-check"}}',
                        cid,
                    ]
                )
                require(actual.strip() == f"{cid} {image_id} {tag}".encode("ascii"))
                local(["container", "rm", "--force", cid])
            raise
        require(response == (RECEIPT_SUCCESS if with_receipts else SUCCESS))
        return image_id


def main(args):
    if len(args) < 2 or args[0] != "--image" or args[2:] not in ([], PROFILE):
        print(
            f"Usage: verify_campaign_image.py --image {IMAGE}@sha256:<digest> "
            "[--profile campaign-receipts]",
            file=sys.stderr,
        )
        return 2
    with_receipts = args[2:] == PROFILE
    try:
        image_id = verify(args[1], with_receipts=with_receipts)
    except (UnverifiedError, OSError, ValueError, subprocess.SubprocessError):
        print("UNVERIFIED: isolated image check failed. No live fallback.", file=sys.stderr)
        return 1
    print(f"Offline CRM handoff checks passed for {args[1]} ({image_id}).")
    if with_receipts:
        print("Checked the campaign-receipts source profile for CRM only.")
    print("Live behavior and release approval remain unverified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
