"""The pull request title check, .github/scripts/check_pr_title.py, run as CI runs it (ADR 0004).

release-please works out the version and the changelog from the squash commits on main, whose titles are the pull
request titles. Each test runs the command with the title in the TITLE environment variable, and checks its exit status
and what it prints.
"""

import json
import os
import runpy
import subprocess
import sys
import unittest

from harness import ROOT

COMMAND = ROOT / ".github" / "scripts" / "check_pr_title.py"
# The types release-please knows, from its changelog sections. The title check must allow exactly these.
CONFIG = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
TYPES = tuple(section["type"] for section in CONFIG["changelog-sections"])


def script_types():
    """The TYPES the title check allows, read from the script itself without running its main."""
    return runpy.run_path(str(COMMAND))["TYPES"]


def check(title):
    env = {key: value for key, value in os.environ.items() if key != "TITLE"}
    if title is not None:
        env["TITLE"] = title
    return subprocess.run([sys.executable, str(COMMAND)], env=env, capture_output=True, text=True, check=False)


class TitleCheckTest(unittest.TestCase):
    def test_allows_exactly_the_types_in_the_release_please_config(self):
        # A type the check allows but release-please does not know would reach main and be left out of the
        # changelog; a type release-please knows but the check refuses could never be used.
        self.assertEqual(script_types(), TYPES)

    def assertAccepts(self, title):
        result = check(title)
        self.assertEqual(result.returncode, 0, f"{title!r}: {result.stdout}{result.stderr}")

    def assertRejects(self, title, *expected):
        result = check(title)
        self.assertEqual(result.returncode, 1, f"{title!r}: {result.stdout}{result.stderr}")
        # Every failure gives the form and an example to copy.
        self.assertIn("`<type>(<scope>): <description>`", result.stdout)
        self.assertIn("For example:", result.stdout)
        for text in expected:
            self.assertIn(text, result.stdout)
        return result

    def test_accepts_each_type_with_and_without_a_scope_and_a_bang(self):
        for kind in TYPES:
            for title in (
                f"{kind}: do a thing",
                f"{kind}(decide): do a thing",
                f"{kind}!: do a thing",
                f"{kind}(decide)!: do a thing",
            ):
                with self.subTest(title=title):
                    self.assertAccepts(title)

    def test_accepts_release_pleases_own_titles(self):
        self.assertAccepts("chore(main): release 2.0.0")
        self.assertAccepts("chore(release): pin v2.0.0")

    def test_names_a_type_that_is_not_allowed(self):
        for title, kind in (
            ("feature: add an input", "feature"),
            ("wip: half done", "wip"),
            ("Feat: add an input", "Feat"),
        ):
            with self.subTest(title=title):
                result = self.assertRejects(title, f"`{kind}` is not one of the types")
                for allowed in TYPES:
                    self.assertIn(allowed, result.stdout)

    def test_says_when_the_title_has_no_type(self):
        self.assertRejects("Add an input", "has no colon")
        self.assertRejects(": add an input", "does not start with a type")

    def test_says_when_the_colon_is_missing(self):
        self.assertRejects("feat add an input", "has no colon")

    def test_says_when_the_description_is_missing(self):
        for title in ("feat:", "feat: ", "feat(decide): "):
            with self.subTest(title=title):
                self.assertRejects(title, "has no description")

    def test_says_when_the_space_after_the_colon_is_missing(self):
        self.assertRejects("feat:no space", "one space after the colon")

    def test_says_when_the_scope_is_malformed(self):
        for title in ("feat(): empty scope", "feat(scope: unclosed", "feat (scope): space before the scope"):
            with self.subTest(title=title):
                self.assertRejects(title, "scope")

    def test_a_scope_is_one_line(self):
        for title, accepted in (
            ("feat(decide): x", True),
            ("feat(a-b): x", True),
            ("feat(a,b)!: x", True),
            ("feat(a\nb): x", False),
            ("feat(a\rb): x", False),
            ("feat(a\r\nb): x", False),
            ("feat(a\nb)!: x", False),
            ("feat(a\n): x", False),
            ("feat(\na): x", False),
            ("feat(): x", False),
        ):
            with self.subTest(title=title):
                if accepted:
                    self.assertAccepts(title)
                elif "\n" in title or "\r" in title:
                    self.assertRejects(title, "more than one line")
                else:
                    self.assertRejects(title, "scope")

    def test_rejects_other_malformed_titles(self):
        for title in ("feat!(scope): bang before the scope", " feat: leading space", "feat: two\nlines"):
            with self.subTest(title=title):
                self.assertRejects(title)

    def test_tells_the_author_of_a_github_revert_title_to_retitle_it(self):
        result = self.assertRejects('Revert "feat(decide): add an input"', "Retitle it `revert: <description>`")
        self.assertIn("`revert: add an input`", result.stdout)

    def test_stops_when_no_title_is_given(self):
        result = check(None)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("TITLE", result.stderr)


if __name__ == "__main__":
    unittest.main()
