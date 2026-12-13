"""Offline regression tests for metadata and documentation contradictions."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import final, override

ROOT = Path(__file__).resolve().parents[4]


@final
class RepositoryTests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest", /) -> None:
        super().__init__(method_name)
        self.root = Path()

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("action.yml", "README.md", "CONTRIBUTING.md", "LICENSE", "package.json", "package-lock.json"):
            _ = shutil.copy2(ROOT / name, self.root / name)
        for name in (".github", "docs"):
            _ = shutil.copytree(ROOT / name, self.root / name)

    def check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["node", str(Path(__file__).resolve().with_name("check.mjs"))],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_current_contract(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_contradictions_fail(self) -> None:
        cases = [
            ("action.yml", "using: composite", "using: node24"),
            ("README.md", "| `summary` | No | `'true'` |", "| `summary` | No | `'false'` |"),
            ("README.md", "| No | `check` |", "| No | `other` |"),
            ("package-lock.json", '"node": ">=26 <27"', '"node": ">=24 <27"'),
            (".github/workflows/release.yml", "  workflow_dispatch:", "  push:"),
            (".github/workflows/release.yml", "        check (ubuntu-24.04-arm) / Check\n", ""),
            (".github/workflows/ci.yml", "os: [ubuntu-24.04, ubuntu-24.04-arm]", "os: [ubuntu-24.04]"),
            (
                ".github/workflows/release.yml",
                "      - name: Verify complete release candidate evidence",
                "      - uses: ./\n      - name: Verify complete release candidate evidence",
            ),
            (
                ".github/workflows/release.yml",
                "      - name: Publish semantic Action release",
                "      - run: please sync --yes\n      - name: Publish semantic Action release",
            ),
            ("README.md", "](LICENSE)", "](MISSING)"),
        ]
        for name, before, after in cases:
            with self.subTest(name=name):
                file = self.root / name
                original = file.read_text()
                self.assertIn(before, original)
                _ = file.write_text(original.replace(before, after))
                self.assertEqual(self.check().returncode, 1)
                _ = file.write_text(original)

    def test_a_missing_file_is_a_technical_error(self) -> None:
        (self.root / "action.yml").unlink()
        self.assertEqual(self.check().returncode, 2)
