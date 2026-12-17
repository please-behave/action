"""Offline per-invocation report selection, rendering and exit-code regressions."""

import copy
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, final, override
from unittest.mock import patch

type Json = dict[str, object]

ROOT = Path(__file__).resolve().parents[1]


class SummaryModule(Protocol):
    SUMMARY_BYTES: int

    Execution: Callable[[int, float], object]

    def report_feedback(self, report: object, point: str, execution: object, *, summarize: bool) -> list[str]: ...

    def validate(self, report: object, point: str) -> tuple[list[Json], dict[str, Json], list[Json]]: ...

    def escape(self, value: object) -> str: ...

    def main(self) -> int: ...


def load_summary() -> ModuleType:
    spec = importlib.util.spec_from_file_location("summary", ROOT / "scripts/summary.py")
    if spec is None or spec.loader is None:
        message = "scripts/summary.py cannot be loaded"
        raise ImportError(message)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


module = load_summary()
summary = cast("SummaryModule", cast("object", module))


def obj(value: object) -> Json:
    return cast("Json", value)


def objects(value: object) -> list[Json]:
    return cast("list[Json]", value)


def load(path: Path) -> Json:
    return obj(cast("object", json.loads(path.read_text())))


@final
class SummaryTests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest", /) -> None:
        super().__init__(method_name)
        self.root = Path()
        self.reports = Path()
        self.output = Path()
        self.fixture = Path()
        self.env: dict[str, str] = {}
        self.report: Json = {}

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.reports = self.root / ".please/reports"
        self.reports.mkdir(parents=True)
        self.output = self.root / "summary.md"
        self.fixture = self.root / "fixture.json"
        tool = self.root / "please"
        _ = tool.write_text(
            """\
#!/bin/sh
printf "%s\\n" "$@" >> "$INVOCATIONS"
printf "%s:%s\\n" "$1" "${PLEASE_CONTEXT-unset}" >> "$CONTEXTS"
if [ "${PLEASE_GATEWAY_URL_INPUT+x}" = x ]; then exit 98; fi
if [ "$1" = register ] || [ "$1" = publish ]; then
  test "${ACTIONS_ID_TOKEN_REQUEST_URL:-}" = https://oidc.example.org/token || exit 99
  test "${ACTIONS_ID_TOKEN_REQUEST_TOKEN:-}" = synthetic-request-token || exit 99
  if [ "$1" = "${REJECT_PUBLISH_CONFIG:-}" ]; then
    printf 'unknown field `%s` in [publish]; remove auth and key_env.\\n' "$OBSOLETE_FIELD" >&2
    printf 'Private diagnostic for %s\\n' "$3" >&2
    exit 2
  fi
fi
if [ "$1" = register ]; then
  printf "%s\\n" "${REGISTER_OUTCOMES:-}"
  printf "Registration diagnostic for %s with %s\\n" "$3" "$ACTIONS_ID_TOKEN_REQUEST_TOKEN" >&2
  printf "%s\\n" "${GATEWAY_STDERR:-}" >&2
  exit "${REGISTER_RESULT:-0}"
fi
if [ "$1" = publish ]; then
  printf "Publishing to %s\\n" "$3"
  printf "Publication diagnostic for %s\\n" "$3" >&2
  printf "%s\\n" "${GATEWAY_STDERR:-}" >&2
  exit "${PUBLISH_RESULT:-0}"
fi
last=$(ls .please/reports | sed "s/\\.json$//" | sort -n | tail -1)
if [ -f "$FIXTURE" ]; then cp "$FIXTURE" ".please/reports/$((${last:-0} + 1)).json"; fi
exit "${RESULT:-0}"
"""
        )
        tool.chmod(0o755)
        self.env = dict(
            os.environ,
            PATH=str(self.root) + os.pathsep + os.environ["PATH"],
            GITHUB_EVENT_NAME="",
            ACTION_DIRECTORY=str(ROOT),
            PLEASE_RUN="true",
            PLEASE_SUMMARY="true",
            PLEASE_EXECUTION_POINT_INPUT="check",
            GITHUB_STEP_SUMMARY=str(self.output),
            FIXTURE=str(self.fixture),
            INVOCATIONS=str(self.root / "invocations"),
            CONTEXTS=str(self.root / "contexts"),
        )
        _ = self.env.pop("PLEASE_CONTEXT", None)
        self.env.update(
            {
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://oidc.example.org/token",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "synthetic-request-token",
            }
        )
        _ = self.env.pop("PLEASE_GATEWAY_URL_INPUT", None)
        _ = self.env.pop("PLEASE_PUBLISH_REQUIRED", None)
        _ = self.env.pop("PLEASE_REGISTER", None)
        scheduled: list[Json] = []
        results: list[Json] = []
        for i, status in enumerate(("PASS", "FAIL", "ERROR", "NOT_RUN", "CANCELLED")):
            scheduled.append(
                {"id": f"rule-{i}", "name": "Same name", "kind": "check", "description": f"Description {i}", "blocking": i != 1}
            )
            results.insert(
                0, {"id": f"rule-{i}", "kind": "check", "status": status, "blocking": i != 1, "duration_ms": i * 123, "reason": ""}
            )
        self.report = {
            "schema_version": 1,
            "repository": str(self.root.resolve()),
            "overall": "ERROR",
            "plan": {"plan_schema_version": 1, "at": "check", "scheduled": scheduled},
            "results": results,
        }

    def plan(self) -> Json:
        return obj(self.report["plan"])

    def rules(self) -> list[Json]:
        return objects(self.plan()["scheduled"])

    def results(self) -> list[Json]:
        return objects(self.report["results"])

    def run_action(self, code: int = 0, /, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(ROOT / "scripts/run.sh")],
            cwd=self.root,
            env=dict(self.env, RESULT=str(code), **env),
            capture_output=True,
            text=True,
            check=False,
        )

    def save(self, report: object = None) -> None:
        _ = self.fixture.write_text(json.dumps(self.report if report is None else report))

    def test_zero_one_and_two_schemas_render_with_the_same_validation(self) -> None:
        with patch.object(Path, "cwd", return_value=self.root), patch("builtins.print"):
            for report_version in (0, 1, 2):
                for plan_version in (0, 1, 2):
                    report = copy.deepcopy(self.report)
                    report["schema_version"] = report_version
                    obj(report["plan"])["plan_schema_version"] = plan_version
                    with self.subTest(report=report_version, plan=plan_version):
                        feedback = summary.report_feedback(report, "check", summary.Execution(2, 0.1), summarize=True)
                        self.assertIn("CLI aggregate outcome: **ERROR**", "".join(feedback))
                        _ = objects(report["results"]).pop()
                        with self.assertRaisesRegex(ValueError, "incomplete"):
                            _ = summary.validate(report, "check")
            for field in ("schema_version", "plan_schema_version"):
                for version in (True, False, -1, 3, 1.0, "0", None):
                    report = copy.deepcopy(self.report)
                    target = report if field == "schema_version" else obj(report["plan"])
                    target[field] = version
                    with self.subTest(field=field, version=version), self.assertRaisesRegex(ValueError, "schema"):
                        _ = summary.validate(report, "check")

    def test_version_two_reads_three_part_rule_versions_and_rejects_version_three(self) -> None:
        report = copy.deepcopy(self.report)
        report["schema_version"] = 2
        obj(report["plan"])["plan_schema_version"] = 2
        for rule in objects(obj(report["plan"])["scheduled"]):
            rule["version"] = "1.2.3"
        with patch.object(Path, "cwd", return_value=self.root), patch("builtins.print"):
            feedback = summary.report_feedback(report, "check", summary.Execution(2, 0.1), summarize=True)
            self.assertIn("CLI aggregate outcome: **ERROR**", "".join(feedback))
            report["schema_version"] = 3
            with self.assertRaisesRegex(ValueError, r"unsupported report schema \(expected 0, 1 or 2\)"):
                _ = summary.validate(report, "check")

    def test_plan_order_statuses_names_descriptions_and_integrity(self) -> None:
        self.results().append(
            {
                "id": "please-snapshot",
                "kind": "integrity",
                "status": "ERROR",
                "blocking": True,
                "duration_ms": 0,
                "reason": "Incomplete <snapshot>",
            }
        )
        self.save()
        result = self.run_action(2)
        self.assertEqual(result.returncode, 2, result.stderr)
        text = self.output.read_text()
        self.assertIn("**ERROR**", text)
        self.assertIn("Total CLI execution duration:", text)
        for i, status in enumerate(("PASS", "❌ FAIL", "⚠️ ERROR", "NOT_RUN", "CANCELLED")):
            self.assertIn(f"| {i + 1}/5 | {status}", text)
            self.assertIn(f"Description {i} | {i * 123} ms", text)
        self.assertIn("FAIL (non-blocking)", text)
        self.assertLess(text.index("Description 0"), text.index("Description 4"))
        self.assertIn("| 1/5 | PASS | Same name |", text)
        self.assertNotIn("(blocking)", text)
        self.assertIn("### Integrity diagnostics", text)
        self.assertIn("Incomplete &#60;snapshot&#62;", text)
        self.assertEqual((self.root / "invocations").read_text().splitlines(), ["run", "--at", "check"])

    def test_checks_only_preserves_arguments_exit_and_summary(self) -> None:
        self.plan()["at"] = "release-candidate"
        self.save()
        for enabled in ("true", "false"):
            for code in (0, 1, 2):
                with self.subTest(summary=enabled, code=code):
                    (self.root / "invocations").unlink(missing_ok=True)
                    self.output.unlink(missing_ok=True)
                    result = self.run_action(
                        code, PLEASE_CHECKS_ONLY="true", PLEASE_SUMMARY=enabled, PLEASE_EXECUTION_POINT_INPUT="release-candidate"
                    )
                    self.assertEqual(result.returncode, code, result.stderr)
                    self.assertEqual(
                        (self.root / "invocations").read_text().splitlines(), ["run", "--at", "release-candidate", "--checks-only"]
                    )
                    self.assertEqual(self.output.exists(), enabled == "true")
                    if enabled == "true":
                        self.assertIn("Please Behave — release&#45;candidate", self.output.read_text())
                        self.assertIn("Description 0", self.output.read_text())

    def test_invalid_checks_only_does_not_execute_or_summarize(self) -> None:
        result = self.run_action(PLEASE_CHECKS_ONLY="yes")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "invocations").exists())
        self.assertFalse(self.output.exists())

    def test_gateway_disabled_leaves_governance_exit_and_output_unchanged(self) -> None:
        self.save()
        for url_env in ({}, {"PLEASE_GATEWAY_URL_INPUT": ""}):
            with self.subTest(url_env=url_env):
                invocation = self.root / "invocations"
                invocation.unlink(missing_ok=True)
                self.output.unlink(missing_ok=True)
                result = self.run_action(2, PLEASE_PUBLISH_REQUIRED="true", **url_env)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(invocation.read_text().splitlines(), ["run", "--at", "check"])
                self.assertNotIn("add-mask", result.stdout)
                self.assertNotIn("Attestation delivery", self.output.read_text())

    def cockpit_report(self) -> None:
        self.report["snapshot"] = {"head": "a" * 40}
        for rule in self.rules()[:2]:
            rule["rule_metadata"] = {"source": "github.com/Org/rules", "path": "rules/a b", "id": "x&y", "version": "1.2"}
        self.save()

    def test_cockpit_switch_off_reads_nothing_and_leaves_summary_unchanged(self) -> None:
        self.cockpit_report()
        baseline = self.root / "baseline.md"
        for env in ({}, {"PLEASE_COCKPIT_LINKS": "false", "PLEASE_COCKPIT_URL": "https://cockpit.example.org"}):
            with self.subTest(env=env):
                self.output.unlink(missing_ok=True)
                _ = self.run_action(2, PLEASE_GATEWAY_URL_INPUT="", **env)
                text = re.sub(r"[0-9.]+ s \(wall", "N s (wall", self.output.read_text())
                self.assertNotIn("cockpit", text.lower())
                if not baseline.exists():
                    _ = baseline.write_text(text)
                self.assertEqual(text, baseline.read_text())

    def test_cockpit_address_missing_or_invalid_shows_one_line_without_links(self) -> None:
        self.cockpit_report()
        invalid = (
            None,
            "",
            "cockpit.example.org",
            "ftp://cockpit.example.org",
            "https://user:secret@cockpit.example.org",
            "https://cockpit.example.org/path",
            "https://cockpit.example.org/",
            "https://cockpit.example.org?x=1",
            "https://cockpit.example.org#top",
            "https://cockpit.example.org:99999",
        )
        for value in invalid:
            with self.subTest(value=value):
                self.output.unlink(missing_ok=True)
                env = {} if value is None else {"PLEASE_COCKPIT_URL": value}
                result = self.run_action(2, PLEASE_COCKPIT_LINKS="true", **env)
                self.assertEqual(result.returncode, 2, result.stderr)
                text = self.output.read_text()
                self.assertEqual(text.count("Cockpit links are enabled, but the cockpit address is missing or invalid."), 1)
                self.assertNotIn("](", text)
                if value:
                    self.assertNotIn(value, text + result.stdout + result.stderr)

    def test_cockpit_links_rules_with_identity_and_commit_after_delivery(self) -> None:
        self.cockpit_report()
        origin = "https://cockpit.example.org"
        result = self.run_action(
            2,
            PLEASE_COCKPIT_LINKS="true",
            PLEASE_COCKPIT_URL=origin,
            PLEASE_GATEWAY_URL_INPUT="https://gateway.example.org",
            GITHUB_REPOSITORY="Owner/Repo",
        )
        text = self.output.read_text()
        rule = f"{origin}/rules/detail?source=github.com%2FOrg%2Frules&path=rules%2Fa%20b&id=x%26y&version=1.2"
        self.assertEqual(text.count(f"]({rule})"), 2)
        self.assertEqual(text.count("](" + origin + "/rules/detail"), 2)
        commit = f"{origin}/commits/detail?repository=github.com%2Fowner%2Frepo&commit={'a' * 40}"
        self.assertIn(f"[Open this commit in the cockpit]({commit})", text)
        self.assertNotIn(origin, result.stdout + result.stderr)
        self.assertNotIn("::error", result.stdout.replace("::error title=Same name::", ""))

    def test_cockpit_commit_link_needs_successful_delivery(self) -> None:
        self.cockpit_report()
        env = {"PLEASE_COCKPIT_LINKS": "true", "PLEASE_COCKPIT_URL": "https://cockpit.example.org", "GITHUB_REPOSITORY": "o/r"}
        for extra in ({}, {"PLEASE_GATEWAY_URL_INPUT": "https://gateway.example.org", "PUBLISH_RESULT": "7"}):
            with self.subTest(extra=extra):
                self.output.unlink(missing_ok=True)
                result = self.run_action(2, **env, **extra)
                text = self.output.read_text()
                self.assertNotIn("/commits/detail", text)
                self.assertIn("/rules/detail", text)
                self.assertNotIn("cockpit.example.org", result.stdout + result.stderr)

    def test_cockpit_commit_link_needs_a_full_commit_id(self) -> None:
        env = {
            "PLEASE_COCKPIT_LINKS": "true",
            "PLEASE_COCKPIT_URL": "https://cockpit.example.org",
            "PLEASE_GATEWAY_URL_INPUT": "https://gateway.example.org",
            "GITHUB_REPOSITORY": "o/r",
        }
        for head in (None, "abc123", "A" * 40):
            with self.subTest(head=head):
                self.cockpit_report()
                obj(self.report["snapshot"])["head"] = head
                self.save()
                self.output.unlink(missing_ok=True)
                _ = self.run_action(2, **env)
                self.assertNotIn("/commits/detail", self.output.read_text())

    def test_cockpit_rules_without_publishable_identity_stay_plain(self) -> None:
        self.cockpit_report()
        incomplete = (
            {"source": "s", "path": "p", "id": "i"},
            {"path": "p", "id": "i", "version": "1.0"},
            "x",
            {"source": "s" * 257, "path": "p", "id": "i", "version": "1.0"},
        )
        for metadata in incomplete:
            with self.subTest(metadata=metadata):
                self.rules()[0]["rule_metadata"] = metadata
                _ = self.rules()[1].pop("rule_metadata", None)
                self.save()
                self.output.unlink(missing_ok=True)
                _ = self.run_action(2, PLEASE_COCKPIT_LINKS="true", PLEASE_COCKPIT_URL="http://localhost:3000")
                self.assertNotIn("/rules/detail", self.output.read_text())

    def test_publish_runs_after_each_verdict_and_hides_command_output(self) -> None:
        url = "https://gateway.example.org"
        for verdict, code in (("PASS", 0), ("FAIL", 1), ("ERROR", 2)):
            with self.subTest(verdict=verdict):
                self.report["overall"] = verdict
                self.save()
                invocation = self.root / "invocations"
                invocation.unlink(missing_ok=True)
                self.output.unlink(missing_ok=True)
                result = self.run_action(code, PLEASE_GATEWAY_URL_INPUT=url)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(invocation.read_text().splitlines(), ["run", "--at", "check", "publish", "--gateway-url", url])
                # The runner consumes add-mask as a workflow command, not as log text.
                self.assertEqual(
                    result.stdout.splitlines(), [f"::add-mask::{url}", "::error title=Same name::FAIL", "::error title=Same name::ERROR"]
                )
                self.assertNotIn(url, result.stderr)
                text = self.output.read_text()
                self.assertIn("Attestation delivery: **Accepted.**", text)
                self.assertIn(f"CLI aggregate outcome: **{verdict}**. CLI exit code: **{code}**.", text)
                self.assertNotIn(url, text)

    def test_context_reaches_run_and_publish_only_when_set(self) -> None:
        url = "https://gateway.example.org"
        self.save()
        contexts = self.root / "contexts"
        for env, expected in (
            ({"PLEASE_CONTEXT_INPUT": "linux-x64"}, ["run:linux-x64", "publish:linux-x64"]),
            ({"PLEASE_CONTEXT_INPUT": ""}, ["run:unset", "publish:unset"]),
            ({}, ["run:unset", "publish:unset"]),
        ):
            with self.subTest(env=env):
                contexts.unlink(missing_ok=True)
                result = self.run_action(0, PLEASE_GATEWAY_URL_INPUT=url, **env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(contexts.read_text().splitlines(), expected)

    def test_publish_failure_policy_preserves_governance_status_and_masks_url(self) -> None:
        self.save()
        url = "https://gateway.example.org/%0A\r\n::error::untrusted"
        for code, required, summarize, expected in (
            (0, "false", "true", 0),
            (0, "true", "true", 1),
            (2, "true", "true", 2),
            (0, "false", "false", 0),
        ):
            with self.subTest(code=code, required=required, summarize=summarize):
                self.output.unlink(missing_ok=True)
                result = self.run_action(
                    code, PLEASE_GATEWAY_URL_INPUT=url, PLEASE_PUBLISH_REQUIRED=required, PLEASE_SUMMARY=summarize, PUBLISH_RESULT="7"
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                mask, warning, *annotations = result.stdout.splitlines()
                self.assertEqual(mask, "::add-mask::https://gateway.example.org/%250A%0D%0A::error::untrusted")
                self.assertIn("::warning::Please Behave attestation delivery failed", warning)
                text = self.output.read_text()
                self.assertIn("Attestation delivery: **Failed.**", text)
                self.assertIn("exit status 7", text)
                self.assertEqual(f"CLI exit code: **{code}**" in text, summarize == "true")
                for output in (warning, *annotations, text, result.stderr):
                    self.assertNotIn("gateway.example.org", output)
                    self.assertNotIn("untrusted", output)

    def test_gateway_reason_and_request_id_reach_message_annotation_and_summary(self) -> None:
        self.save()
        url = "https://gateway.example.org"
        request_id = "123e4567-e89b-42d3-a456-426614174000"
        cases = (
            (
                f"rejected (reason=invalid_document request_id={request_id})",
                f"exit status 7; reason invalid_document; request id {request_id}).",
            ),
            ("rejected (reason=invalid_document)", "exit status 7; reason invalid_document)."),
            ("no suffix here", "exit status 7)."),
            ("rejected (reason=Invalid)", "exit status 7)."),
            (f"rejected (reason={'a' * 65})", "exit status 7)."),
            ("rejected (reason=bad-char)", "exit status 7)."),
            ("rejected (reason=ok request_id=not-a-uuid)", "exit status 7; reason ok)."),
            (f"first (reason=old)\nlast (reason=new request_id={request_id})\nlater line", f"reason new; request id {request_id})."),
            (f"first (reason=old)\nlast (reason=new request_id={request_id}) trailing", "reason old)."),
        )
        for stderr, expected in cases:
            for command, extra in (("publish", {}), ("register", {"PLEASE_REGISTER": "true"})):
                with self.subTest(stderr=stderr, command=command):
                    self.output.unlink(missing_ok=True)
                    result = self.run_action(
                        0, PLEASE_GATEWAY_URL_INPUT=url, GATEWAY_STDERR=stderr, PUBLISH_RESULT="7", REGISTER_RESULT="7", **extra
                    )
                    text = self.output.read_text()
                    self.assertIn(f"please {command} exited unsuccessfully (", text)
                    for output in (result.stdout, text):
                        self.assertIn(expected, output)
                    self.assertNotIn("(reason=", result.stdout + text)
                    self.assertNotIn(url, result.stdout.replace(f"::add-mask::{url}", "") + text + result.stderr)

    def test_hostile_gateway_stderr_only_relays_validated_values(self) -> None:
        self.save()
        url = "https://gateway.example.org"
        request_id = "123e4567-e89b-42d3-a456-426614174000"
        stderr = (
            "::error::forged\n::add-mask::secret\nline%0Abreak \x1b[31mred\x1b[0m\n"
            f"\x1b[31m{url} ::error::x (reason=invalid_document request_id={request_id})"
        )
        result = self.run_action(0, PLEASE_GATEWAY_URL_INPUT=url, GATEWAY_STDERR=stderr, PUBLISH_RESULT="7")
        text = self.output.read_text()
        self.assertIn(f"reason invalid_document; request id {request_id}", text)
        for output in (result.stdout.replace(f"::add-mask::{url}", ""), text, result.stderr):
            for forbidden in ("forged", "secret", "%0Abreak", "\x1b", url, "::error::x"):
                self.assertNotIn(forbidden, output)

    def test_publish_success_with_summary_disabled(self) -> None:
        self.save()
        result = self.run_action(PLEASE_GATEWAY_URL_INPUT="https://gateway.example.org", PLEASE_SUMMARY="false")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("publish", (self.root / "invocations").read_text().splitlines())
        self.assertFalse(self.output.exists())

    def test_publish_cannot_send_a_previous_report_if_run_saved_nothing(self) -> None:
        _ = (self.reports / "7.json").write_text(json.dumps(self.report))
        result = self.run_action(2, PLEASE_GATEWAY_URL_INPUT="https://gateway.example.org")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual((self.root / "invocations").read_text().splitlines(), ["run", "--at", "check"])
        self.assertIn("::warning::Please Behave attestation delivery failed", result.stdout)
        self.assertIn("The current invocation did not save an identifiable report.", self.output.read_text())

    def test_opt_in_registers_after_success_and_summarizes_even_when_run_summary_is_disabled(self) -> None:
        self.save()
        url = "https://gateway.example.org"
        result = self.run_action(
            PLEASE_GATEWAY_URL_INPUT=url,
            PLEASE_REGISTER="true",
            PLEASE_SUMMARY="false",
            REGISTER_OUTCOMES="created lint 1.0 (checks/<lint>)\nunchanged docs 2.0 (checks/docs)",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (self.root / "invocations").read_text().splitlines(),
            ["run", "--at", "check", "register", "--gateway-url", url, "publish", "--gateway-url", url],
        )
        text = self.output.read_text()
        self.assertIn("## Rule version registration", text)
        self.assertIn("created lint 1&#46;0 &#40;checks&#47;&#60;lint&#62;&#41;", text)
        self.assertIn("unchanged docs", text)
        self.assertNotIn("CLI aggregate outcome", text)
        self.assertEqual(
            result.stdout.splitlines(), [f"::add-mask::{url}", "::error title=Same name::FAIL", "::error title=Same name::ERROR"]
        )
        self.assertEqual(result.stderr, "")

    def test_register_only_summarizes_policy_outcomes_without_governance_configuration(self) -> None:
        self.reports.rmdir()
        self.reports.parent.rmdir()
        _ = (self.root / "policy.toml").write_text(
            'kind = "please-behave/policy"\nformat = 2\nversion = "2.8"\nclasses = {}\nassignments = []\n'
        )
        git_env = dict(self.env, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for args in (
            ["init", "--quiet"],
            ["add", "policy.toml"],
            ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "commit", "--quiet", "-m", "Add policy"],
        ):
            _ = subprocess.run(["git", *args], cwd=self.root, env=git_env, check=True, capture_output=True)
        url = "https://gateway.example.org"
        for outcome, status in (
            ("created", 0),
            ("unchanged", 0),
            ("conflict (content changed without a new version)", 2),
        ):
            with self.subTest(outcome=outcome):
                (self.root / "invocations").unlink(missing_ok=True)
                self.output.unlink(missing_ok=True)
                result = self.run_action(
                    GITHUB_EVENT_NAME="push",
                    PLEASE_EXECUTION_POINT_INPUT="",
                    PLEASE_GATEWAY_URL_INPUT=url,
                    PLEASE_REGISTER="true",
                    PLEASE_RUN="false",
                    PLEASE_SUMMARY="false",
                    REGISTER_OUTCOMES=f"{outcome} policy 2.8 (.)",
                    REGISTER_RESULT=str(status),
                )
                self.assertEqual(result.returncode, int(status != 0), result.stderr)
                self.assertEqual((self.root / "invocations").read_text().splitlines(), ["register", "--gateway-url", url])
                self.assertFalse(self.reports.parent.exists())
                text = self.output.read_text()
                self.assertEqual(text.count("## "), 1)
                self.assertIn("## Registration", text)
                self.assertIn(f"{outcome.split()[0]} ", text)
                self.assertIn("policy 2&#46;8 &#40;&#46;&#41;", text)
                self.assertNotIn("Attestation delivery", text)
                self.assertNotIn(url, text)
                if status:
                    self.assertIn("::error::Please Behave registration failed", result.stdout)
                    self.assertIn("content changed without a new version", text)
                    self.assertIn("exit status 2", text)
                self.assertEqual(result.stderr, "")

    def test_obsolete_publish_config_fails_with_migration_guidance(self) -> None:
        self.save()
        url = "https://gateway.example.org"
        for command, field in (("publish", "auth"), ("register", "key_env")):
            with self.subTest(command=command):
                self.output.unlink(missing_ok=True)
                result = self.run_action(
                    PLEASE_GATEWAY_URL_INPUT=url,
                    PLEASE_REGISTER="true",
                    PLEASE_PUBLISH_REQUIRED="false",
                    PLEASE_SUMMARY="false",
                    REJECT_PUBLISH_CONFIG=command,
                    OBSOLETE_FIELD=field,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn("::error::", result.stdout)
                for output in (result.stdout, self.output.read_text()):
                    self.assertIn("Remove auth and key_env from [publish]", output)
                    self.assertIn("id-token: write", output)
                    self.assertNotIn("Private diagnostic", output)
                self.assertEqual(result.stderr, "")

    def test_registration_conflict_and_transport_failure_fail_the_step_with_safe_output(self) -> None:
        self.save()
        url = "https://gateway.example.org"
        for outcomes in ("conflict (content changed without a new version) lint 1.0 (checks/lint)", ""):
            with self.subTest(outcomes=outcomes):
                self.output.unlink(missing_ok=True)
                result = self.run_action(
                    PLEASE_GATEWAY_URL_INPUT=url,
                    PLEASE_REGISTER="true",
                    REGISTER_OUTCOMES=outcomes,
                    REGISTER_RESULT="2",
                )
                self.assertEqual(result.returncode, 1)
                mask, error, *annotations = result.stdout.splitlines()
                self.assertEqual(mask, f"::add-mask::{url}")
                self.assertIn("::error::Please Behave rule registration failed", error)
                text = self.output.read_text()
                self.assertIn("please register exited unsuccessfully (exit status 2).", text)
                self.assertEqual("content changed without a new version" in text, bool(outcomes))
                self.assertIn("Attestation delivery: **Accepted.**", text)
                for output in (error, *annotations, text, result.stderr):
                    self.assertNotIn(url, output)
                    self.assertNotIn("synthetic-request-token", output)

    def test_failed_run_skips_registration_and_keeps_publishing(self) -> None:
        self.save()
        url = "https://gateway.example.org"
        result = self.run_action(2, PLEASE_GATEWAY_URL_INPUT=url, PLEASE_REGISTER="true")
        self.assertEqual(result.returncode, 2)
        self.assertEqual((self.root / "invocations").read_text().splitlines(), ["run", "--at", "check", "publish", "--gateway-url", url])
        self.assertNotIn("Rule version registration", self.output.read_text())

    def test_registration_requires_gateway_even_with_run_summary_disabled(self) -> None:
        result = self.run_action(PLEASE_REGISTER="true", PLEASE_SUMMARY="false")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.root / "invocations").read_text().splitlines(), ["run", "--at", "check"])
        self.assertIn("The gateway-url input is required when register is true.", self.output.read_text())

    def test_success_and_advisory_failure_use_cli_aggregate(self) -> None:
        self.plan()["scheduled"] = self.rules()[:2]
        self.report["results"] = self.results()[-2:]
        self.report["overall"] = "PASS"
        self.save()
        self.assertEqual(self.run_action().returncode, 0)
        self.assertIn("**PASS**", self.output.read_text())
        self.assertIn("FAIL (non-blocking)", self.output.read_text())

    def test_failed_checks_show_output_tail_and_annotate_output_head(self) -> None:
        self.rules()[1]["name"] = "Unit tests, backend: 100%"
        self.rules()[2]["name"] = "Browser tests"
        self.results()[-2].update(
            stdout={"text": "Failed test: test_checkout\r\n::warning::literal\n" + "middle\n" * 20 + "test_checkout: </pre><img>"},
            stderr={"text": "process exited 1", "truncated": True},
        )
        self.results()[-3]["reason"] = "Runner unavailable"
        self.save()
        for enabled in ("true", "false"):
            with self.subTest(summary=enabled):
                result = self.run_action(2, PLEASE_SUMMARY=enabled)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(
                    result.stdout.splitlines(),
                    [
                        (
                            "::error title=Unit tests%2C backend%3A 100%25::stdout:%0AFailed test: test_checkout"
                            "%0A::warning::literal%0Amiddle%0Astderr:%0Aprocess exited 1"
                        ),
                        "::error title=Browser tests::Runner unavailable",
                    ],
                )
                if enabled == "true":
                    text = self.output.read_text()
                    self.assertLess(text.index("2 of 5 rules failed: Unit tests"), text.index("| Plan | Status |"))
                    self.assertEqual(text.count("<details>"), 2)
                    self.assertLess(text.index("Description 4"), text.index("<details>"))
                    self.assertIn("test_checkout: &lt;/pre&gt;&lt;img&gt;", text)
                    self.assertIn("process exited 1\n… [CLI capture truncated]", text)
                    self.assertIn("Runner unavailable", text)
                    self.assertNotIn("Failed test: test_checkout", text)
                    self.output.unlink()
                else:
                    self.assertFalse(self.output.exists())

    def test_passing_check_output_does_not_add_failure_feedback(self) -> None:
        self.plan()["scheduled"] = self.rules()[:1]
        self.report["results"] = self.results()[-1:]
        self.results()[0]["stdout"] = {"text": "Output from a passing check"}
        self.report["overall"] = "PASS"
        self.save()
        result = self.run_action()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        text = self.output.read_text()
        self.assertIn("| 1/1 | PASS | Same name |", text)
        for unexpected in ("rules failed", "<details>", "Output from a passing check"):
            self.assertNotIn(unexpected, text)

    def test_external_id_is_hidden_and_unnamed_rules_use_short_id(self) -> None:
        identity = "git:" + "a" * 64 + ":rulesets/multi-point/security:1:secret-scan"
        self.rules()[0].update(id=identity, name="Secret scan")
        self.results()[-1]["id"] = identity
        unnamed = "git:" + "b" * 64 + ":rulesets/multi-point/security:1:sensitive-files"
        self.rules()[1].update(id=unnamed, name=None)
        self.results()[-2]["id"] = unnamed
        self.save()
        self.assertEqual(self.run_action().returncode, 0)
        text = self.output.read_text()
        self.assertIn("| PASS | Secret scan | Description 0 |", text)
        self.assertIn("| ❌ FAIL (non-blocking) | sensitive&#45;files | Description 1 |", text)
        self.assertNotIn("git&#58;", text)
        self.assertNotIn("technical ID", text)

    def test_generic_review_findings_trigger_skips_and_nonexecution_are_visible(self) -> None:
        rule = self.rules()[1]
        rule.update(kind="review", name="Project guidance")
        result = next(item for item in self.results() if item["id"] == rule["id"])
        result.update(
            kind="review",
            reason="Needs <clearer> guidance",
            findings=[{"path": "GUIDANCE.md", "line": 12, "message": "[unsafe](https://example.com) <img>"}],
        )
        self.plan()["omitted"] = [{"rule": {"id": "other", "kind": "review", "name": "Other review"}, "reason": "trigger_not_matched"}]
        for status in ("PASS", "FAIL", "ERROR", "NOT_RUN", "CANCELLED"):
            with self.subTest(status=status):
                result["status"] = status
                self.save()
                self.output.unlink(missing_ok=True)
                self.assertEqual(self.run_action(2).returncode, 2)
                text = self.output.read_text()
                self.assertIn(f"Project guidance — {status}", text)
                self.assertIn("Needs &#60;clearer&#62; guidance", text)
                self.assertIn("GUIDANCE&#46;md&#58;12", text)
                self.assertIn("&#91;unsafe&#93;", text)
                self.assertNotIn("<img>", text)
                self.assertIn("Other review: not selected because its change trigger did not match", text)

    def test_review_findings_are_bounded(self) -> None:
        self.rules()[0]["kind"] = "review"
        self.results()[-1].update(kind="review", findings=[{"message": f"finding {i}"} for i in range(21)])
        self.save()
        self.assertEqual(self.run_action().returncode, 0)
        text = self.output.read_text()
        self.assertIn("finding 19", text)
        self.assertNotIn("finding 20", text)
        self.assertIn("Findings truncated", text)

    def test_previous_report_is_never_rendered(self) -> None:
        _ = (self.reports / "7.json").write_bytes(b"previous report")
        for code in (0, 1, 2, 7, 126):
            result = self.run_action(code)
            self.assertEqual(result.returncode, code)
            self.assertIn("::warning::", result.stdout)
            self.assertNotIn("previous report", self.output.read_text())
            self.assertIn("saved no report", self.output.read_text())
            self.assertEqual((self.reports / "7.json").read_bytes(), b"previous report")
            self.assertEqual([entry.name for entry in self.reports.iterdir()], ["7.json"])

    def test_newest_new_report_is_rendered_and_repeated_calls_append(self) -> None:
        _ = (self.reports / "9.json").write_text("stale")
        _ = (self.reports / "10.json").write_text("stale")
        _ = self.output.write_text("Other tool\n")
        for point in ("check", "custom"):
            self.plan()["at"] = point
            self.save()
            self.assertEqual(self.run_action(1, PLEASE_EXECUTION_POINT_INPUT=point).returncode, 1)
        text = self.output.read_text()
        self.assertTrue(text.startswith("Other tool\n"))
        self.assertEqual(text.count("## Please Behave"), 2)
        self.assertIn("— check", text)
        self.assertIn("— custom", text)
        self.assertEqual((self.reports / "10.json").read_text(), "stale")
        self.assertEqual(obj(load(self.reports / "12.json")["plan"])["at"], "custom")

    def test_bad_reports_produce_diagnostics_and_preserve_exit(self) -> None:
        variants: list[object] = [None, [], {**self.report, "schema_version": 999}]
        for field, value in (("plan_schema_version", 99), ("at", "wrong")):
            report = copy.deepcopy(self.report)
            obj(report["plan"])[field] = value
            variants.append(report)
        report = copy.deepcopy(self.report)
        _ = objects(report["results"]).pop()
        variants.append(report)
        report = copy.deepcopy(self.report)
        objects(report["results"]).append(objects(report["results"])[0])
        variants.append(report)
        report = copy.deepcopy(self.report)
        objects(report["results"])[0]["blocking"] = False
        variants.append(report)
        report = copy.deepcopy(self.report)
        objects(report["results"])[0]["status"] = "SKIPPED"
        variants.append(report)
        report = copy.deepcopy(self.report)
        objects(obj(report["plan"])["scheduled"])[0]["id"] = "unknown"
        variants.append(report)
        for report in variants:
            with self.subTest(report=report):
                _ = self.fixture.write_text("{broken" if report is None else json.dumps(report))
                self.output.unlink(missing_ok=True)
                self.assertEqual(self.run_action(7).returncode, 7)
                self.assertIn("Summary unavailable", self.output.read_text())
                self.assertNotIn("| Plan |", self.output.read_text())

    def test_empty_plan_and_unsuccessful_exit_cannot_claim_success(self) -> None:
        self.save({**self.report, "overall": "PASS", "results": [], "plan": {"plan_schema_version": 1, "at": "check", "scheduled": []}})
        self.assertEqual(self.run_action(2).returncode, 2)
        text = self.output.read_text()
        self.assertIn("No rules were scheduled", text)
        self.assertIn("Invocation exited unsuccessfully", text)

    def test_disabled_summary_does_not_annotate_stale_reports(self) -> None:
        _ = (self.reports / "1.json").write_text("stale")
        result = self.run_action(7, PLEASE_SUMMARY="false")
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, "")
        self.assertEqual([entry.name for entry in self.reports.iterdir()], ["1.json"])
        self.assertFalse(self.output.exists())

    def test_symlinked_report_directory_and_append_failures_do_not_change_exit(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.reports.rmdir()
        self.reports.symlink_to(elsewhere)
        self.save()
        result = self.run_action(1)
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot be read", self.output.read_text())
        self.reports.unlink()
        self.reports.mkdir()
        for code in (0, 2, 7):
            result = self.run_action(code, GITHUB_STEP_SUMMARY=str(self.root))
            self.assertEqual(result.returncode, code)
            self.assertIn("could not append", result.stdout)

    def test_rendering_failure_is_diagnostic_and_original_exit_is_retained(self) -> None:
        self.save()
        with patch.dict(os.environ, self.env), patch.object(module, "report_feedback", side_effect=ValueError("render failed")):
            previous = Path.cwd()
            try:
                os.chdir(self.root)
                self.assertEqual(summary.main(), 0)
            finally:
                os.chdir(previous)
        self.assertIn("render failed", self.output.read_text())

    def test_escaping_and_byte_limit(self) -> None:
        escaped = summary.escape("<img>|[link](url)\n@user & `code`")
        self.assertIn("&#60;img&#62;&#124;&#91;link&#93;", escaped)
        self.assertIn("&#64;user", escaped)
        self.assertNotIn("\n", escaped)
        self.rules()[0].update(name="<img>|[link](url)\n@user", description="🦊" * 2000)
        self.save()
        _ = self.output.write_text("x" * (summary.SUMMARY_BYTES - 4000))
        self.assertEqual(self.run_action().returncode, 0)
        text = self.output.read_text()
        self.assertNotIn("<img>", text)
        self.assertNotIn("[link](url)", text)
        self.assertLessEqual(self.output.stat().st_size, summary.SUMMARY_BYTES)
        self.assertIn("truncated", text)


if __name__ == "__main__":
    _ = unittest.main()
