import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, final

ROOT = Path(__file__).resolve().parents[2]


class CoverageMetricsModule(Protocol):
    def write_metrics(self, report_path: Path, output_dir: Path) -> None: ...


def load_module(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    if spec is None or spec.loader is None:
        message = f"{relative} cannot be loaded"
        raise ImportError(message)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


coverage_metrics = cast(
    "CoverageMetricsModule", cast("object", load_module("coverage_metrics", ".github/scripts/write-coverage-metrics.py"))
)


@final
class WriteCoverageMetricsTest(unittest.TestCase):
    def run_with(self, report: dict[str, dict[str, float]] | None) -> dict[str, object]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if report is not None:
                _ = (root / "coverage.json").write_text(json.dumps(report), encoding="utf-8")
            coverage_metrics.write_metrics(root / "coverage.json", root / "out")
            return cast("dict[str, object]", json.loads((root / "out" / "coverage.json").read_text()))

    def test_writes_the_report_total_as_badge_metric(self) -> None:
        result = self.run_with({"totals": {"percent_covered": 87.3456}})
        self.assertEqual(result, {"id": "coverage", "label": "coverage", "value": 87.35, "kind": "percent", "badge": True})

    def test_writes_null_without_a_report(self) -> None:
        self.assertIsNone(self.run_with(None)["value"])

    def test_rejects_a_report_without_totals(self) -> None:
        with self.assertRaises(KeyError):
            _ = self.run_with({})


if __name__ == "__main__":
    _ = unittest.main()
