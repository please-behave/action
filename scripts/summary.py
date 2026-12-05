"""Run governance, optionally register rule versions and publish the report, and summarize the results."""

import html
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import cast

STATUSES = {"PASS", "FAIL", "ERROR", "NOT_RUN", "CANCELLED"}
SUMMARY_BYTES = 900 * 1024
REPORT_BYTES = 32 * 1024 * 1024
REPORT_NAME = re.compile(r"([1-9][0-9]*)\.json")
MAX_FIELD_CHARACTERS = 512
MAX_FINDINGS = 20
REPORTS = Path(".please/reports")
OBSOLETE_PUBLISH_CONFIG = (
    "Remove auth and key_env from [publish] in .please/config.toml. Grant the GitHub Actions job id-token: write for GitHub OIDC."
)


type Json = dict[str, object]


def command_data(value: object) -> str:
    # Annotation commands must not receive unescaped report/environment content.
    return str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def warning(message: object) -> None:
    print(f"::warning::Please Behave summary: {command_data(message)}", flush=True)


def escape(value: object) -> str:
    text = str(value)
    if len(text) > MAX_FIELD_CHARACTERS:
        text = text[:MAX_FIELD_CHARACTERS] + "… [truncated]"
    text = " ".join(text.split())
    # Encode punctuation as entities so Markdown, HTML, links and mentions are inert.
    return "".join(html.escape(c, quote=True) if c.isalnum() or c == " " else f"&#{ord(c)};" for c in text)


def require(condition: object, message: object) -> None:
    if not condition:
        raise ValueError(message)


def as_object(value: object, message: str) -> Json:
    require(isinstance(value, dict), message)
    return cast("Json", value)


def as_list(value: object, message: str) -> list[object]:
    require(isinstance(value, list), message)
    return cast("list[object]", value)


def as_text(value: object, message: str) -> str:
    require(isinstance(value, str), message)
    return cast("str", value)


def rule_name(rule: Json) -> str:
    name = rule.get("name")
    if isinstance(name, str) and name:
        return name
    return as_text(rule.get("id"), "invalid rule identity").rsplit(":", 1)[-1]


def has_schema(value: Json, key: str) -> bool:
    return type(value.get(key)) is int and value[key] in (0, 1)


def is_int(value: object) -> bool:
    return type(value) is int


def validate_rules(plan: Json) -> dict[str, Json]:
    scheduled: dict[str, Json] = {}
    for item in as_list(plan.get("scheduled"), "missing scheduled rules or results"):
        rule = as_object(item, "invalid scheduled rule")
        identity = rule.get("id")
        require(isinstance(identity, str) and identity and identity not in scheduled, "missing or duplicate scheduled rule identity")
        require(
            rule.get("kind") in {"check", "review"}
            and isinstance(rule.get("description"), str)
            and (rule.get("name") is None or isinstance(rule["name"], str))
            and type(rule.get("blocking")) is bool,
            "invalid scheduled rule metadata",
        )
        scheduled[cast("str", identity)] = rule
    return scheduled


def validate_results(results: list[object], scheduled: dict[str, Json]) -> tuple[dict[str, Json], list[Json]]:
    matched: dict[str, Json] = {}
    integrity: list[Json] = []
    for item in results:
        result = as_object(item, "invalid result")
        identity = result.get("id")
        require(isinstance(identity, str) and identity, "missing result identity")
        identity = cast("str", identity)
        duration = result.get("duration_ms")
        require(
            result.get("status") in STATUSES
            and type(result.get("blocking")) is bool
            and is_int(duration)
            and cast("int", duration) >= 0
            and isinstance(result.get("reason"), str),
            "invalid result metadata",
        )
        if result.get("kind") == "integrity":
            require(identity not in scheduled and identity not in {r["id"] for r in integrity}, "duplicate integrity identity")
            integrity.append(result)
        else:
            require(identity in scheduled and identity not in matched, "unexpected or duplicate rule result")
            rule = scheduled[identity]
            require(
                result.get("kind") == rule["kind"] and result["blocking"] == rule["blocking"],
                "result does not correspond to scheduled rule",
            )
            matched[identity] = result
    return matched, integrity


