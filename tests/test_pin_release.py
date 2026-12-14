"""The pin update, .github/scripts/pin_release.py, run against temporary copies of both callers (ADR 0004).

After a release, the release workflow runs it to move the example caller and this repository's own caller to the
release's commit, and opens the pin PR with the result.
"""

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness import EXAMPLE, OWN_CALLER, ROOT, _yq

COMMAND = ROOT / ".github" / "scripts" / "pin_release.py"
CALLERS = (EXAMPLE.relative_to(ROOT), OWN_CALLER.relative_to(ROOT))
SHA = "0123456789abcdef0123456789abcdef01234567"
WORKFLOW = "cipherstash/workflows/.github/workflows/claude-review.yml"
# The callers' `uses:` line, whichever release they pin now, since each pin PR changes it.
USES_LINE = re.compile(rf"^    uses: {re.escape(WORKFLOW)}@([0-9a-f]{{40}}) # v\S+\n", re.MULTILINE)


class PinReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = pathlib.Path(scratch.name)
        for caller in CALLERS:
            (self.root / caller).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / caller, self.root / caller)
        self.before = {caller: self.read(caller) for caller in CALLERS}

    def read(self, caller):
        return (self.root / caller).read_bytes()

    def run_pin(self, *args):
        return subprocess.run(
            [sys.executable, str(COMMAND), *args], cwd=self.root, capture_output=True, text=True, check=False
        )

    def uses_line(self, caller):
        """The one match of the caller's `uses:` line, before the pin update."""
        found = list(USES_LINE.finditer(self.before[caller].decode()))
        self.assertEqual(len(found), 1, f"want one `uses:` line in {caller}")
        return found[0]

    def assertUnchanged(self):
        for caller in CALLERS:
            self.assertEqual(self.read(caller), self.before[caller], f"{caller} changed")

    def assertRefuses(self, result, *expected):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for text in expected:
            self.assertIn(text, result.stderr)
        self.assertUnchanged()

    def test_rewrites_the_uses_line_in_both_callers(self):
        result = self.run_pin("2.0.0", SHA)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for caller in CALLERS:
            with self.subTest(caller=str(caller)):
                text = self.read(caller).decode()
                self.assertIn(f"    uses: {WORKFLOW}@{SHA} # v2.0.0\n", text)
                self.assertNotIn(self.uses_line(caller).group(1), text)
                self.assertEqual(_yq(".jobs.review.uses", self.root / caller).strip(), f"{WORKFLOW}@{SHA}")

    def test_changes_nothing_but_the_uses_line(self):
        self.run_pin("2.0.0", SHA)
        for caller in CALLERS:
            before = self.before[caller].decode().splitlines(keepends=True)
            after = self.read(caller).decode().splitlines(keepends=True)
            changed = [(old, new) for old, new in zip(before, after, strict=True) if old != new]
            self.assertEqual(len(changed), 1, f"{caller}: {changed}")

    def test_the_callers_stay_the_same_byte_for_byte(self):
        self.run_pin("2.0.0", SHA)
        self.assertEqual(self.read(CALLERS[0]), self.read(CALLERS[1]))

    def test_refuses_a_sha_that_is_not_40_hex_characters(self):
        for sha in (SHA[:39], SHA + "0", SHA.upper(), "g" + SHA[1:], "v2.0.0", ""):
            with self.subTest(sha=sha):
                self.assertRefuses(self.run_pin("2.0.0", sha), "40")

    def test_refuses_a_version_that_is_not_major_minor_patch(self):
        for version in ("v2.0.0", "2.0", "2.0.0\n# x", ""):
            with self.subTest(version=version):
                self.assertRefuses(self.run_pin(version, SHA), "version")

    def test_refuses_a_caller_with_no_uses_line_and_changes_neither(self):
        caller = CALLERS[1]
        text = self.before[caller].decode().replace(self.uses_line(caller).group(), "")
        (self.root / caller).write_text(text)
        self.before[caller] = self.read(caller)
        self.assertRefuses(self.run_pin("2.0.0", SHA), str(caller), "found 0")

    def test_refuses_a_caller_with_two_uses_lines_and_changes_neither(self):
        caller = CALLERS[0]
        line = self.uses_line(caller).group()
        text = self.before[caller].decode().replace(line, line * 2)
        (self.root / caller).write_text(text)
        self.before[caller] = self.read(caller)
        self.assertRefuses(self.run_pin("2.0.0", SHA), str(caller), "found 2")

    def test_stops_without_both_arguments(self):
        for args in ((), ("2.0.0",), ("2.0.0", SHA, "extra")):
            with self.subTest(args=args):
                result = self.run_pin(*args)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("usage: pin_release.py <version> <sha>", result.stderr)
        self.assertUnchanged()


if __name__ == "__main__":
    unittest.main()
