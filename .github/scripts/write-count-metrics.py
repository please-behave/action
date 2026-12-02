"""Write lines of code and the unittest count as metrics for the Statistics workflow."""

import json
import re
import sys
from pathlib import Path
from typing import cast

EXPECTED_ARGUMENTS = 4

type SccReport = list[dict[str, str | int]]


def lines_of_code(scc_report: SccReport) -> int:
    return sum(int(language["Code"]) for language in scc_report)


def test_count(log: str) -> int:
    ran = re.search(r"^Ran (\d+) tests? in ", log, re.MULTILINE)
    if not ran or not re.search(r"^OK\b", log, re.MULTILINE):
        message = "The unittest log does not show a successful run"
        raise ValueError(message)
    return int(ran.group(1))


def write_metrics(scc_path: Path, log_path: Path, output_dir: Path) -> None:
    metrics = {
        "loc": ("LOC", "loc", lines_of_code(cast("SccReport", cast("object", json.loads(scc_path.read_text(encoding="utf-8")))))),
        "tests": ("tests", "tests", test_count(log_path.read_text(encoding="utf-8"))),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for metric_id, (label, kind, value) in metrics.items():
        metric = {"id": metric_id, "label": label, "value": value, "kind": kind, "badge": True}
        _ = (output_dir / f"{metric_id}.json").write_text(json.dumps(metric, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    if len(argv) != EXPECTED_ARGUMENTS:
        print("Usage: write-count-metrics.py <scc.json> <unittest.log> <output-dir>", file=sys.stderr)
        return 2
    write_metrics(Path(argv[1]), Path(argv[2]), Path(argv[3]))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(2)
