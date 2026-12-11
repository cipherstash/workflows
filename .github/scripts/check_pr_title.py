#!/usr/bin/env python3
"""Pull request title check (ADR 0004), run by the pull-request-title job in .github/workflows/release-checks.yml.

Usage: TITLE=<pull request title> .github/scripts/check_pr_title.py

Pull requests into main merge by squash, with the pull request title as the commit title, and release-please works out
the version and the changelog from those commit titles. So the title must be a Conventional Commits header,
`<type>(<scope>)!: <description>`, where the scope and the `!` are optional and the type is one of TYPES.

The title comes from the environment, not an argument, so CI never puts it in a shell command. Exit status: 0 when the
title passes, 1 when it fails, 2 when TITLE is not set. tests/test_check_pr_title.py tests it.
"""

import os
import re
import sys

# Shown in the changelog, and each makes a release: feat, fix, docs, revert. Hidden, and none makes a release: the rest.
TYPES = ("feat", "fix", "docs", "revert", "perf", "refactor", "chore", "test", "ci", "build", "style")
HEADER = re.compile(rf"(?:{'|'.join(TYPES)})(?:\([^()\s][^()\r\n]*\))?!?: \S.*")
# What comes before the colon: the type, and an optional scope and `!`. Matched from the start of it, so the type is
# found even when the rest is malformed.
TYPE_SCOPE_AND_BANG = re.compile(r"(?P<type>[^(!\s]*)(?:\([^()\s][^()\r\n]*\))?!?")
# The title GitHub gives a pull request made with its Revert button.
GITHUB_REVERT = re.compile(r'Revert "(?P<title>.*)"', re.DOTALL)
HOW_TO_WRITE_A_TITLE = (
    "Write it as `<type>(<scope>): <description>`, where the scope and a `!` before the colon are optional, and the "
    f"type is one of: {', '.join(TYPES)}. For example: `fix(decide): skip a draft when it is opened`."
)


def problem_with(title: str) -> str | None:
    """Return what is wrong with the title, or None when it passes."""
    if HEADER.fullmatch(title):
        return None
    revert = GITHUB_REVERT.fullmatch(title)
    if revert:
        reverted = revert.group("title")
        description = reverted.split(": ", 1)[1] if HEADER.fullmatch(reverted) else reverted
        return (
            "is GitHub's default title for a revert, which release-please cannot read. Retitle it "
            f"`revert: <description>`, such as `revert: {description}`, so that the revert is in the changelog"
        )
    if "\n" in title or "\r" in title:
        return "is more than one line"
    if title != title.lstrip():
        return "starts with a space"
    if ":" not in title:
        return "has no colon after the type"
    prefix, description = title.split(":", 1)
    type_and_scope = TYPE_SCOPE_AND_BANG.match(prefix)
    if type_and_scope is None or not type_and_scope.group("type"):
        return "does not start with a type"
    kind = type_and_scope.group("type")
    if kind not in TYPES:
        return f"starts with `{kind}`, but `{kind}` is not one of the types"
    if type_and_scope.end() != len(prefix):
        return "has a badly formed scope: put it in brackets straight after the type, with no spaces before it"
    if not description.strip():
        return "has no description after the colon"
    if not description.startswith(" ") or description.startswith("  "):
        return "needs one space after the colon, and then the description"
    return "does not follow Conventional Commits"


def main() -> int:
    title = os.environ.get("TITLE")
    if title is None:
        print("usage: TITLE=<pull request title> check_pr_title.py", file=sys.stderr)
        return 2
    problem = problem_with(title)
    if problem:
        print(f"The pull request title {title!r} {problem}. {HOW_TO_WRITE_A_TITLE}")
        return 1
    print(f"The pull request title {title!r} follows Conventional Commits.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
