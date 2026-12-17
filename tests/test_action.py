"""Offline tests of the public Action installer and its execution command."""

import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import final, override

ROOT = Path(__file__).resolve().parents[1]


@final
class ActionTests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest", /) -> None:
        super().__init__(method_name)
        self.root = Path()
        self.tools = Path()
        self.assets = Path()
        self.path_file = Path()
        self.env: dict[str, str] = {}

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.path_file = self.root / "github-path"
        self.env = dict(
            os.environ,
            PATH=str(self.tools) + os.pathsep + os.environ["PATH"],
            RUNNER_TEMP=str(self.root),
            RUNNER_OS="Linux",
            RUNNER_ARCH="X64",
            GITHUB_EVENT_NAME="",
            PLEASE_VERSION="v1.2.3",
            PLEASE_RUN="false",
            PLEASE_SUMMARY="true",
            ACTION_DIRECTORY=str(ROOT),
            GITHUB_STEP_SUMMARY=str(self.root / "summary"),
            GITHUB_PATH=str(self.path_file),
            ASSETS=str(self.assets),
            DOWNLOADS=str(self.root / "downloads"),
            INVOCATION=str(self.root / "invocation"),
        )
        curl = self.tools / "curl"
        _ = curl.write_text(
            '#!/bin/bash\nset -eu\nurl="${@: -3:1}"\nprintf "%s\\n" "$url" >> "$DOWNLOADS"\ncp "$ASSETS/${url##*/}" "${@: -1}"\n'
        )
        curl.chmod(0o755)
        self.archive("x86_64-unknown-linux-musl")

    def archive(self, target: str, version: str = "v1.2.3", member: str = "please", kind: bytes = tarfile.REGTYPE) -> None:
        name = f"please-{version}-{target}"
        data = b'#!/bin/sh\nprintf "%s\\n" "$@" > "$INVOCATION"\nexit "${RESULT:-0}"\n'
        with tarfile.open(self.assets / f"{name}.tar.gz", "w:gz") as archive:
            info = tarfile.TarInfo(f"{name}/{member}")
            info.type = kind
            if kind == tarfile.SYMTYPE:
                info.linkname = "missing"
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
        digest = hashlib.sha256((self.assets / f"{name}.tar.gz").read_bytes()).hexdigest()
        _ = (self.assets / "SHA256SUMS").write_text(f"{digest}  {name}.tar.gz\n")

    def install(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(ROOT / "scripts/install.sh")], env=dict(self.env, **env), capture_output=True, text=True, check=False
        )

    def test_install_only_exports_path_without_execution(self) -> None:
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = Path(self.path_file.read_text().strip()) / "please"
        self.assertTrue(os.access(installed, os.X_OK))
        self.assertFalse((self.root / "invocation").exists())
        self.assertFalse(list(self.root.glob("please-download.*")))
        # A new process consumes GITHUB_PATH, as a subsequent workflow step does.
        result = subprocess.run(
            ["bash", "-c", "command -v please"],
            env=dict(self.env, PATH=str(installed.parent) + os.pathsep + self.env["PATH"]),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.stdout.strip(), str(installed))

    def test_execution_point_is_one_argument_and_status_is_preserved(self) -> None:
        self.assertEqual(self.install().returncode, 0)
        metadata = (ROOT / "action.yml").read_text()
        execution = metadata.split("- name: Run or register with Please Behave")[1].split("- name: Record release")[0]
        self.assertIn("if: inputs.run == 'true' || inputs.register == 'true'", execution)
        self.assertIn("PLEASE_RUN: ${{ inputs.run }}", execution)
        command = execution.split("      run: ")[-1].strip()
        for point, status in (
            ("check", 0),
            ("custom", 0),
            ("check", 1),
            ("custom", 2),
            ("custom", 7),
            ("custom point; $(touch unexpected)", 2),
        ):
            with self.subTest(point=point, status=status):
                invocation = self.root / "invocation"
                result = subprocess.run(
                    ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", command],
                    env=dict(
                        self.env,
                        PATH=self.path_file.read_text().strip() + os.pathsep + self.env["PATH"],
                        PLEASE_RUN="true",
                        PLEASE_EXECUTION_POINT_INPUT=point,
                        RESULT=str(status),
                    ),
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(invocation.read_text().splitlines(), ["run", "--at", point])
                self.assertFalse((self.root / "unexpected").exists())

    def test_existing_cli_skips_downloads_and_does_not_require_a_version(self) -> None:
        tool = self.tools / "please"
        _ = tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
        result = self.install(PLEASE_INSTALL="false", PLEASE_VERSION="", RUNNER_OS="unused")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "downloads").exists())
        self.assertFalse(self.path_file.exists())
        result = self.install(PLEASE_INSTALL="false", PLEASE_SYNC="invalid")
        self.assertNotEqual(result.returncode, 0)
        tool.unlink()
        result = self.install(PLEASE_INSTALL="false", PATH=str(self.tools) + ":/usr/bin:/bin")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("please is missing from PATH", result.stderr)

    def test_arm64_archive(self) -> None:
        self.archive("aarch64-unknown-linux-musl")
        self.assertEqual(self.install(RUNNER_ARCH="ARM64").returncode, 0)

    def test_macos_archives_and_checksum_verification(self) -> None:
        for arch, target in (("X64", "x86_64-apple-darwin"), ("ARM64", "aarch64-apple-darwin")):
            with self.subTest(arch=arch):
                self.archive(target)
                self.path_file.unlink(missing_ok=True)
                result = self.install(RUNNER_OS="macOS", RUNNER_ARCH=arch)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"please-v1.2.3-{target}.tar.gz", (self.root / "downloads").read_text())
                self.assertTrue(os.access(Path(self.path_file.read_text().strip()) / "please", os.X_OK))
                self.path_file.unlink()
                _ = (self.assets / "SHA256SUMS").write_text("0" * 64 + f"  please-v1.2.3-{target}.tar.gz\n")
                result = self.install(RUNNER_OS="macOS", RUNNER_ARCH=arch)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.path_file.exists())
                self.assertFalse(list(self.root.glob("please-download.*")))

    def test_exact_version_selects_cli_release_urls(self) -> None:
        self.archive("x86_64-unknown-linux-musl", version="v2.3.4")
        result = self.install(PLEASE_VERSION="v2.3.4", PLEASE_RUN="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        base = "https://github.com/please-behave/cli/releases/download/v2.3.4"
        self.assertEqual(
            (self.root / "downloads").read_text().splitlines(),
            [f"{base}/please-v2.3.4-x86_64-unknown-linux-musl.tar.gz", f"{base}/SHA256SUMS"],
        )
        self.assertFalse((self.root / "invocation").exists())

    def test_missing_or_symlink_executable_is_rejected(self) -> None:
        for member, kind in (("wrong-name", tarfile.REGTYPE), ("please", tarfile.SYMTYPE)):
            with self.subTest(member=member, kind=kind):
                self.archive("x86_64-unknown-linux-musl", member=member, kind=kind)
                result = self.install()
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.path_file.exists())
                self.assertFalse(list(self.root.glob("please-download.*")))

    def test_corrupt_archive_is_rejected_after_checksum_verification(self) -> None:
        archive = next(self.assets.glob("*.tar.gz"))
        _ = archive.write_bytes(b"not a gzip archive")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        _ = (self.assets / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.path_file.exists())
        self.assertFalse(list(self.root.glob("please-download.*")))

    def test_invalid_inputs_and_platforms_fail_before_installation(self) -> None:
        for env in (
            {"PLEASE_VERSION": ""},
            {"PLEASE_VERSION": "latest"},
            {"PLEASE_VERSION": "v1.2.3;echo injected"},
            {"PLEASE_VERSION": "v01.2.3"},
            {"PLEASE_VERSION": "v1.2.3-rc.1"},
            {"PLEASE_RUN": "yes"},
            {"PLEASE_SUMMARY": "yes"},
            {"PLEASE_SUMMARY": "True"},
            {"PLEASE_SUMMARY": ""},
            {"PLEASE_INSTALL": "yes"},
            {"PLEASE_INSTALL": ""},
            {"PLEASE_SYNC": "yes"},
            {"PLEASE_SYNC": ""},
            {"PLEASE_CHECKS_ONLY": "yes"},
            {"PLEASE_CHECKS_ONLY": "True"},
            {"PLEASE_CHECKS_ONLY": ""},
            {"PLEASE_PUBLISH_REQUIRED": "yes"},
            {"PLEASE_PUBLISH_REQUIRED": "True"},
            {"PLEASE_PUBLISH_REQUIRED": ""},
            {"PLEASE_REGISTER": "yes"},
            {"PLEASE_REGISTER": "True"},
            {"PLEASE_REGISTER": ""},
            {"RUNNER_OS": "Windows"},
            {"RUNNER_ARCH": "other"},
        ):
            with self.subTest(env=env):
                result = self.install(**env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("::error::", result.stderr)
                self.assertFalse(self.path_file.exists())
                self.assertFalse((self.root / "downloads").exists())

    def test_download_and_checksum_failures_do_not_export_path(self) -> None:
        valid = (self.assets / "SHA256SUMS").read_text()
        for sums in ("", valid * 2, valid.replace("x86_64", "wrong"), "0" * 64 + "  please-v1.2.3-x86_64-unknown-linux-musl.tar.gz\n"):
            _ = (self.assets / "SHA256SUMS").write_text(sums)
            result = self.install()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Please Behave installation failed", result.stderr)
            self.assertFalse(self.path_file.exists())
        _ = (self.assets / "SHA256SUMS").write_text(valid)
        next(self.assets.glob("*.tar.gz")).unlink()
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse(self.path_file.exists())
        self.archive("x86_64-unknown-linux-musl")
        (self.assets / "SHA256SUMS").unlink()
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse(self.path_file.exists())


if __name__ == "__main__":
    _ = unittest.main()
