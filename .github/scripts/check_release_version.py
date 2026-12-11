#!/usr/bin/env python3
"""Release version check: only the Release PR changes the version (ADR 0004). Run by the release-version job in
.github/workflows/release-checks.yml.

Usage: .github/scripts/check_release_version.py <base branch> <head branch>

Run from the root of a checkout of a pull request. When the base is main, version.txt and the version in
.release-please-manifest.json must be the same as on main where the pull request branched from it, unless the head
branch is release-please's, whose name starts with `release-please--`. For any other base, such as a feature branch
that a stacked pull request targets, it passes without checking. Until main has version.txt, it passes too: the pull
request that adds it sets up release-please. The manifest is compared only once main has it.

release-please makes the version that `release-as` in release-please-config.json names whenever it is set. So once the
manifest has reached that version, the check fails every pull request but the Release PR until the pin PR, which
removes `release-as`, merges. Otherwise the next releasable change would make the same release again.

The base is read from `origin/<base>` when that ref exists, as in CI, and from the local branch otherwise. Comparing
with the merge base, not the tip of main, means a release merged into main after the branch started is not counted as
this branch's change. Exit status: 0 when the check passes, 1 when it fails, 2 on a usage or git error.
tests/test_check_release_version.py tests it.
"""

import json
import re
import subprocess
import sys
from typing import NamedTuple

CHECKED_BASE = "main"
RELEASE_BRANCH_PREFIX = "release-please--"
VERSION_FILE = "version.txt"
MANIFEST_FILE = ".release-please-manifest.json"
CONFIG_FILE = "release-please-config.json"
PACKAGE = "."
SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?")


class CheckError(Exception):
    """A problem that stops the check before it can decide, such as a git error or a missing version file."""


class Outcome(NamedTuple):
    """Whether the check passed, and the line that says why."""

    passed: bool
    message: str


def run_git(*args: str) -> subprocess.CompletedProcess[str]:
    """Run git with the arguments, found on the PATH as on the runner, and return what it did without raising."""
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)  # noqa: S603, S607


def git(*args: str) -> str:
    """Return git's output, or raise CheckError when it fails."""
    result = run_git(*args)
    if result.returncode != 0:
        raise CheckError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def exists(ref: str, path: str) -> bool:
    """Return whether the file is committed at ref."""
    return run_git("cat-file", "-e", f"{ref}:{path}").returncode == 0


def base_ref(base: str) -> str:
    """Return `origin/<base>` when that ref exists, and the local base branch otherwise."""
    found = run_git("rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}")
    return f"origin/{base}" if found.returncode == 0 else base


def version_at(ref: str) -> str:
    """Return the version in the version file, as committed at ref."""
    return git("show", f"{ref}:{VERSION_FILE}").strip()


def json_at(ref: str, path: str) -> dict[str, object]:
    """Return the JSON object in the file, as committed at ref."""
    try:
        value = json.loads(git("show", f"{ref}:{path}"))
    except json.JSONDecodeError as error:
        raise CheckError(f"{path} at {ref} is not valid JSON: {error}") from error
    if not isinstance(value, dict):
        raise CheckError(f"{path} at {ref} is not a JSON object")
    return value


def manifest_version_at(ref: str) -> str:
    """Return the package's version in the manifest, as committed at ref."""
    version = json_at(ref, MANIFEST_FILE).get(PACKAGE)
    if not isinstance(version, str):
        raise CheckError(f"{MANIFEST_FILE} at {ref} has no version for {PACKAGE!r}")
    return version


def release_as_at(ref: str) -> str | None:
    """Return the package's `release-as` in the config, as committed at ref, or None when it is not set."""
    if not exists(ref, CONFIG_FILE):
        return None
    packages = json_at(ref, CONFIG_FILE).get("packages")
    package = packages.get(PACKAGE) if isinstance(packages, dict) else None
    release_as = package.get("release-as") if isinstance(package, dict) else None
    if release_as is None:
        return None
    if not isinstance(release_as, str):
        raise CheckError(f"{CONFIG_FILE} at {ref} has a release-as that is not a string")
    return release_as


def semver_key(version: str) -> tuple[int, int, int, int]:
    """Return a key that orders versions as semver does, with a pre-release before its release."""
    match = SEMVER.fullmatch(version)
    if match is None:
        raise CheckError(f"{version!r} is not a semver version")
    return int(match[1]), int(match[2]), int(match[3]), 0 if match[4] else 1


def check(base: str, head: str) -> Outcome:
    """Decide whether the pull request from head into base passes."""
    if base != CHECKED_BASE:
        return Outcome(True, f"Release version: not checked, because the base is {base}, not {CHECKED_BASE}.")
    if head.startswith(RELEASE_BRANCH_PREFIX):
        return Outcome(True, f"Release version: not checked, because {head} is release-please's Release PR branch.")
    start = git("merge-base", base_ref(base), "HEAD").strip()
    if not exists(start, VERSION_FILE):
        return Outcome(True, f"Release version: not checked, because {CHECKED_BASE} has no {VERSION_FILE} yet.")
    before = version_at(start)
    after = version_at("HEAD")
    if after != before:
        return changed(VERSION_FILE, after, before)
    if exists(start, MANIFEST_FILE):
        manifest_before = manifest_version_at(start)
        manifest_after = manifest_version_at("HEAD")
        if manifest_after != manifest_before:
            return changed(MANIFEST_FILE, manifest_after, manifest_before)
    release_as = release_as_at("HEAD")
    if release_as is not None and exists("HEAD", MANIFEST_FILE):
        released = manifest_version_at("HEAD")
        if semver_key(released) >= semver_key(release_as):
            return Outcome(
                False,
                f"Merge the pin PR first. {CONFIG_FILE} still sets release-as to {release_as}, and {released} is "
                f"released, so release-please would make {release_as} again. The pin PR removes release-as.",
            )
    return Outcome(True, f"Release version: unchanged from {CHECKED_BASE}'s {before}.")


def changed(path: str, after: str, before: str) -> Outcome:
    """Fail a pull request that changes the version in the file."""
    return Outcome(
        False,
        "Only the Release PR changes the version, and release-please opens it. Put the version back to "
        f"{CHECKED_BASE}'s: {path} is at {after}, not {CHECKED_BASE}'s {before}.",
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not all(argv):
        print("usage: check_release_version.py <base branch> <head branch>", file=sys.stderr)
        return 2
    try:
        outcome = check(argv[0], argv[1])
    except CheckError as error:
        print(f"Release version: {error}", file=sys.stderr)
        return 2
    print(outcome.message)
    return 0 if outcome.passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
