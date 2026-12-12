"""Offline tests of release recording with a mocked CLI."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

ROOT = Path(__file__).resolve().parents[1]
URL = "https://gateway.example.org"


@final
class RecordReleaseTests(unittest.TestCase):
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
if [ -n "${CONFLICT:-}" ]; then echo "Release version conflicts with a recorded commit." >&2; fi
if [ -n "${OBSOLETE_CONFIG:-}" ]; then
  echo 'unknown field `key_env` in [publish]; remove auth and key_env.' >&2
fi
if [ -n "${GATEWAY_STDERR:-}" ]; then printf "%s\\n" "$GATEWAY_STDERR" >&2; fi
exit "${RESULT:-0}"
"""
        )
        tool.chmod(0o755)
        self.env = dict(
            os.environ,
            PATH=str(self.root) + os.pathsep + os.environ["PATH"],
            PLEASE_RELEASE_VERSION="2026.11 <b>",
            PLEASE_GATEWAY_URL_INPUT=URL,
            GITHUB_STEP_SUMMARY=str(self.output),
            INVOCATION=str(self.root / "invocation"),
        )
        _ = self.env.pop("PLEASE_RELEASE_COMMIT", None)
        _ = self.env.pop("PLEASE_PUBLISH_REQUIRED", None)

    def run_script(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["python3", str(ROOT / "scripts/record-release.py")], env=dict(self.env, **env), capture_output=True, text=True, check=False
        )

    def summary(self) -> str:
        return self.output.read_text()

    def test_recorded_and_unchanged_pass_arguments_and_report_outcome(self) -> None:
        for stdout, outcome in (("Release recorded.", "Recorded"), ("Release already known.", "Unchanged")):
            with self.subTest(outcome=outcome):
                self.output.unlink(missing_ok=True)
                commit = "ab" * 20
                result = self.run_script(STDOUT=stdout, PLEASE_RELEASE_COMMIT=commit)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    (self.root / "invocation").read_text().splitlines(),
                    ["record", "release", f"--gateway-url={URL}", "--version=2026.11 <b>", f"--commit={commit}"],
                )
                self.assertIn(f"**{outcome}.**", self.summary())
                self.assertNotIn("<b>", self.summary())
                self.assertIn(f"::add-mask::{URL}", result.stdout)

    def test_commit_is_omitted_by_default(self) -> None:
        self.assertEqual(self.run_script(STDOUT="Release recorded.").returncode, 0)
        self.assertNotIn("--commit", (self.root / "invocation").read_text())

    def test_conflict_warns_and_fails_only_when_publishing_is_required(self) -> None:
        for required, code in (("false", 0), ("true", 1)):
            with self.subTest(required=required):
                self.output.unlink(missing_ok=True)
                result = self.run_script(RESULT="2", CONFLICT="1", PLEASE_PUBLISH_REQUIRED=required)
                self.assertEqual(result.returncode, code)
                self.assertIn("::warning::Please Behave release recording failed.", result.stdout)
                self.assertIn("**Conflict.**", self.summary())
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
        known = {"CONFLICT": "1"}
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

    def test_obsolete_publish_config_fails_even_when_publishing_is_optional(self) -> None:
        result = self.run_script(RESULT="2", OBSOLETE_CONFIG="1", PLEASE_PUBLISH_REQUIRED="false")
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::Please Behave release recording failed.", result.stdout)
        for output in (result.stdout, self.summary()):
            self.assertIn("Remove auth and key_env from [publish]", output)
            self.assertNotIn("diagnostic", output)
        self.assertEqual(result.stderr, "")

    def test_missing_gateway_url_skips_and_says_so(self) -> None:
        result = self.run_script(PLEASE_GATEWAY_URL_INPUT="", PLEASE_PUBLISH_REQUIRED="true")
        self.assertEqual(result.returncode, 0)
        self.assertFalse((self.root / "invocation").exists())
        self.assertIn("::notice::", result.stdout)
        self.assertIn("skipped", self.summary())

    def test_commit_without_version_is_rejected(self) -> None:
        result = self.run_script(PLEASE_RELEASE_VERSION="", PLEASE_RELEASE_COMMIT="ab" * 20)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::", result.stdout)
        self.assertFalse((self.root / "invocation").exists())

    def test_action_runs_the_script_independently_of_run(self) -> None:
        metadata = (ROOT / "action.yml").read_text()
        step = metadata.split("- name: Record release")[1]
        self.assertIn("if: inputs.release-version != '' || inputs.release-commit != ''", step)
        self.assertIn("scripts/record-release.py", step)


if __name__ == "__main__":
    _ = unittest.main()
