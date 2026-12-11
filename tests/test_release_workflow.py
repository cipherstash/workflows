"""Releases are made by release-please (ADR 0004).

These tests read the release-please configuration, the release workflow (with yq) and the checks workflow's title and
version jobs. tests/test_check_pr_title.py, tests/test_check_release_version.py and tests/test_pin_release.py test what
each command does. What release-please does inside, such as the version it chooses, is its own project's to test.
"""

import json
import subprocess
import unittest

from harness import ROOT

CONFIG = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
VERSION_FILE = ROOT / "version.txt"


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


class ReleasePleaseConfigTest(unittest.TestCase):
    def setUp(self):
        self.assertEqual(list(CONFIG["packages"]), ["."], "release-please releases the repository root only")
        self.package = CONFIG["packages"]["."]

    def test_writes_the_version_file_and_the_changelog_at_the_root(self):
        self.assertEqual(CONFIG.get("release-type"), "simple")
        self.assertEqual(self.package.get("changelog-path", "CHANGELOG.md"), "CHANGELOG.md")
        self.assertEqual(VERSION_FILE.read_text(encoding="utf-8"), "1.0.0\n")

    def test_starts_from_v1_0_0(self):
        self.assertEqual(MANIFEST, {".": "1.0.0"})
        self.assertRegex(CONFIG.get("bootstrap-sha", ""), r"^[0-9a-f]{40}$")
        # v1.0.0 may not be fetched in a shallow checkout, so the commit is checked only where the tag is.
        try:
            tagged = git("rev-list", "-n1", "v1.0.0")
        except subprocess.CalledProcessError:
            self.skipTest("the v1.0.0 tag is not in this checkout")
        self.assertEqual(CONFIG["bootstrap-sha"], tagged)

    def test_tags_v_and_the_version_with_no_component(self):
        self.assertIs(CONFIG.get("include-component-in-tag"), False)

    def test_a_breaking_change_raises_the_major_version(self):
        self.assertNotIn("bump-minor-pre-major", CONFIG)
        self.assertNotIn("bump-minor-pre-major", self.package)

    def test_the_first_release_is_2_0_0(self):
        # The `kind` output change merged without a `!`. The pin PR after v2.0.0 removes this (#96).
        self.assertEqual(self.package.get("release-as"), "2.0.0")

    def test_shows_features_fixes_docs_and_reverts_and_hides_the_other_types(self):
        sections = {entry["type"]: entry for entry in CONFIG["changelog-sections"]}
        visible = {kind: entry["section"] for kind, entry in sections.items() if not entry.get("hidden")}
        self.assertEqual(
            visible, {"feat": "Features", "fix": "Bug Fixes", "docs": "Documentation", "revert": "Reverts"}
        )
        hidden = {kind for kind, entry in sections.items() if entry.get("hidden") is True}
        self.assertEqual(hidden, {"perf", "refactor", "chore", "test", "ci", "build", "style"})


if __name__ == "__main__":
    unittest.main()
