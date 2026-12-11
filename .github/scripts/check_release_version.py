#!/usr/bin/env python3
"""Release version check: only the Release PR changes the version (ADR 0004). Run by the release-version job in
.github/workflows/checks.yml.

Usage: .github/scripts/check_release_version.py <base branch> <head branch>

Run from the root of a checkout of a pull request. When the base is main, version.txt must hold the same version as on
main where the pull request branched from it, unless the head branch is release-please's, whose name starts with
`release-please--`. For any other base, such as a feature branch that a stacked pull request targets, it passes
without checking. Until main has version.txt, it passes too: the pull request that adds it sets up release-please.

The base is read from `origin/<base>` when that ref exists, as in CI, and from the local branch otherwise. Comparing
with the merge base, not the tip of main, means a release merged into main after the branch started is not counted as
this branch's change. Exit status: 0 when the check passes, 1 when it fails, 2 on a usage or git error.
tests/test_check_release_version.py tests it.
"""

import subprocess
import sys

CHECKED_BASE = "main"
RELEASE_BRANCH_PREFIX = "release-please--"
VERSION_FILE = "version.txt"


class CheckError(Exception):
    """A problem that stops the check before it can decide, such as a git error or a missing version file."""


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)  # noqa: S603, S607
    if result.returncode != 0:
        raise CheckError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def exists(ref: str, path: str) -> bool:
    found = subprocess.run(["git", "cat-file", "-e", f"{ref}:{path}"], capture_output=True, check=False)  # noqa: S603, S607
    return found.returncode == 0


def base_ref(base: str) -> str:
    remote = f"refs/remotes/origin/{base}"
    found = subprocess.run(["git", "rev-parse", "--verify", "--quiet", remote], capture_output=True, check=False)  # noqa: S603, S607
    return f"origin/{base}" if found.returncode == 0 else base


def version_at(ref: str) -> str:
    """Return the version in the version file, as committed at ref."""
    return git("show", f"{ref}:{VERSION_FILE}").strip()


def check(base: str, head: str) -> list[str]:
    """Return the problems that fail the check, or an empty list when it passes."""
    if base != CHECKED_BASE:
        print(f"Release version: not checked, because the base is {base}, not {CHECKED_BASE}.")
        return []
    if head.startswith(RELEASE_BRANCH_PREFIX):
        print(f"Release version: not checked, because {head} is release-please's Release PR branch.")
        return []
    start = git("merge-base", base_ref(base), "HEAD").strip()
    if not exists(start, VERSION_FILE):
        print(f"Release version: not checked, because {CHECKED_BASE} has no {VERSION_FILE} yet.")
        return []
    before = version_at(start)
    after = version_at("HEAD")
    if after == before:
        print(f"Release version: unchanged from {CHECKED_BASE}'s {before}.")
        return []
    return [
        "Only the Release PR changes the version, and release-please opens it. Put the version back to "
        f"{CHECKED_BASE}'s: {VERSION_FILE} is at {after}, not {CHECKED_BASE}'s {before}."
    ]


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not all(argv):
        print("usage: check_release_version.py <base branch> <head branch>", file=sys.stderr)
        return 2
    try:
        problems = check(argv[0], argv[1])
    except CheckError as error:
        print(f"Release version: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
