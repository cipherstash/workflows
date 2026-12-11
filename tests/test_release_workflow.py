"""Releases are made by release-please (ADR 0004).

These tests read the release-please configuration, the release workflow (with yq) and the release checks workflow's
title and version jobs. tests/test_check_pr_title.py, tests/test_check_release_version.py and tests/test_pin_release.py
test what each command does. What release-please does inside, such as the version it chooses, is its own project's to
test.
"""

import json
import os
import pathlib
import re
import runpy
import shutil
import subprocess
import tempfile
import unittest

from harness import EXAMPLE, ROOT, _yq, readme_after

RELEASE = ROOT / ".github" / "workflows" / "release.yml"
CHECKS = ROOT / ".github" / "workflows" / "checks.yml"
RELEASE_CHECKS = ROOT / ".github" / "workflows" / "release-checks.yml"
CONFIG = json.loads((ROOT / "release-please-config.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
VERSION_FILE = ROOT / "version.txt"
# The release the example caller pins, as the pin PR writes it: `...claude-review.yml@<sha> # v<version>`.
PINNED_RELEASE = re.compile(r"claude-review\.yml@[0-9a-f]{40} # v(\d+)\.(\d+)\.(\d+)$", re.MULTILINE)


def pinned_release():
    """The release the example caller pins, as (major, minor, patch)."""
    found = PINNED_RELEASE.findall(EXAMPLE.read_text(encoding="utf-8"))
    if len(found) != 1:
        raise AssertionError(f"want the example caller to pin one release, found {found}")
    return tuple(int(part) for part in found[0])


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


class ReleasePleaseConfigTest(unittest.TestCase):
    def setUp(self):
        self.assertEqual(list(CONFIG["packages"]), ["."], "release-please releases the repository root only")
        self.package = CONFIG["packages"]["."]

    def test_writes_the_version_file_and_the_changelog_at_the_root(self):
        self.assertEqual(CONFIG.get("release-type"), "simple")
        self.assertEqual(self.package.get("changelog-path", "CHANGELOG.md"), "CHANGELOG.md")
        # The Release PR raises both together, so neither is fixed at 1.0.0 here.
        self.assertEqual(VERSION_FILE.read_text(encoding="utf-8"), f"{MANIFEST['.']}\n")

    def test_starts_from_v1_0_0(self):
        self.assertEqual(list(MANIFEST), ["."])
        self.assertRegex(MANIFEST["."], r"^[0-9]+\.[0-9]+\.[0-9]+$")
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

    def test_the_first_release_is_2_0_0_and_release_as_goes_in_its_pin_pr(self):
        # The `kind` output change merged without a `!`, so release-as makes the first release v2.0.0. Left in place,
        # it would make every later release v2.0.0 too. The Release PR still needs it, so this fails from the pin PR
        # for v2.0.0 on, the first pull request whose callers pin v2.0.0, until release-as is removed (#96).
        if pinned_release() < (2, 0, 0):
            self.assertEqual(self.package.get("release-as"), "2.0.0")
        else:
            self.assertNotIn(
                "release-as",
                self.package,
                "The callers pin v2.0.0 or later, so remove release-as from release-please-config.json, and later "
                "releases follow the pull request titles again.",
            )

    def test_shows_features_fixes_docs_and_reverts_and_hides_the_other_types(self):
        sections = {entry["type"]: entry for entry in CONFIG["changelog-sections"]}
        visible = {kind: entry["section"] for kind, entry in sections.items() if not entry.get("hidden")}
        self.assertEqual(
            visible, {"feat": "Features", "fix": "Bug Fixes", "docs": "Documentation", "revert": "Reverts"}
        )
        hidden = {kind for kind, entry in sections.items() if entry.get("hidden") is True}
        self.assertEqual(hidden, {"perf", "refactor", "chore", "test", "ci", "build", "style"})


def lines(query, workflow=RELEASE):
    return _yq(query, workflow).splitlines()


def value(query, workflow=RELEASE):
    return _yq(query, workflow).strip()


def step_using(job, action, workflow=RELEASE):
    """The yq path of the one step in the job that uses the action, at any version."""
    query = f'.jobs.{job}.steps[] | select((.uses // "") | test("^{action}@"))'
    found = lines(f"[{query}] | length", workflow)
    if found != ["1"]:
        raise AssertionError(f"want one step in {job} that uses {action}, found {found}")
    return query


def step_running(job, command, workflow=RELEASE):
    """The yq path of the one step in the job whose run script holds the command."""
    query = f'.jobs.{job}.steps[] | select((.run // "") | contains("{command}"))'
    found = lines(f"[{query}] | length", workflow)
    if found != ["1"]:
        raise AssertionError(f"want one step in {job} that runs {command}, found {found}")
    return query


class ReleaseWorkflowTest(unittest.TestCase):
    def test_runs_only_on_push_to_main(self):
        self.assertEqual(lines(".on | keys | .[]"), ["push"])
        self.assertEqual(lines(".on.push | keys | .[]"), ["branches"])
        self.assertEqual(lines(".on.push.branches[]"), ["main"])

    def test_gives_github_token_no_permissions(self):
        # Both jobs act with the release App's token. A pull request opened with GITHUB_TOKEN starts no workflows, so
        # the Release PR and the pin PR would never run the required checks.
        self.assertEqual(value('has("permissions")'), "true")
        self.assertEqual(value(".permissions | length"), "0")
        self.assertEqual(lines('.jobs[] | has("permissions")'), ["false", "false"])

    def test_never_cancels_a_running_release(self):
        self.assertEqual(value(".concurrency.group"), "release")
        self.assertEqual(value('.concurrency."cancel-in-progress"'), "false")

    def test_pins_every_action_by_full_commit(self):
        uses = lines(".jobs[].steps[].uses | select(. != null)")
        self.assertTrue(uses)
        for action in uses:
            with self.subTest(action=action):
                self.assertRegex(action, r"^[^@\s]+@[0-9a-f]{40}$")

    def test_both_jobs_get_their_token_from_the_release_app(self):
        for job in ("release-please", "pin"):
            with self.subTest(job=job):
                token = step_using(job, "actions/create-github-app-token")
                self.assertEqual(value(f"{token} | .id"), "app-token")
                self.assertEqual(value(f'{token} | .with."client-id"'), "${{ vars.RELEASE_APP_CLIENT_ID }}")
                self.assertEqual(value(f'{token} | .with."private-key"'), "${{ secrets.RELEASE_APP_PRIVATE_KEY }}")
                self.assertEqual(value(f'{token} | .with."permission-contents"'), "write")
                self.assertEqual(value(f'{token} | .with."permission-pull-requests"'), "write")

    def test_only_the_pin_jobs_token_can_change_workflow_files(self):
        # The pin PR changes .github/workflows/code-review.yml, which a GitHub App can do only with workflows: write.
        token = step_using("pin", "actions/create-github-app-token")
        self.assertEqual(value(f'{token} | .with."permission-workflows"'), "write")
        token = step_using("release-please", "actions/create-github-app-token")
        self.assertEqual(value(f'{token} | .with."permission-workflows"'), "null")

    def test_runs_release_please_with_the_apps_token_and_the_config_files(self):
        release = step_using("release-please", "googleapis/release-please-action")
        self.assertEqual(value(f"{release} | .id"), "release")
        self.assertEqual(value(f"{release} | .with.token"), "${{ steps.app-token.outputs.token }}")
        self.assertEqual(value(f'{release} | .with."config-file"'), "release-please-config.json")
        self.assertEqual(value(f'{release} | .with."manifest-file"'), ".release-please-manifest.json")

    def test_the_pin_job_runs_only_when_a_release_was_created(self):
        self.assertEqual(value(".jobs.pin.needs"), "release-please")
        self.assertEqual(
            value('.jobs."release-please".outputs."release-created"'), "${{ steps.release.outputs.release_created }}"
        )
        self.assertEqual(value(".jobs.pin.if"), "${{ needs.release-please.outputs.release-created == 'true' }}")

    def test_passes_the_releases_version_and_commit_to_the_pin_update(self):
        self.assertEqual(value('.jobs."release-please".outputs.version'), "${{ steps.release.outputs.version }}")
        self.assertEqual(value('.jobs."release-please".outputs.sha'), "${{ steps.release.outputs.sha }}")
        pin = step_running("pin", ".github/scripts/pin_release.py")
        self.assertEqual(value(f"{pin} | .env.VERSION"), "${{ needs.release-please.outputs.version }}")
        self.assertEqual(value(f"{pin} | .env.SHA"), "${{ needs.release-please.outputs.sha }}")
        self.assertEqual(value(f"{pin} | .run"), '.github/scripts/pin_release.py "$VERSION" "$SHA"')

    def test_checks_out_the_releases_commit_without_the_apps_token(self):
        # The checkout only reads the release's commit of this public repository, so it needs no token of its own.
        checkout = step_using("pin", "actions/checkout")
        self.assertEqual(value(f"{checkout} | .with.ref"), "${{ needs.release-please.outputs.sha }}")
        self.assertEqual(value(f'{checkout} | .with."persist-credentials"'), "false")
        self.assertEqual(value(f'{checkout} | .with | has("token")'), "false")

    def test_opens_the_pin_pr_with_a_commit_made_through_the_api(self):
        # GitHub signs a commit the App makes through the API, so the pin PR passes main's signed-commit rule.
        opener = step_running("pin", "createCommitOnBranch")
        script = value(f"{opener} | .run")
        self.assertIn("chore(release): pin v$VERSION", script)
        self.assertNotIn("git commit", script)
        self.assertNotIn("git push", script)
        self.assertNotIn("${{", script)
        self.assertEqual(value(f"{opener} | .env.GH_TOKEN"), "${{ steps.app-token.outputs.token }}")

    def test_commits_every_caller_the_pin_update_rewrites(self):
        callers = runpy.run_path(str(ROOT / ".github" / "scripts" / "pin_release.py"))["CALLERS"]
        script = value(f"{step_running('pin', 'createCommitOnBranch')} | .run")
        committed = re.findall(r'\{path: "([^"]+)", contents: \$\w+\}', script)
        self.assertEqual(committed, [str(caller) for caller in callers])


# A stand-in for `gh`, which logs each call to GH_LOG, one per line, and answers as the GitHub API would. FAKE_BRANCH
# says whether the pin branch is there already, from an earlier attempt, FAKE_OPEN_PR is the number of the pin PR
# already open from it, if any, and FAKE_MERGED_PR the number of a pin PR from it already merged, if any. The GraphQL
# request is kept as RUNNER_TEMP/sent.json.
FAKE_GH = """#!/bin/sh
echo "$*" >> "$GH_LOG"
case "$1 $2 $3" in
  "api repos/$REPOSITORY/git/ref/heads/"*) [ -n "$FAKE_BRANCH" ] || { echo "HTTP 404: Not Found" >&2; exit 1; } ;;
  "api --method POST") [ -z "$FAKE_BRANCH" ] || { echo "HTTP 422: Reference already exists" >&2; exit 1; } ;;
  "api --method PATCH") ;;
  "api graphql --input") cp "$4" "$RUNNER_TEMP/sent.json" ;;
  "pr list "*)
    case "$*" in
      *"--state merged"*) echo "$FAKE_MERGED_PR" ;;
      *"--state open"*) echo "$FAKE_OPEN_PR" ;;
      *) echo "unexpected: $*" >&2; exit 64 ;;
    esac ;;
  "pr create "*) [ -z "$FAKE_OPEN_PR" ] || { echo "a pull request already exists" >&2; exit 1; } ;;
  *) echo "unexpected: $*" >&2; exit 64 ;;
esac
"""
PIN_SHA = "0123456789abcdef0123456789abcdef01234567"


class PinPullRequestTest(unittest.TestCase):
    """The pin job's step that opens the pin PR, run with bash against a stand-in `gh`."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.work = self.tmp / "work"
        for caller in ("examples/claude-review.yml", ".github/workflows/code-review.yml"):
            (self.work / caller).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / caller, self.work / caller)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "gh").write_text(FAKE_GH)
        (self.bin / "gh").chmod(0o755)
        self.log = self.tmp / "gh.log"
        self.script = self.tmp / "open-pin-pr.sh"
        self.script.write_text(value(f"{step_running('pin', 'createCommitOnBranch')} | .run"))

    def open_pin_pr(self, branch_exists, open_pr="", merged_pr="", succeeds=True):
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.tmp),
            "GH_LOG": str(self.log),
            "RUNNER_TEMP": str(self.tmp),
            "GH_TOKEN": "unused",
            "REPOSITORY": "cipherstash/workflows",
            "VERSION": "2.0.0",
            "SHA": PIN_SHA,
            "FAKE_BRANCH": "yes" if branch_exists else "",
            "FAKE_OPEN_PR": open_pr,
            "FAKE_MERGED_PR": merged_pr,
        }
        result = subprocess.run(
            ["bash", "-eo", "pipefail", str(self.script)],
            cwd=self.work,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.calls = self.log.read_text(encoding="utf-8").splitlines()
        if succeeds:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.sent = json.loads((self.tmp / "sent.json").read_text(encoding="utf-8"))
        return result

    def called(self, prefix):
        return [call for call in self.calls if call.startswith(prefix)]

    def assert_committed_at_the_release(self):
        commit = self.sent["variables"]["input"]
        self.assertEqual(commit["branch"]["branchName"], "release/pin-v2.0.0")
        self.assertEqual(commit["expectedHeadOid"], PIN_SHA)
        self.assertEqual(commit["message"]["headline"], "chore(release): pin v2.0.0")

    def test_makes_the_branch_commits_and_opens_the_pin_pr(self):
        self.open_pin_pr(branch_exists=False)
        self.assertEqual(len(self.called("api --method POST repos/cipherstash/workflows/git/refs ")), 1)
        self.assertEqual(self.called("api --method PATCH"), [])
        self.assert_committed_at_the_release()
        self.assertEqual(len(self.called("pr create ")), 1)

    def test_a_rerun_moves_the_branch_back_to_the_release_and_keeps_the_open_pin_pr(self):
        result = self.open_pin_pr(branch_exists=True, open_pr="98")
        self.assertEqual(self.called("api --method POST"), [])
        [move] = self.called("api --method PATCH")
        self.assertIn("repos/cipherstash/workflows/git/refs/heads/release/pin-v2.0.0", move)
        self.assertIn(f"sha={PIN_SHA}", move)
        self.assertIn("force=true", move)
        self.assert_committed_at_the_release()
        self.assertEqual(self.called("pr create "), [])
        self.assertIn("#98", result.stdout)

    def test_a_rerun_opens_the_pin_pr_if_the_first_attempt_did_not(self):
        self.open_pin_pr(branch_exists=True)
        self.assertEqual(len(self.called("api --method PATCH")), 1)
        self.assert_committed_at_the_release()
        self.assertEqual(len(self.called("pr create ")), 1)

    def test_a_rerun_after_the_pin_pr_merged_leaves_the_branch_and_opens_no_pin_pr(self):
        result = self.open_pin_pr(branch_exists=True, merged_pr="98", succeeds=False)
        self.assertEqual(self.called("api --method"), [])
        self.assertEqual(self.called("api graphql"), [])
        self.assertEqual(self.called("pr create "), [])
        self.assertIn("#98", result.stdout + result.stderr)


class ReleaseChecksWorkflowTest(unittest.TestCase):
    """The title check and the version check, as jobs of their own workflow, so each can be a required check."""

    def test_runs_again_when_a_pull_request_is_edited(self):
        # GitHub sends edited when a title or base changes. Without it, a fixed title keeps its failure, and a stacked
        # pull request retargeted to main is never given the version check.
        self.assertEqual(
            lines(".on.pull_request.types[]", RELEASE_CHECKS), ["opened", "synchronize", "reopened", "edited"]
        )

    def test_runs_only_on_pull_requests(self):
        # A push to main has no title and no base branch.
        self.assertEqual(lines(".on | keys | .[]", RELEASE_CHECKS), ["pull_request"])

    def test_has_only_the_title_and_version_checks(self):
        # Both are quick, so running them on every edit, a body edit included, costs little.
        self.assertEqual(lines(".jobs | keys | .[]", RELEASE_CHECKS), ["pull-request-title", "release-version"])

    def test_a_newer_run_cancels_an_older_one(self):
        # Every run checks the same two things, for the pull request's current title, base and head.
        group = value(".concurrency.group", RELEASE_CHECKS)
        self.assertEqual(group, "${{ github.workflow }}-${{ github.event.pull_request.number }}")
        self.assertEqual(value('.concurrency."cancel-in-progress"', RELEASE_CHECKS), "true")

    def test_an_edit_does_not_run_the_other_checks(self):
        # An edit, such as a change to the body, would otherwise run and cancel every check. And a skipped job reports
        # as passing, so an edit run that skipped a job would hide that job's failure in the run before it.
        self.assertNotIn("edited", lines(".on.pull_request.types[]?", CHECKS))
        for job in ("pull-request-title", "release-version"):
            with self.subTest(job=job):
                self.assertEqual(value(f'.jobs | has("{job}")', CHECKS), "false")

    def test_passes_the_title_through_the_environment(self):
        # Through env, not an expression in the script, so a title is never run as shell.
        step = step_running('"pull-request-title"', ".github/scripts/check_pr_title.py", RELEASE_CHECKS)
        self.assertEqual(value(f"{step} | .env.TITLE", RELEASE_CHECKS), "${{ github.event.pull_request.title }}")
        self.assertEqual(value(f"{step} | .run", RELEASE_CHECKS), ".github/scripts/check_pr_title.py")

    def test_passes_the_base_and_head_branches_through_the_environment(self):
        step = step_running('"release-version"', ".github/scripts/check_release_version.py", RELEASE_CHECKS)
        self.assertEqual(value(f"{step} | .env.BASE", RELEASE_CHECKS), "${{ github.base_ref }}")
        self.assertEqual(value(f"{step} | .env.HEAD_BRANCH", RELEASE_CHECKS), "${{ github.head_ref }}")
        self.assertEqual(
            value(f"{step} | .run", RELEASE_CHECKS), '.github/scripts/check_release_version.py "$BASE" "$HEAD_BRANCH"'
        )

    def test_the_version_check_has_the_history_it_compares(self):
        # A full checkout fetches every branch as origin/<branch>, so the command finds origin/main and the merge base.
        checkout = step_using('"release-version"', "actions/checkout", RELEASE_CHECKS)
        self.assertEqual(value(f'{checkout} | .with."fetch-depth"', RELEASE_CHECKS), "0")
        self.assertEqual(value(f'{checkout} | .with."persist-credentials"', RELEASE_CHECKS), "false")


def readme_section(heading):
    """The README's text under the heading, such as "## Releases", up to the next heading of the same level."""
    after = readme_after(heading)
    if after is None:
        raise AssertionError(f"the README has no {heading!r} heading")
    level = heading.split(" ", 1)[0]
    return after.split(f"\n{level} ", 1)[0]


class ReleaseDocsTest(unittest.TestCase):
    def test_an_adr_records_the_decision_and_its_source(self):
        text = (ROOT / "docs" / "adr" / "0004-make-releases-with-release-please.md").read_text(encoding="utf-8")
        for needed in ("ADR 0022", "RELEASE_APP_CLIENT_ID", "RELEASE_APP_PRIVATE_KEY", "release-tags", "squash"):
            with self.subTest(needed=needed):
                self.assertIn(needed, text)

    def test_the_readme_says_how_releases_work(self):
        releases = readme_section("## Releases")
        for needed in (
            "Release PR",
            "`feat`",
            "`style`",
            "BREAKING CHANGE:",
            "release-please--",
            "TITLE=",
            ".github/scripts/check_release_version.py main",
            "chore(release): pin v<version>",
            "by hand",
        ):
            with self.subTest(needed=needed):
                self.assertIn(needed, releases)

    def test_moving_the_pin_points_to_the_releases_section(self):
        self.assertIn("(#releases)", readme_section("## Reviews of this repository's pull requests"))


if __name__ == "__main__":
    unittest.main()