def validate(report: object, point: str) -> tuple[list[Json], dict[str, Json], list[Json]]:
    data = as_object(report, "report must be an object")
    require(has_schema(data, "schema_version"), "unsupported report schema (expected 0 or 1); select a compatible CLI release")
    plan = as_object(data.get("plan"), "unsupported plan schema (expected 0 or 1)")
    require(has_schema(plan, "plan_schema_version"), "unsupported plan schema (expected 0 or 1)")
    require(plan.get("at") == point, "report execution point does not match this invocation")
    require(data.get("repository") == str(Path.cwd().resolve()), "report repository does not match")
    require(data.get("overall") in {"PASS", "FAIL", "ERROR"}, "invalid aggregate outcome")
    rules = plan.get("scheduled")
    results = data.get("results")
    require(isinstance(rules, list) and isinstance(results, list), "missing scheduled rules or results")
    scheduled = validate_rules(plan)
    matched, integrity = validate_results(cast("list[object]", results), scheduled)
    require(set(matched) == set(scheduled), "incomplete scheduled rule results")
    return [as_object(rule, "invalid scheduled rule") for rule in cast("list[object]", rules)], matched, integrity


def rules_table(rules: list[Json], results: dict[str, Json]) -> list[str]:
    if not rules:
        return ["No rules were scheduled for this execution point.\n\n"]
    lines = ["| Plan | Status | Rule name | Description | Duration |\n| --- | --- | --- | --- | --- |\n"]
    for index, rule in enumerate(rules, 1):
        result = results[as_text(rule["id"], "invalid rule identity")]
        enforcement = "" if rule["blocking"] else " (non-blocking)"
        cells = [f"{index}/{len(rules)}", f"{result['status']}{enforcement}", escape(rule_name(rule)), escape(rule["description"])]
        lines.append(f"| {' | '.join(cells)} | {result['duration_ms']} ms |\n")
    lines.append("\nNon-blocking results do not replace the CLI aggregate outcome; configuration errors can still block.\n\n")
    return lines


def review_details(rules: list[Json], results: dict[str, Json]) -> list[str]:
    reviews = [rule for rule in rules if rule["kind"] == "review"]
    if not reviews:
        return []
    lines = ["### Review details\n\n"]
    for rule in reviews:
        result = results[as_text(rule["id"], "invalid rule identity")]
        lines.append(f"#### {escape(rule_name(rule))} — {result['status']}\n\n{escape(result['reason'])}\n\n")
        findings = as_list(result.get("findings", []), "invalid review findings")
        for item in findings[:MAX_FINDINGS]:
            finding = as_object(item, "invalid review finding")
            require(isinstance(finding.get("message"), str), "invalid review finding")
            location = finding.get("path") or "No source location"
            if finding.get("line") is not None:
                location = f"{location}:{finding['line']}"
            lines.append(f"- {escape(location)}: {escape(finding['message'])}\n")
        if len(findings) > MAX_FINDINGS:
            lines.append("\nFindings truncated; consult the saved CLI report.\n")
    return lines


def omitted_reviews(report: object) -> list[str]:
    plan = as_object(as_object(report, "report must be an object")["plan"], "invalid plan")
    lines: list[str] = []
    for entry in as_list(plan.get("omitted", []), "invalid omitted rules"):
        item = as_object(entry, "invalid omitted rule")
        rule = as_object(item.get("rule"), "invalid omitted rule")
        if rule.get("kind") == "review" and item.get("reason") == "trigger_not_matched":
            require(isinstance(rule.get("id"), str), "invalid omitted review identity")
            lines.append(f"\nReview {escape(rule_name(rule))}: not selected because its change trigger did not match.\n")
    return lines


