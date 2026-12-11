#!/usr/bin/env python3
"""Pin update: moves both review callers to a release (ADR 0004). Run by the pin job in .github/workflows/release.yml.

Usage: .github/scripts/pin_release.py <version> <sha>

Run from the root of the repository. Rewrites the one line that calls the shared review workflow in
examples/claude-review.yml and in .github/workflows/code-review.yml, this repository's own copy of it, to

    uses: cipherstash/workflows/.github/workflows/claude-review.yml@<sha> # v<version>

keeping its indent. Both files get the same change, so they stay the same byte for byte. The version is the release's
version without the `v`, such as 2.0.0, and the SHA is the full commit the release's tag names.

It changes nothing, and exits with 1, if the SHA is not 40 lowercase hex characters, if the version is not
<major>.<minor>.<patch>, or if either file does not hold exactly one such line. Exit status 2 is a usage error.
tests/test_pin_release.py tests it.
"""

import pathlib
import re
import sys

CALLERS = (pathlib.Path("examples/claude-review.yml"), pathlib.Path(".github/workflows/code-review.yml"))
WORKFLOW = "cipherstash/workflows/.github/workflows/claude-review.yml"
USES = re.compile(rf"^(?P<indent>[ \t]*)uses:[ \t]*{re.escape(WORKFLOW)}@\S*(?:[ \t]+#.*)?$", re.MULTILINE)
SHA = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


class PinError(Exception):
    """A problem that stops the pin update before it changes any file."""


def pinned(text: str, path: pathlib.Path, version: str, sha: str) -> str:
    """Return text with its one `uses:` line of the shared workflow pinned to sha and version."""
    found = len(USES.findall(text))
    if found != 1:
        raise PinError(f"{path} must have exactly one `uses: {WORKFLOW}@...` line, but found {found}")
    return USES.sub(lambda line: f"{line.group('indent')}uses: {WORKFLOW}@{sha} # v{version}", text)


def pin(version: str, sha: str) -> None:
    if not SHA.fullmatch(sha):
        raise PinError(f"the SHA {sha!r} is not a full commit SHA of 40 lowercase hex characters")
    if not VERSION.fullmatch(version):
        raise PinError(f"the version {version!r} is not <major>.<minor>.<patch>, such as 2.0.0")
    # Every file is checked before any is written, so a refusal changes nothing.
    updates = {path: pinned(path.read_text(encoding="utf-8"), path, version, sha) for path in CALLERS}
    for path, text in updates.items():
        path.write_text(text, encoding="utf-8")
        print(f"Pinned {path} to {sha} (v{version}).")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: pin_release.py <version> <sha>", file=sys.stderr)
        return 2
    try:
        pin(argv[0], argv[1])
    except (PinError, OSError) as error:
        print(f"Pin update: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
