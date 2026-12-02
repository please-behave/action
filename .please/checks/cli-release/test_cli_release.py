"""Offline tests for the pinned CLI release check."""

import importlib.util
import unittest
from pathlib import Path
from types import ModuleType
from typing import Protocol, TypedDict, cast, final, override
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[3]
VERSION = "v0.1.0"
ASSET_NAMES = (
    "SHA256SUMS",
    "please-v0.1.0-x86_64-unknown-linux-gnu.tar.gz",
    "please-v0.1.0-aarch64-unknown-linux-gnu.tar.gz",
    "please-v0.1.0-x86_64-apple-darwin.tar.gz",
    "please-v0.1.0-aarch64-apple-darwin.tar.gz",
)


class Asset(TypedDict):
    name: str
    state: str
    size: int


class Release(TypedDict):
    tag_name: str
    draft: bool
    prerelease: bool
    assets: list[Asset]


class CliReleaseModule(Protocol):
    def verify(self, release: Release, version: str) -> None: ...

    def main(self) -> None: ...


def load_module(name: str, relative: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    if spec is None or spec.loader is None:
        message = f"{relative} cannot be loaded"
        raise ImportError(message)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


module = load_module("cli_release", ".please/checks/cli-release/check.py")
cli_release = cast("CliReleaseModule", cast("object", module))


def release_with(assets: list[Asset], *, tag_name: str = VERSION, draft: bool = False, prerelease: bool = False) -> Release:
    return {"tag_name": tag_name, "draft": draft, "prerelease": prerelease, "assets": assets}


def asset(name: str, state: str = "uploaded", size: int = 1) -> Asset:
    return {"name": name, "state": state, "size": size}


@final
class ReleaseReadyTests(unittest.TestCase):
    def __init__(self, method_name: str = "runTest", /) -> None:
        super().__init__(method_name)
        self.assets: list[Asset] = []
        self.release = release_with([])

    @override
    def setUp(self) -> None:
        self.assets = [asset(name) for name in ASSET_NAMES]
        self.release = release_with(self.assets)

    def test_ready_revision(self) -> None:
        cli_release.verify(self.release, VERSION)

    def test_release_must_be_public_stable_and_exact(self) -> None:
        for change, release in (
            ({"draft": True}, release_with(self.assets, draft=True)),
            ({"prerelease": True}, release_with(self.assets, prerelease=True)),
            ({"tag_name": "v9.9.9"}, release_with(self.assets, tag_name="v9.9.9")),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                cli_release.verify(release, VERSION)

    def test_missing_or_incomplete_assets(self) -> None:
        for index, name in enumerate(ASSET_NAMES):
            for field, broken in (
                ("state", asset(name, state="new")),
                ("size", asset(name, size=0)),
                ("name", asset("unexpected")),
            ):
                assets = [*self.assets[:index], broken, *self.assets[index + 1 :]]
                with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                    cli_release.verify(release_with(assets), VERSION)

    def test_main_queries_only_the_public_cli_release(self) -> None:
        with (
            patch.object(Path, "read_text", return_value='[tools]\n"github:please-behave/cli" = "0.1.0"\n'),
            patch.object(module, "gh", side_effect=[self.release]) as gh,
            patch("builtins.print") as output,
        ):
            cli_release.main()
        self.assertEqual(gh.call_args_list, [call("api", "repos/please-behave/cli/releases/tags/v0.1.0")])
        output.assert_called_once_with("Public stable CLI release assets confirmed.")
