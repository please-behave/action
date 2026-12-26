"""Resolve an explicit CI event baseline; never guess HEAD^ or silently skip."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import cast


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True, stderr=subprocess.DEVNULL).strip()


class NoBaselineError(ValueError):
    def __init__(self) -> None:
        super().__init__("Event has no usable baseline commit")


class UnsupportedEventError(ValueError):
    def __init__(self) -> None:
        super().__init__("Unsupported event for review baseline")


def lookup(data: object, *keys: str) -> object:
    for key in keys:
        if not isinstance(data, dict):
            raise KeyError(key)
        data = cast("dict[str, object]", data)[key]
    return data


def commit(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", value) or set(value) == {"0"}:
        raise NoBaselineError
    try:
        return git("rev-parse", "--verify", f"{value}^{{commit}}")
    except subprocess.CalledProcessError:
        _ = git("fetch", "--no-tags", "origin", value)
        return git("rev-parse", "--verify", f"{value}^{{commit}}")


def baseline(event_name: str, event: object) -> str:
    if event_name == "pull_request":
        base = commit(lookup(event, "pull_request", "base", "sha"))
        head = commit(lookup(event, "pull_request", "head", "sha"))
        return git("merge-base", base, head)
    if event_name == "push":
        return commit(lookup(event, "before"))
    if event_name == "workflow_dispatch":
        # Release verification is of the current commit, not a new push range.
        return git("rev-parse", "--verify", "HEAD^{commit}")
    raise UnsupportedEventError


if __name__ == "__main__":
    try:
        event = cast("object", json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()))
        value = baseline(os.environ["GITHUB_EVENT_NAME"], event)
        print(value)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        sys.exit("No comparison base for reviews in the event history; set fetch-depth: 0 if a review needs one")
