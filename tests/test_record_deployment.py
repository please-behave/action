"""Offline tests of deployment recording with a mocked CLI."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

ROOT = Path(__file__).resolve().parents[1]
URL = "https://gateway.example.org"


@final
class RecordDeploymentTests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest", /) -> None:
        super().__init__(method_name)
        self.root = Path()
        self.output = Path()
        self.env: dict[str, str] = {}

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "summary.md"
        tool = self.root / "please"
        _ = tool.write_text(
            """\
#!/bin/sh
printf "%s\\n" "$@" > "$INVOCATION"
printf "%s\\n" "${STDOUT:-}"
printf "diagnostic for %s\\n" "$3" >&2
if [ -n "${UNKNOWN:-}" ]; then echo "Deployment target is unknown to the gateway for the authenticated sender." >&2; fi
if [ -n "${GATEWAY_STDERR:-}" ]; then printf "%s\\n" "$GATEWAY_STDERR" >&2; fi
exit "${RESULT:-0}"
"""
        )
        tool.chmod(0o755)
        self.env = dict(
            os.environ,
            PATH=str(self.root) + os.pathsep + os.environ["PATH"],
            PLEASE_DEPLOYMENT_TARGET="prod <b>",
            PLEASE_DEPLOYMENT_REPOSITORY="github.com/example/app",
            PLEASE_DEPLOYMENT_VERSION="1.2.3",
            PLEASE_GATEWAY_URL_INPUT=URL,
            GITHUB_STEP_SUMMARY=str(self.output),
            INVOCATION=str(self.root / "invocation"),
        )
        _ = self.env.pop("PLEASE_DEPLOYMENT_COMMIT", None)
        _ = self.env.pop("PLEASE_PUBLISH_REQUIRED", None)

    def run_script(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["python3", str(ROOT / "scripts/record-deployment.py")], env=dict(self.env, **env), capture_output=True, text=True, check=False
        )

    def summary(self) -> str:
        return self.output.read_text()

    def invocation(self) -> list[str]:
        return (self.root / "invocation").read_text().splitlines()

    def test_recorded_and_unchanged_pass_arguments_and_report_outcome(self) -> None:
        for stdout, outcome in (("Deployment recorded.", "Recorded"), ("Deployment unchanged.", "Unchanged")):
            with self.subTest(outcome=outcome):
                self.output.unlink(missing_ok=True)
                result = self.run_script(STDOUT=stdout)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    self.invocation(),
                    [
                        "record",
                        "deployment",
                        f"--gateway-url={URL}",
                        "--target=prod <b>",
                        "--repository=github.com/example/app",
                        "--version=1.2.3",
                    ],
                )
                self.assertIn(f"**{outcome}.**", self.summary())
                self.assertNotIn("<b>", self.summary())
                self.assertIn(f"::add-mask::{URL}", result.stdout)

    def test_commit_is_passed_instead_of_version(self) -> None:
        commit = "ab" * 20
        result = self.run_script(STDOUT="Deployment recorded.", PLEASE_DEPLOYMENT_VERSION="", PLEASE_DEPLOYMENT_COMMIT=commit)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.invocation()[-1], f"--commit={commit}")
        self.assertNotIn("--version", "".join(self.invocation()))

    def test_unknown_target_warns_and_fails_only_when_publishing_is_required(self) -> None:
        for required, code in (("false", 0), ("true", 1)):
            with self.subTest(required=required):
                self.output.unlink(missing_ok=True)
                result = self.run_script(RESULT="2", UNKNOWN="1", PLEASE_PUBLISH_REQUIRED=required)
                self.assertEqual(result.returncode, code)
                self.assertIn("::warning::Please Behave deployment recording failed.", result.stdout)
                self.assertIn("**Unknown target.**", self.summary())
                self.assertNotIn(URL, result.stdout.replace(f"::add-mask::{URL}", "") + result.stderr + self.summary())

    def test_failure_warns_and_fails_only_when_publishing_is_required(self) -> None:
        for required, code in (("false", 0), ("true", 1)):
            with self.subTest(required=required):
                self.output.unlink(missing_ok=True)
                result = self.run_script(RESULT="2", PLEASE_PUBLISH_REQUIRED=required)
                self.assertEqual(result.returncode, code)
                self.assertIn("**Failed.**", self.summary())
                self.assertIn("exit status 2", self.summary())
                self.assertNotIn("diagnostic", self.summary() + result.stdout + result.stderr)

    def test_gateway_reason_and_request_id_reach_message_annotation_and_summary(self) -> None:
        request_id = "123e4567-e89b-42d3-a456-426614174000"
        known = {"UNKNOWN": "1"}
        cases = (
            (f"x (reason=invalid_document request_id={request_id})", f"reason invalid_document; request id {request_id}"),
            ("x (reason=invalid_document)", "reason invalid_document"),
            ("x (reason=Invalid)", None),
            (f"x (reason={'a' * 65})", None),
            ("x (reason=bad-char)", None),
            ("x (reason=ok request_id=not-a-uuid)", "reason ok"),
            ("no suffix", None),
        )
        for stderr, details in cases:
            for env in ({}, known):
                with self.subTest(stderr=stderr, known=bool(env)):
                    self.output.unlink(missing_ok=True)
                    result = self.run_script(RESULT="2", GATEWAY_STDERR=stderr, **env)
                    for output in (result.stdout, self.summary()):
                        self.assertNotIn("(reason=", output)
                        self.assertNotIn(URL, output.replace(f"::add-mask::{URL}", ""))
                        if details:
                            self.assertIn(details + ")", output)
                        else:
                            self.assertNotIn("reason", output)
                            self.assertNotIn("request id", output)

    def test_hostile_gateway_stderr_only_relays_validated_values(self) -> None:
        request_id = "123e4567-e89b-42d3-a456-426614174000"
        stderr = (
            "::error::forged\n::add-mask::secret\nline%0Abreak \x1b[31mred\x1b[0m\n"
            f"\x1b[31m{URL} ::error::x (reason=invalid_document request_id={request_id})"
        )
        result = self.run_script(RESULT="2", GATEWAY_STDERR=stderr)
        self.assertIn(f"reason invalid_document; request id {request_id}", self.summary())
        for output in (result.stdout.replace(f"::add-mask::{URL}", ""), self.summary(), result.stderr):
            for forbidden in ("forged", "secret", "%0Abreak", "\x1b", URL, "::error::x"):
                self.assertNotIn(forbidden, output)

    def test_success_without_a_known_outcome_is_a_failure(self) -> None:
        result = self.run_script(STDOUT="something else", PLEASE_PUBLISH_REQUIRED="true")
        self.assertEqual(result.returncode, 1)
        self.assertIn("**Failed.**", self.summary())

    def test_missing_gateway_url_skips_and_says_so(self) -> None:
        result = self.run_script(PLEASE_GATEWAY_URL_INPUT="", PLEASE_PUBLISH_REQUIRED="true")
        self.assertEqual(result.returncode, 0)
        self.assertFalse((self.root / "invocation").exists())
        self.assertIn("::notice::", result.stdout)
        self.assertIn("skipped", self.summary())

    def test_incomplete_or_ambiguous_inputs_are_rejected(self) -> None:
        cases = (
            {"PLEASE_DEPLOYMENT_TARGET": ""},
            {"PLEASE_DEPLOYMENT_REPOSITORY": ""},
            {"PLEASE_DEPLOYMENT_VERSION": ""},
            {"PLEASE_DEPLOYMENT_COMMIT": "ab" * 20},
        )
        for case in cases:
            with self.subTest(case=case):
                result = self.run_script(**case)
                self.assertEqual(result.returncode, 1)
                self.assertIn("::error::", result.stdout)
                self.assertFalse((self.root / "invocation").exists())

    def test_action_runs_the_script_independently_of_run(self) -> None:
        metadata = (ROOT / "action.yml").read_text()
        step = metadata.split("- name: Record deployment")[1]
        self.assertIn("if: inputs.deployment-target != ''", step)
        self.assertIn("scripts/record-deployment.py", step)


if __name__ == "__main__":
    _ = unittest.main()
