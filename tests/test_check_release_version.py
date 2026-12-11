"""The release version check, .github/scripts/check_release_version.py, run as CI runs it (ADR 0004).

Only the Release PR changes the version. Each test builds a throwaway Git repository with a main branch and a pull
request branch, runs the command in it, and checks its exit status and what it prints.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

from harness import ROOT

COMMAND = ROOT / ".github" / "scripts" / "check_release_version.py"
VERSION_FILE = "version.txt"
MANIFEST_FILE = ".release-please-manifest.json"
CONFIG_FILE = "release-please-config.json"
RELEASE_BRANCH = "release-please--branches--main"
# An isolated git: no global or system configuration, so no signing, hooks or default branch from the machine, and no
# GIT_* variable from the caller, which could point every command at the caller's repository instead.
GIT_ENV = {
    **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


class Repository:
    """A repository whose main holds the version file at a version, with a branch `pr` checked out from it."""

    def __init__(self, root, version):
        self.root = pathlib.Path(root)
        self.git("init", "-q", "-b", "main")
        self.write("README.md", "# Workflows\n")
        if version is not None:
            self.set_version(version)
        self.commit("main")
        self.git("checkout", "-q", "-b", "pr")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, env=GIT_ENV, check=True, capture_output=True, text=True
        ).stdout

    def write(self, path, text):
        (self.root / path).write_text(text, encoding="utf-8")

    def set_version(self, version):
        self.write(VERSION_FILE, f"{version}\n")

    def set_manifest(self, version):
        self.write(MANIFEST_FILE, json.dumps({".": version}) + "\n")

    def set_release_as(self, version):
        package = {"changelog-path": "CHANGELOG.md"}
        if version is not None:
            package["release-as"] = version
        self.write(CONFIG_FILE, json.dumps({"release-type": "simple", "packages": {".": package}}) + "\n")

    def on_main(self, message, change):
        """Commit a change to main, as a merged pull request would, and merge it into the branch `pr`."""
        self.git("checkout", "-q", "main")
        change()
        self.commit(message)
        self.git("checkout", "-q", "pr")
        self.git("merge", "-q", "--no-edit", "main")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def run(self, *args):
        return subprocess.run(
            [sys.executable, str(COMMAND), *args], cwd=self.root, env=GIT_ENV, capture_output=True, text=True,
            check=False,
        )

    def check(self, base="main", head="feat/12-example"):
        return self.run(base, head)


class VersionCheckTest(unittest.TestCase):
    main_version: str | None = "1.0.0"

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.repo = Repository(scratch.name, self.main_version)

    def assertPasses(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def assertFails(self, result, *expected):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for text in expected:
            self.assertIn(text, result.stdout)
        return result

    def assertStops(self, result, *expected):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        for text in expected:
            self.assertIn(text, result.stderr)


class GivenMainHasAVersion(VersionCheckTest):
    def test_passes_a_change_that_leaves_the_version_alone(self):
        self.repo.write("README.md", "# Workflows\n\nMore.\n")
        self.repo.commit("docs: add text")
        result = self.assertPasses(self.repo.check())
        self.assertIn("unchanged", result.stdout)

    def test_fails_a_changed_version(self):
        self.repo.set_version("1.1.0")
        self.repo.commit("feat: raise the version")
        self.assertFails(
            self.repo.check(), "version.txt is at 1.1.0, not main's 1.0.0", "Only the Release PR changes the version"
        )

    def test_passes_a_changed_version_on_a_release_please_branch(self):
        self.repo.set_version("2.0.0")
        self.repo.commit("chore(main): release 2.0.0")
        result = self.assertPasses(self.repo.check(head=RELEASE_BRANCH))
        self.assertIn("release-please", result.stdout)

    def test_a_branch_that_only_contains_the_prefix_is_not_the_release_pr(self):
        self.repo.set_version("2.0.0")
        self.repo.commit("chore: raise the version")
        for head in ("feat/release-please--branches--main", "release-please-branches--main", "Release-please--main"):
            with self.subTest(head=head):
                self.assertFails(self.repo.check(head=head), "Only the Release PR changes the version")

    def test_passes_without_checking_for_a_base_other_than_main(self):
        self.repo.git("branch", "feat/92-release-please", "main")
        self.repo.set_version("2.0.0")
        self.repo.commit("chore: raise the version")
        result = self.assertPasses(self.repo.check(base="feat/92-release-please"))
        self.assertIn("not checked", result.stdout)

    def test_ignores_a_release_merged_into_main_after_the_branch_started(self):
        self.repo.git("checkout", "-q", "main")
        self.repo.set_version("2.0.0")
        self.repo.commit("chore(main): release 2.0.0")
        self.repo.git("checkout", "-q", "pr")
        self.repo.commit("docs: add text")
        self.assertPasses(self.repo.check())

    def test_reads_the_base_from_origin_when_it_was_fetched(self):
        # In CI the base is fetched as origin/main, and no local main is up to date.
        self.repo.git("checkout", "-q", "main")
        self.repo.set_version("2.0.0")
        self.repo.commit("chore(main): release 2.0.0")
        self.repo.git("update-ref", "refs/remotes/origin/main", "main")
        self.repo.git("checkout", "-q", "pr")
        self.repo.git("merge", "-q", "--no-edit", "main")
        self.repo.git("branch", "-f", "main", "main~1")
        # Against the stale local main, the merged-in release would look like this branch's change.
        self.assertPasses(self.repo.check())

    def test_stops_when_the_version_file_is_deleted(self):
        (self.repo.root / VERSION_FILE).unlink()
        self.repo.commit("chore: delete the version file")
        self.assertStops(self.repo.check(), "Release version: ", "version.txt")

    def test_stops_without_both_arguments(self):
        usage = "usage: check_release_version.py <base branch> <head branch>"
        for args in ((), ("main",), ("main", ""), ("", "feat/x"), ("main", "feat/x", "extra")):
            with self.subTest(args=args):
                self.assertStops(self.repo.run(*args), usage)

    def test_stops_on_a_git_error_when_the_base_does_not_exist(self):
        self.repo.git("branch", "-D", "main")
        self.assertStops(self.repo.check(), "Release version: git ")


class GivenMainHasAManifest(VersionCheckTest):
    # release-please reads the current version from the manifest, not from version.txt.
    def setUp(self):
        super().setUp()
        self.repo.on_main("chore: add the manifest", lambda: self.repo.set_manifest("1.0.0"))

    def test_fails_a_changed_manifest(self):
        self.repo.set_manifest("5.0.0")
        self.repo.commit("chore: raise the version")
        self.assertFails(self.repo.check(), MANIFEST_FILE, "5.0.0", "1.0.0", "Only the Release PR changes the version")

    def test_passes_a_changed_manifest_on_a_release_please_branch(self):
        self.repo.set_manifest("2.0.0")
        self.repo.set_version("2.0.0")
        self.repo.commit("chore(main): release 2.0.0")
        self.assertPasses(self.repo.check(head=RELEASE_BRANCH))


class GivenTheConfigSetsAReleaseAs(VersionCheckTest):
    # release-please uses release-as whenever it is set, so once the release it names has shipped, any releasable commit
    # would open a Release PR for the same version again. The pin PR removes release-as.
    def setUp(self):
        super().setUp()

        def set_up():
            self.repo.set_manifest("1.0.0")
            self.repo.set_release_as("2.0.0")

        self.repo.on_main("chore: release 2.0.0 next", set_up)

    def ship(self, version):
        def release():
            self.repo.set_manifest(version)
            self.repo.set_version(version)

        self.repo.on_main(f"chore(main): release {version}", release)

    def test_passes_a_change_before_the_release_ships(self):
        self.repo.write("README.md", "# Workflows\n\nMore.\n")
        self.repo.commit("fix: mend a thing")
        self.assertPasses(self.repo.check())

    def test_fails_a_change_after_the_release_ships_until_the_pin_pr_merges(self):
        for shipped in ("2.0.0", "2.0.1", "10.0.0"):
            with self.subTest(shipped=shipped):
                self.ship(shipped)
                self.repo.write("README.md", f"# Workflows\n\n{shipped}\n")
                self.repo.commit("fix: mend a thing")
                self.assertFails(self.repo.check(), "release-as", "pin PR")

    def test_passes_the_pin_pr_that_removes_it(self):
        self.ship("2.0.0")
        self.repo.set_release_as(None)
        self.repo.commit("chore(release): pin v2.0.0")
        self.assertPasses(self.repo.check())

    def test_passes_the_release_pr(self):
        self.repo.set_manifest("2.0.0")
        self.repo.set_version("2.0.0")
        self.repo.commit("chore(main): release 2.0.0")
        self.assertPasses(self.repo.check(head=RELEASE_BRANCH))


class GivenMainHasNoVersionFileYet(VersionCheckTest):
    # The pull request that sets up release-please adds the version file, so main does not have it yet.
    main_version = None

    def test_passes_the_pull_request_that_adds_it(self):
        self.repo.set_version("1.0.0")
        self.repo.commit("feat: make releases with release-please")
        result = self.assertPasses(self.repo.check())
        self.assertIn("main has no version.txt yet", result.stdout)


if __name__ == "__main__":
    unittest.main()
