"""Verify real composite Action outcomes and captured step summaries."""

import html
import os
import sys
from pathlib import Path


def verify(root: Path, passing_outcome: str, passing_conclusion: str, failing_outcome: str, failing_conclusion: str) -> None:
    if (passing_outcome, passing_conclusion) != ("success", "success"):
        message = f"Expected successful Action invocation; got {passing_outcome}/{passing_conclusion}."
        raise ValueError(message)
    # outcome precedes continue-on-error; conclusion includes its effect.
    if (failing_outcome, failing_conclusion) != ("failure", "success"):
        message = f"Expected tolerated Action failure; got {failing_outcome}/{failing_conclusion}."
        raise ValueError(message)
    for point, context in (("summary-first", "e2e"), ("summary-second", "unset")):
        if (root / f"{point}.context").read_text() != context:
            message = f"Expected PLEASE_CONTEXT {context!r} for {point}."
            raise ValueError(message)
    for point, outcome, code in (("summary-first", "PASS", 0), ("summary-second", "FAIL", 1)):
        text = (root / f"{point}.md").read_text()
        expected = (f"— {point}", f"**{outcome}**", f"CLI exit code: **{code}**", "| 1/1 |", "Hosted composite summary acceptance")
        if text.count("## Please Behave") != 1 or not all(value in html.unescape(text) for value in expected):
            message = f"Unexpected summary content for {point}:\n{text}"
            raise ValueError(message)
        other = "summary-second" if point == "summary-first" else "summary-first"
        if f"— {other}" in html.unescape(text):
            message = f"Summary for {point} contains another invocation's heading."
            raise ValueError(message)


if __name__ == "__main__":
    try:
        verify(
            Path(os.environ["RUNNER_TEMP"]),
            os.environ["PASSING_OUTCOME"],
            os.environ["PASSING_CONCLUSION"],
            os.environ["FAILING_OUTCOME"],
            os.environ["FAILING_CONCLUSION"],
        )
        print("Action E2E passed: success and expected failure observed; independent summaries verified.")
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"Action E2E failed: {error}")
