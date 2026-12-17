"""Require the public stable CLI assets consumed by the Action."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TypedDict, cast


class Asset(TypedDict):
    name: str
    state: str
    size: int


class Release(TypedDict):
    tag_name: str
    draft: bool
    prerelease: bool
    assets: list[Asset]


class VerdictError(ValueError):
    """The pinned CLI release does not satisfy the Action; not a technical failure."""


def gh(*args: str) -> Release:
    return cast("Release", cast("object", json.loads(subprocess.check_output(["gh", *args], text=True))))


def verify(release: Release, version: str) -> None:
    if release["draft"] or release["prerelease"] or release["tag_name"] != version:
        message = f"The public stable CLI {version} release is required."
        raise VerdictError(message)
    assets = {a["name"] for a in release["assets"] if a["state"] == "uploaded" and a["size"] > 0}
    required = {
        "SHA256SUMS",
        f"please-{version}-x86_64-unknown-linux-musl.tar.gz",
        f"please-{version}-aarch64-unknown-linux-musl.tar.gz",
        f"please-{version}-x86_64-apple-darwin.tar.gz",
        f"please-{version}-aarch64-apple-darwin.tar.gz",
    }
    if not required <= assets:
        message = f"CLI {version} is missing required Linux/macOS release assets."
        raise VerdictError(message)


def main() -> None:
    tools = cast("dict[str, str]", tomllib.loads(Path("mise.toml").read_text())["tools"])
    version = "v" + tools["github:please-behave/cli"]
    release = gh("api", f"repos/please-behave/cli/releases/tags/{version}")
    verify(release, version)
    print("Public stable CLI release assets confirmed.")


if __name__ == "__main__":
    try:
        main()
    except VerdictError as error:
        print(f"FAIL: {error}")
        sys.exit(1)
    except Exception as error:  # A crash or tooling problem is never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(2)
