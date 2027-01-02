"""Offline checks. No Docker daemon, server, tenant or campaign required."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[2] / "scripts"
spec = importlib.util.spec_from_file_location(
    "verify_campaign_image", HERE / "verify_campaign_image.py"
)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
probe_spec = importlib.util.spec_from_file_location(
    "verify_crm_handoff", HERE / "verify_crm_handoff.py"
)
probe = importlib.util.module_from_spec(probe_spec)
probe_spec.loader.exec_module(probe)

IMAGE = "ghcr.io/madfam-org/selva-nexus-api"
DIGEST = "sha256:" + "1" * 64
REFERENCE = f"{IMAGE}@{DIGEST}"
ID = "sha256:" + "2" * 64
OK = b"SELVA_CRM_HANDOFF_OFFLINE_V1_OK\n"
RECEIPT_OK = b"SELVA_CRM_HANDOFF_CAMPAIGN_RECEIPTS_V1_OK\n"
SOURCE = "https://github.com/madfam-org/selva-office"


class CampaignVerificationTests(unittest.TestCase):
    def setUp(self):
        self.metadata = [ID, "linux", "amd64", None, [REFERENCE], SOURCE]
        self.profile = []
        self.stdout = OK
        self.stderr = b""
        self.calls = []

    def test_legacy_loop_is_blocked_before_access(self):
        script = HERE / "verify-campaign-loop.sh"
        with tempfile.TemporaryDirectory() as scratch:
            for args in [
                [],
                ["--staging"],
                ["--local"],
                ["--offline-source"],
                ["--help"],
                ["--staging", "--image"],
            ]:
                with self.subTest(args=args):
                    result = subprocess.run(
                        ["/bin/bash", str(script), *args],
                        cwd=scratch,
                        input=b"",
                        env={"HOME": scratch, "PATH": scratch},
                        capture_output=True,
                        timeout=5,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertFalse(result.stdout)
                    self.assertTrue(result.stderr.startswith(b"BLOCKED:"))
                    self.assertIn(b"owner review", result.stderr)
                    self.assertNotIn(b"not found", result.stderr)
                    self.assertEqual(list(Path(scratch).iterdir()), [])

    def docker(self, args, **opts):
        self.assertEqual(args[:2], ["docker", "--config"])
        root = args[2]
        self.assertEqual(args[3:5], ["--host", "unix:///var/run/docker.sock"])
        self.assertEqual(opts["cwd"], root)
        self.assertEqual(opts["env"]["HOME"], root)
        self.assertEqual(set(opts["env"]), {"HOME", "PATH"})
        self.assertFalse(list(Path(root).iterdir()))
        self.assertFalse(opts.get("shell"))
        self.assertTrue(opts["check"] and opts["capture_output"])
        self.assertGreater(opts["timeout"], 0)
        self.assertLessEqual(opts["timeout"], 60)
        self.calls.append(args[5])
        if args[5] == "image":
            self.assertEqual(args[6:8], ["inspect", "--format"])
            self.assertEqual(args[9:], [REFERENCE])
            self.assertEqual(opts["input"], b"")
            value = self.metadata
            raw = value if isinstance(value, bytes) else json.dumps(value).encode()
            return subprocess.CompletedProcess(args, 0, raw, b"")
        self.assertEqual(self.calls, ["image", "run"])
        tail = [REFERENCE, "-I", "-B", "-", *self.profile]
        self.assertEqual(args[-len(tail) :], tail)
        flags = [
            "--rm",
            "--init",
            f"--cidfile={root}/check.cid",
            f"--label=selva.offline-check={Path(root).name}",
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
        ]
        self.assertCountEqual(args[6 : -len(tail)], flags)
        self.assertEqual(opts["input"], (HERE / "verify_crm_handoff.py").read_bytes())
        self.assertEqual(hashlib.sha256(opts["input"]).hexdigest(), check.PROBE_SHA256)
        return subprocess.CompletedProcess(args, 0, self.stdout, self.stderr)

    def launch(self, args, status=1, run=None):
        self.calls.clear()
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, {"DOCKER_HOST": "remote.invalid", "DOCKER_CONTEXT": "ignored"}),
            patch.object(check.subprocess, "run", side_effect=run or self.docker),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            result = check.main(args)
        self.assertEqual(result, status)
        self.assertNotIn("private detail", out.getvalue() + err.getvalue())
        if status:
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
        else:
            self.assertFalse(err.getvalue())
            self.assertIn(REFERENCE, out.getvalue())
            self.assertIn(ID, out.getvalue())
            self.assertIn("approval remain unverified", out.getvalue())

    def test_exact_image_only_with_bounded_local_isolation(self):
        self.launch(["--image", REFERENCE], 0)
        self.assertEqual(self.calls, ["image", "run"])

    def test_receipt_profile_requires_its_own_success_and_never_retries(self):
        self.profile = ["--profile", "campaign-receipts"]
        args = ["--image", REFERENCE, *self.profile]
        self.stdout = RECEIPT_OK
        self.launch(args, 0)
        self.assertEqual(self.calls, ["image", "run"])
        for output in (OK, OK + RECEIPT_OK, RECEIPT_OK + b" "):
            with self.subTest(output=output):
                self.stdout = output
                self.launch(args)
                self.assertEqual(self.calls, ["image", "run"])
        self.profile = []
        self.stdout = RECEIPT_OK
        self.launch(["--image", REFERENCE])
        self.assertEqual(self.calls, ["image", "run"])

    def test_profiles_match_whole_source_sets_only(self):
        old = probe.PINS
        joined = {**old, "main": probe.INTEGRATED_MAIN}
        recent = probe.RECEIPT_PINS
        self.assertEqual(set(recent), set(old) | {"campaign_receipts"})
        self.assertEqual(recent["main"], joined["main"])
        self.assertEqual(
            {key for key in joined if joined[key] != recent[key]},
            {"routers.campaigns", "routers.scheduled_actions", "schemas.tulana_campaign"},
        )
        for recorded in (old, joined, recent):
            flag = recorded is recent
            probe.check_profile(recorded, with_receipts=flag)
            with self.assertRaises(RuntimeError):
                probe.check_profile(recorded, with_receipts=not flag)
            for key in recorded:
                with self.subTest(key=key, combined=flag):
                    missing = dict(recorded)
                    del missing[key]
                    for changed in (missing, {**recorded, key: "0" * 64}):
                        with self.assertRaises(RuntimeError):
                            probe.check_profile(changed, with_receipts=flag)
        for mask in range(16):
            combined = dict(joined)
            for bit, name in enumerate(
                (
                    "routers.campaigns",
                    "routers.scheduled_actions",
                    "schemas.tulana_campaign",
                    "campaign_receipts",
                )
            ):
                if mask & (1 << bit):
                    combined[name] = recent[name]
            for flag in (False, True):
                if mask == (15 if flag else 0):
                    continue
                with self.subTest(mask=mask, combined=flag), self.assertRaises(RuntimeError):
                    probe.check_profile(combined, with_receipts=flag)

    def test_bad_arguments_stop_before_the_runtime(self):
        for args in [
            [],
            [REFERENCE],
            ["--staging", REFERENCE],
            ["--image", REFERENCE, "--staging"],
            ["--image", REFERENCE, "--profile"],
            ["--image", REFERENCE, "--profile", "auto"],
            ["--image", REFERENCE, "--profile", "campaign-receipts", "--staging"],
            [
                "--image",
                REFERENCE,
                "--profile",
                "campaign-receipts",
                "--profile",
                "campaign-receipts",
            ],
            ["--profile", "campaign-receipts", "--image", REFERENCE],
        ]:
            with self.subTest(args=args):
                self.launch(args, 2)
                self.assertFalse(self.calls)
        for image in [
            IMAGE,
            IMAGE + ":latest",
            DIGEST,
            REFERENCE[:-1],
            REFERENCE + "\n",
            REFERENCE.upper(),
            REFERENCE.replace("/selva-nexus-api", "/other"),
            IMAGE + "@sha256:" + "0" * 64,
            IMAGE + ":stable@" + DIGEST,
            "--privileged",
        ]:
            with self.subTest(image=image):
                self.launch(["--image", image])
                self.assertFalse(self.calls)

    def test_probe_drift_stops_before_the_runtime(self):
        with patch.object(check, "PROBE_SHA256", "0" * 64):
            self.launch(["--image", REFERENCE])
        self.assertFalse(self.calls)

    def test_bad_or_incomplete_metadata_never_starts_a_container(self):
        original = self.metadata
        for index, bad in enumerate(["tag", "other", "other", {"/data": {}}, [ID], "other"]):
            with self.subTest(index=index):
                self.metadata = original.copy()
                self.metadata[index] = bad
                self.launch(["--image", REFERENCE])
                self.assertEqual(self.calls, ["image"])
        for response in [b"private detail", b"{}", b"[]", b"null", b"\xff"]:
            self.metadata = response
            self.launch(["--image", REFERENCE])
            self.assertEqual(self.calls, ["image"])

    def test_no_retry_or_fallback_on_missing_runtime_or_image(self):
        for failure in [
            FileNotFoundError("private detail"),
            subprocess.TimeoutExpired("private detail", 1),
            subprocess.CalledProcessError(1, "private detail", stderr=b"private detail"),
        ]:

            def fail(args, error=failure, **kwargs):
                self.calls.append(args[5])
                raise error

            self.launch(["--image", REFERENCE], run=fail)
            self.assertEqual(self.calls, ["image"])

    def test_failed_container_with_a_success_line_is_still_a_failure(self):
        def failed_run(args, **kwargs):
            if args[5] == "run":
                self.calls.append("run")
                raise subprocess.CalledProcessError(1, "private detail", output=OK)
            return self.docker(args, **kwargs)

        self.launch(["--image", REFERENCE], run=failed_run)
        self.assertEqual(self.calls, ["image", "run"])

    def test_timeout_cleans_up_only_this_disposable_check(self):
        for outcome, expected in (
            ("absent", ["image", "run"]),
            ("short", ["image", "run"]),
            ("foreign", ["image", "run", "inspect"]),
            ("stale", ["image", "run", "inspect"]),
            ("ours", ["image", "run", "inspect", "rm"]),
        ):
            with self.subTest(outcome=outcome):
                self.launch(["--image", REFERENCE], run=self.timeout_for(outcome))
                self.assertEqual(self.calls, expected)

    def timeout_for(self, outcome):
        cid = "7" * 64

        def simulate(args, **opts):
            root = Path(args[2])
            if args[5] == "image":
                return self.docker(args, **opts)
            if args[5] == "run":
                self.calls.append("run")
                if outcome != "absent":
                    (root / "check.cid").write_text(cid if outcome != "short" else cid[:10])
                raise subprocess.TimeoutExpired("private detail", 60)
            self.assertEqual(args[5], "container")
            self.assertEqual(args[-1], cid)
            self.assertEqual(opts["input"], b"")
            self.calls.append(args[6])
            if args[6] == "inspect":
                self.assertEqual(args[7], "--format")
                identity = "other" if outcome == "foreign" else root.name
                image_id = ID if outcome != "stale" else "sha256:" + "8" * 64
                return subprocess.CompletedProcess(
                    args, 0, f"{cid} {image_id} {identity}\n".encode(), b""
                )
            self.assertEqual(args[6:], ["rm", "--force", cid])
            return subprocess.CompletedProcess(args, 0, b"", b"")

        return simulate

    def test_single_exact_result_required(self):
        for stdout, stderr in [(OK + OK, b""), (OK, b"private detail"), (b"", b""), (b"OK\n", b"")]:
            with self.subTest(stdout=stdout, stderr=stderr):
                self.stdout = stdout
                self.stderr = stderr
                self.launch(["--image", REFERENCE])
                self.assertEqual(self.calls, ["image", "run"])


if __name__ == "__main__":
    unittest.main()