def render(report: object, point: str, code: int, elapsed: float) -> list[str]:
    rules, results, integrity = validate(report, point)
    data = as_object(report, "report must be an object")
    lines = [
        f"\n## Please Behave — {escape(point)}\n\n",
        f"CLI aggregate outcome: **{data['overall']}**. CLI exit code: **{code}**.\n\n",
        f"Total CLI execution duration: {elapsed:.3f} s (wall clock).\n\n",
    ]
    if code != 0:
        lines.append("**Invocation exited unsuccessfully.** The saved CLI aggregate outcome is shown above.\n\n")
    lines.extend(rules_table(rules, results))
    lines.extend(review_details(rules, results))
    lines.extend(omitted_reviews(report))
    if integrity:
        lines.append("### Integrity diagnostics\n\n")
        lines.extend(f"- {escape(result['id'])}: **{result['status']}** — {escape(result['reason'])}\n" for result in integrity)
    return lines


def append_summary(lines: list[str]) -> None:
    target = Path(os.environ["GITHUB_STEP_SUMMARY"])
    available = SUMMARY_BYTES - (target.stat().st_size if target.exists() else 0)
    suffix = "\n\nSummary truncated to fit the Job Summary limit; consult the saved CLI report.\n"
    output: list[str] = []
    used = len(suffix.encode())
    for line in lines:
        size = len(line.encode())
        if used + size > available:
            output.append(suffix)
            warning("output truncated; consult the saved CLI reports in .please/reports for complete results")
            break
        output.append(line)
        used += size
    require(available >= len(suffix.encode()), "step summary is already full; use the CLI logs/report")
    with target.open("a", encoding="utf-8") as stream:
        _ = stream.write("".join(output))


def saved_numbers(directory: Path) -> set[int]:
    for component in (directory.parent, directory):
        require(not component.is_symlink(), "report directory is symlinked")
    if not directory.exists():
        return set()
    require(directory.is_dir(), "report directory is not a directory")
    return {int(match[1]) for entry in directory.iterdir() if (match := REPORT_NAME.fullmatch(entry.name))}


def current_report(directory: Path, previous: set[int], diagnostic: object, *, publishing: bool) -> Path:
    require(diagnostic is None, diagnostic)
    saved = saved_numbers(directory)
    created = saved - previous
    require(created, "current invocation saved no report")
    number = max(created)
    if publishing:
        require(number == max(saved), "newest report predates the current invocation")
    slot = directory / f"{number}.json"
    require(not slot.is_symlink() and slot.is_file(), "current invocation saved no regular report")
    return slot


def run_summary(slot: Path | None, diagnostic: object, point: str, code: int, elapsed: float) -> list[str]:
    try:
        require(diagnostic is None, diagnostic)
        require(slot is not None, "current invocation saved no report")
        with cast("Path", slot).open("rb") as stream:
            data = stream.read(REPORT_BYTES + 1)
        require(len(data) <= REPORT_BYTES, "report exceeds summary reader size limit")
        report = cast("object", json.loads(data))
        return render(report, point, code, elapsed)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        warning(f"{error}; inspect CLI logs and .please/reports")
        return [f"\n## Please Behave — {escape(point)}\n\n", f"CLI exit code: **{code}**. Summary unavailable: {escape(error)}.\n"]


