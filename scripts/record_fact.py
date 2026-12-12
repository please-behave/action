"""Shared delivery of recorded facts with the CLI and reporting in the Job Summary."""

import os
import subprocess
from collections.abc import Callable

from summary import OBSOLETE_PUBLISH_CONFIG, append_summary, command_data, exit_failure, gateway_details, obsolete_publish_config, warning


def with_details(message: str, stderr: str) -> str:
    details = gateway_details(stderr)
    return f"{message.removesuffix('.')} ({'; '.join(details)})." if details else message


def run(command: list[str], outcomes: dict[str, str], failures: dict[str, tuple[str, str]]) -> tuple[str | None, str | None]:
    """Return (outcome, failure); only known stdout lines and stderr markers are reported."""
    try:
        # Diagnostics may contain the secret origin, so only known outcomes are reported.
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", check=False)
    except (OSError, ValueError):
        return None, f"Unable to start {' '.join(command[:3])}."
    if obsolete_publish_config(result):
        return None, OBSOLETE_PUBLISH_CONFIG
    outcome = next((outcomes[line] for line in result.stdout.splitlines() if line in outcomes), None)
    if result.returncode == 0 and outcome:
        return outcome, None
    for marker, (label, message) in failures.items():
        if marker in result.stderr:
            return label, with_details(message, result.stderr)
    return None, exit_failure(" ".join(command[:3]), result)


def report(fact: str, heading: str, record: Callable[[str], tuple[str | None, str | None]]) -> int:
    """Record through `record(gateway_url)` and return the step's exit code."""
    gateway_url = os.environ.pop("PLEASE_GATEWAY_URL_INPUT", "")
    if gateway_url:
        print(f"::add-mask::{command_data(gateway_url)}", flush=True)
    failure = None
    if not gateway_url:
        print(f"::notice::Please Behave {fact} not recorded: gateway-url is empty.", flush=True)
        line = f"{fact.capitalize()} recording skipped: the gateway-url input is empty."
    else:
        outcome, failure = record(gateway_url)
        line = f"{fact.capitalize()} recording: **{outcome or 'Failed'}.**" + (f" {failure}" if failure else "")
        if failure:
            level = "error" if failure == OBSOLETE_PUBLISH_CONFIG else "warning"
            print(f"::{level}::Please Behave {fact} recording failed. {command_data(failure)}", flush=True)
    try:
        append_summary([heading, line + "\n\n"])
    except (OSError, ValueError, KeyError) as error:
        warning(f"could not append GITHUB_STEP_SUMMARY: {error}")
    required = failure == OBSOLETE_PUBLISH_CONFIG or os.environ.get("PLEASE_PUBLISH_REQUIRED") == "true"
    return 1 if failure and required else 0
