"""Offline tests of the hosted E2E result verifier, run through Please Behave."""

import importlib.util
import itertools
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, final, override

ROOT = Path(__file__).resolve().parents[2]


class E2EModule(Protocol):
    def verify(self, root: Path, passing_outcome: str, passing_conclusion: str, failing_outcome: str, failing_conclusion: str) -> None: ...


def load_module(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    if spec is None or spec.loader is None:
        message = f"{relative} cannot be loaded"
        raise ImportError(message)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


e2e = cast("E2EModule", cast("object", load_module("action_e2e", ".github/scripts/check-action-e2e.py")))


@final
class ActionE2ETests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest", /) -> None:
        super().__init__(method_name)
        self.root = Path()

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for point, status, code in (("summary-first", "PASS", 0), ("summary-second", "FAIL", 1)):
            heading = f"## Please Behave — {point.replace('-', '&#45;')}"
            outcome = f"CLI aggregate outcome: **{status}**. CLI exit code: **{code}**."
            _ = (self.root / f"{point}.md").write_text(f"{heading}\n{outcome}\n| 1/1 | Hosted composite summary acceptance |\n")
            _ = (self.root / f"{point}.context").write_text("e2e" if point == "summary-first" else "unset")

    def test_only_expected_raw_and_effective_outcomes_pass(self) -> None:
        expected = ("success", "success", "failure", "success")
        for observed in itertools.product(("success", "failure", "skipped", "cancelled", ""), repeat=4):
            with self.subTest(observed=observed):
                if observed == expected:
                    e2e.verify(self.root, *observed)
                else:
                    with self.assertRaises(ValueError):
                        e2e.verify(self.root, *observed)

    def test_unexpected_context_fails(self) -> None:
        for point, value in (("summary-first", "unset"), ("summary-first", ""), ("summary-second", "e2e")):
            with self.subTest(point=point, value=value):
                _ = (self.root / f"{point}.context").write_text(value)
                with self.assertRaises(ValueError):
                    e2e.verify(self.root, "success", "success", "failure", "success")

    def test_missing_or_incorrect_summary_fails(self) -> None:
        file = self.root / "summary-second.md"
        original = file.read_text()
        for before, after in (
            ("**FAIL**", "**PASS**"),
            ("**1**", "**2**"),
            ("| 1/1 |", ""),
            ("Hosted composite summary acceptance", ""),
            ("summary&#45;second", "summary&#45;first"),
            ("## Please Behave", "## Please Behave\n## Please Behave"),
        ):
            with self.subTest(before=before):
                _ = file.write_text(original.replace(before, after))
                with self.assertRaises(ValueError):
                    e2e.verify(self.root, "success", "success", "failure", "success")
        file.unlink()
        with self.assertRaises(FileNotFoundError):
            e2e.verify(self.root, "success", "success", "failure", "success")
