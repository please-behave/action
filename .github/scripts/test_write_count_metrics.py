import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, final

ROOT = Path(__file__).resolve().parents[2]


class CountMetricsModule(Protocol):
    def write_metrics(self, scc_path: Path, log_path: Path, output_dir: Path) -> None: ...

    def test_count(self, log: str) -> int: ...


def load_module(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    if spec is None or spec.loader is None:
        message = f"{relative} cannot be loaded"
        raise ImportError(message)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


count_metrics = cast("CountMetricsModule", cast("object", load_module("count_metrics", ".github/scripts/write-count-metrics.py")))

SCC = [{"Name": "Python", "Code": 1200}, {"Name": "Shell", "Code": 34}]
LOG = "..........\n----------------------------------------------------------------------\nRan 42 tests in 1.234s\n\nOK\n"


@final
class WriteCountMetricsTest(unittest.TestCase):
    def test_writes_lines_of_code_and_test_counts_as_badge_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _ = (root / "scc.json").write_text(json.dumps(SCC), encoding="utf-8")
            _ = (root / "unittest.log").write_text(LOG, encoding="utf-8")
            count_metrics.write_metrics(root / "scc.json", root / "unittest.log", root / "out")
            loc = cast("object", json.loads((root / "out" / "loc.json").read_text()))
            tests = cast("object", json.loads((root / "out" / "tests.json").read_text()))
        self.assertEqual(loc, {"id": "loc", "label": "LOC", "value": 1234, "kind": "loc", "badge": True})
        self.assertEqual(tests, {"id": "tests", "label": "tests", "value": 42, "kind": "tests", "badge": True})

    def test_counts_a_single_test(self) -> None:
        self.assertEqual(count_metrics.test_count("Ran 1 test in 0.001s\n\nOK\n"), 1)

    def test_rejects_a_failed_run(self) -> None:
        with self.assertRaises(ValueError):
            _ = count_metrics.test_count("Ran 3 tests in 0.1s\n\nFAILED (failures=1)\n")

    def test_rejects_a_log_without_a_summary(self) -> None:
        with self.assertRaises(ValueError):
            _ = count_metrics.test_count("")


if __name__ == "__main__":
    _ = unittest.main()