def obsolete_publish_config(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode != 0 and "in [publish]; remove auth and key_env." in result.stderr


def publish(gateway_url: str, slot: Path | None) -> str | None:
    if slot is None:
        return "The current invocation did not save an identifiable report."
    try:
        # CLI or transport diagnostics may contain the secret origin.
        result = subprocess.run(
            ["please", "publish", "--gateway-url", gateway_url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (OSError, ValueError):
        return "Unable to start please publish."
    if obsolete_publish_config(result):
        return OBSOLETE_PUBLISH_CONFIG
    if result.returncode != 0:
        return f"please publish exited unsuccessfully (exit status {result.returncode})."
    return None


def register(gateway_url: str) -> tuple[list[str], str | None]:
    lines = ["\n## Rule version registration\n\n"]
    if not gateway_url:
        return lines, "The gateway-url input is required when register is true."
    try:
        result = subprocess.run(
            ["please", "register", "--gateway-url", gateway_url],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except (OSError, ValueError):
        return lines, "Unable to start please register."
    if obsolete_publish_config(result):
        return lines, OBSOLETE_PUBLISH_CONFIG
    # The CLI emits outcomes on stdout and diagnostics on stderr. Only render
    # outcome lines as inert Markdown, since they contain local rule paths.
    lines.extend(
        f"- {escape(outcome.replace(gateway_url, '[redacted]'))}\n"
        for outcome in result.stdout.splitlines()
        if outcome.startswith(("created ", "unchanged ", "conflict ")) or outcome == "No rule directories to register."
    )
    lines.append("\n")
    error = f"please register exited unsuccessfully (exit status {result.returncode})." if result.returncode else None
    return lines, error


def execute(point: str) -> tuple[int, float]:
    command = ["please", "run", "--at", point]
    if os.environ.get("PLEASE_CHECKS_ONLY", "false") == "true":
        command.append("--checks-only")
    start = time.monotonic()
    try:
        code = subprocess.run(command, check=False).returncode
        if code < 0:
            code = 128 - code
    except OSError as error:
        print(f"::error::Unable to execute Please Behave: {error}", flush=True)
        code = 127 if isinstance(error, FileNotFoundError) else 126
    return code, time.monotonic() - start


def write_summary(lines: list[str]) -> None:
    try:
        if lines:
            append_summary(lines)
    except (OSError, ValueError, KeyError) as error:
        warning(f"could not append GITHUB_STEP_SUMMARY: {error}; inspect CLI logs/report")


def register_if_requested(code: int, gateway_url: str) -> tuple[list[str], str | None]:
    if code != 0 or os.environ.get("PLEASE_REGISTER") != "true":
        return [], None
    lines, error = register(gateway_url)
    if error:
        lines.append(f"**Failed.** {error}\n\n")
        print(f"::error::Please Behave rule registration failed. {error}", flush=True)
    return lines, error


def main() -> int:
    point = os.environ["PLEASE_EXECUTION_POINT_INPUT"]
    summarize = os.environ.get("PLEASE_SUMMARY", "true") == "true"
    gateway_url = os.environ.pop("PLEASE_GATEWAY_URL_INPUT", "")
    if gateway_url:
        print(f"::add-mask::{command_data(gateway_url)}", flush=True)
    directory = Path.cwd() / REPORTS
    previous: set[int] = set()
    diagnostic: object = None
    try:
        previous = saved_numbers(directory)
    except (OSError, ValueError) as error:
        diagnostic = f"Saved report numbers cannot be read: {error}. Current results cannot be identified safely."
        if summarize:
            warning(diagnostic)
    code, elapsed = execute(point)

    registration_lines, registration_error = register_if_requested(code, gateway_url)

    slot = None
    try:
        slot = current_report(directory, previous, diagnostic, publishing=bool(gateway_url))
    except (OSError, ValueError) as error:
        diagnostic = error

    delivery_error = publish(gateway_url, slot) if gateway_url else None
    if delivery_error:
        level = "error" if delivery_error == OBSOLETE_PUBLISH_CONFIG else "warning"
        print(f"::{level}::Please Behave attestation delivery failed. {delivery_error}", flush=True)

    lines = registration_lines
    if summarize:
        lines.extend(run_summary(slot, diagnostic, point, code, elapsed))
    if delivery_error:
        lines.insert(0, f"\nAttestation delivery: **Failed.** {delivery_error}\n\n")
    elif gateway_url and summarize:
        lines.insert(0, "\nAttestation delivery: **Accepted.**\n\n")
    write_summary(lines)
    delivery_required = delivery_error == OBSOLETE_PUBLISH_CONFIG or os.environ.get("PLEASE_PUBLISH_REQUIRED") == "true"
    if code == 0 and (registration_error or (delivery_error and delivery_required)):
        return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
