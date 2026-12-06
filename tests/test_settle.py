"""The settle job's check: after the settle wait, is a Push request still the last push to a ready pull request?"""

import json
import re
import time
import unittest
from typing import ClassVar

from harness import (
    StubServer,
    _yq,
    closed_port_url,
    run_step,
    run_step_as_written,
    step_file_copy,
    step_file_path,
    step_script,
)

TOKEN = "ghs_unitTestSettleTokenThatMustNeverBePrinted01"
HEAD = "2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e"
NEWER = "3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f"
PULL_PATH = "/repos/cipherstash/example/pulls/42"
# The calling workflow, as github.workflow_ref names it in a reusable workflow, and this run of it.
WORKFLOW_REF = "cipherstash/example/.github/workflows/claude-review.yml@refs/pull/42/merge"
CURRENT_RUN = "1234567890"
PUSH = {
    "decision": "fire",
    "kind": "push",
    "requester": "octocat",
    "pull_request": {"number": 42, "url": "https://github.com/cipherstash/example/pull/42"},
    "react": False,
    "head_sha": HEAD,
    "text": "Review pull request #42 in cipherstash/example: https://github.com/cipherstash/example/pull/42\n\n"
    "Kind of review request: push.",
}


def compact(value):
    return json.dumps(value, separators=(",", ":"))


# When the pull request was opened. Runs of the calling workflow created before it cannot be about it.
OPENED = "2026-12-01T09:00:00Z"


def pull_request(state="open", draft=False, head=HEAD, created_at=OPENED):
    return (
        200,
        json.dumps({"number": 42, "state": state, "draft": draft, "head": {"sha": head}, "created_at": created_at}),
    )


def inputs(**overrides):
    # A Push review limit of 0, no limit, so the tests of the settle wait itself never count runs.
    env = {
        "GITHUB_TOKEN": TOKEN,
        "DECISION": compact(PUSH),
        "SETTLE_MINUTES": "0",
        "PUSH_REVIEW_LIMIT": "0",
        "WORKFLOW_REF": WORKFLOW_REF,
        "RUN_ID": CURRENT_RUN,
    }
    env.update(overrides)
    return env


class SettleTest(unittest.TestCase):
    def settle(self, routes=None, api_url=None, substitutions=None, **overrides):
        with StubServer(routes) as stub:
            result = run_step(
                "settle", "check", inputs(**overrides), api_url=api_url or stub.url, substitutions=substitutions
            )
        self.stub = stub
        # The settle job never fails: every outcome is a decision.
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(TOKEN, result.everything(), "the job's token was printed or written to an output")
        return result

    def decision(self, result):
        return json.loads(result.outputs["decision"])

    def assert_failed(self, result, message):
        self.assertEqual(self.decision(result), {"decision": "skip", "reason": "settle-check-failed"})
        self.assertEqual(len(result.errors()), 1, result.stdout)
        self.assertIn(message, result.errors()[0])
        self.assertIn("no review was requested", result.errors()[0])
        self.assertEqual(result.summary, "Claude review: skipped (settle-check-failed)\n")


class GivenThePullRequestIsUnchanged(SettleTest):
    def test_the_push_request_is_passed_on(self):
        result = self.settle({PULL_PATH: pull_request()})
        self.assertEqual(self.decision(result), PUSH)
        self.assertEqual(result.errors(), [])
        self.assertEqual(result.summary, "Claude review: requested (push, by @octocat, pull request #42)\n")

    def test_the_pull_request_is_read_once_with_the_jobs_token(self):
        self.settle({PULL_PATH: pull_request()})
        self.assertEqual(self.stub.paths(), [PULL_PATH])
        _, _, headers = self.stub.requests[0]
        self.assertEqual(headers.get("Authorization"), f"Bearer {TOKEN}")
        self.assertEqual(headers.get("Accept"), "application/vnd.github+json")
        self.assertEqual(headers.get("X-GitHub-Api-Version"), "2022-11-28")


class GivenThePullRequestChangedDuringTheWait(SettleTest):
    def assert_skipped(self, result, reason):
        self.assertEqual(self.decision(result), {"decision": "skip", "reason": reason})
        # A skip after the wait is an expected outcome, not an error: the run stays green and quiet.
        self.assertEqual(result.errors(), [])
        self.assertEqual(result.summary, f"Claude review: skipped ({reason})\n")

    def test_a_newer_push_skips_as_superseded(self):
        self.assert_skipped(self.settle({PULL_PATH: pull_request(head=NEWER)}), "superseded")

    def test_a_pull_request_made_a_draft_skips_as_draft(self):
        self.assert_skipped(self.settle({PULL_PATH: pull_request(draft=True)}), "draft")

    def test_a_closed_pull_request_skips_as_closed(self):
        self.assert_skipped(self.settle({PULL_PATH: pull_request(state="closed")}), "closed")

    def test_closed_is_named_before_draft_and_draft_before_superseded(self):
        self.assert_skipped(self.settle({PULL_PATH: pull_request(state="closed", draft=True, head=NEWER)}), "closed")
        self.assert_skipped(self.settle({PULL_PATH: pull_request(draft=True, head=NEWER)}), "draft")


class GivenNoClearAnswerFromGitHub(SettleTest):
    def test_an_error_status_fails_the_check(self):
        for status in (401, 403, 404, 422, 500, 502):
            with self.subTest(status=status):
                result = self.settle({PULL_PATH: (status, json.dumps({"message": "nope"}))})
                self.assert_failed(result, f"GitHub answered HTTP {status}")

    def test_a_redirect_is_not_followed_and_fails_the_check(self):
        for status in (301, 302, 307, 308):
            with self.subTest(status=status):
                # The redirect points at a second server that would answer an unchanged pull request.
                with StubServer({"/elsewhere": pull_request()}) as elsewhere:
                    result = self.settle({PULL_PATH: (status, "", {"Location": f"{elsewhere.url}/elsewhere"})})
                self.assert_failed(result, f"GitHub answered HTTP {status}")
                self.assertEqual(elsewhere.requests, [], "the redirect was followed")

    def test_a_body_that_is_not_json_fails_the_check(self):
        self.assert_failed(self.settle({PULL_PATH: (200, "<html>not json</html>")}), "was not a pull request")

    def test_a_body_that_is_not_a_pull_request_fails_the_check(self):
        bodies: list[object] = [
            [],
            "open",
            {},
            {"state": "open", "draft": False},
            {"state": "open", "draft": False, "head": HEAD},
            {"state": "open", "draft": False, "head": {}},
            {"state": "open", "draft": False, "head": {"sha": 7}},
            {"state": "open", "draft": "false", "head": {"sha": HEAD}},
            {"state": None, "draft": False, "head": {"sha": HEAD}},
            {"draft": False, "head": {"sha": HEAD}},
        ]
        for body in bodies:
            with self.subTest(body=body):
                self.assert_failed(self.settle({PULL_PATH: (200, json.dumps(body))}), "was not a pull request")

    def test_an_answer_larger_than_a_pull_request_fails_the_check(self):
        body = json.dumps({"state": "open", "draft": False, "head": {"sha": HEAD}, "padding": "x" * 1_100_000})
        self.assert_failed(self.settle({PULL_PATH: (200, body)}), "was not a pull request")

    def test_an_answer_that_never_ends_is_cut_off_after_the_total_time(self):
        started = time.monotonic()
        result = self.settle({PULL_PATH: StubServer.DRIP}, substitutions={"TOTAL_SECONDS = 30": "TOTAL_SECONDS = 0.5"})
        self.assert_failed(result, "Could not reach GitHub to read the pull request (TotalTimeout)")
        self.assertLess(time.monotonic() - started, 5, "the check ran on past its total time")

    def test_no_answer_in_time_fails_the_check(self):
        result = self.settle(
            {PULL_PATH: StubServer.HANG}, substitutions={"TIMEOUT_SECONDS = 10": "TIMEOUT_SECONDS = 0.5"}
        )
        self.assert_failed(result, "Could not reach GitHub to read the pull request")

    def test_a_connection_closed_without_an_answer_fails_the_check(self):
        self.assert_failed(self.settle({PULL_PATH: StubServer.DROP}), "Could not reach GitHub to read the pull request")

    def test_a_refused_connection_fails_the_check(self):
        self.assert_failed(self.settle(api_url=closed_port_url()), "Could not reach GitHub to read the pull request")

    def test_an_empty_or_missing_token_fails_the_check_without_asking_github(self):
        for token in ("", None):
            with self.subTest(token=token):
                self.assert_failed(self.settle(GITHUB_TOKEN=token), "no token")
                self.assertEqual(self.stub.paths(), [])


class GivenTheSettleWait(SettleTest):
    # A minute lasts a tenth of a second in these tests.
    FAST: ClassVar[dict[str, str]] = {"SECONDS_PER_MINUTE = 60": "SECONDS_PER_MINUTE = 0.1"}

    def test_a_wait_of_zero_checks_at_once(self):
        started = time.monotonic()
        result = self.settle({PULL_PATH: pull_request()}, SETTLE_MINUTES="0")
        self.assertEqual(self.decision(result), PUSH)
        self.assertLess(time.monotonic() - started, 3)

    def test_the_check_comes_after_the_wait(self):
        started = time.monotonic()
        result = self.settle({PULL_PATH: pull_request()}, substitutions=self.FAST, SETTLE_MINUTES="5")
        self.assertEqual(self.decision(result), PUSH)
        self.assertGreaterEqual(time.monotonic() - started, 0.5)

    def test_the_longest_wait_is_thirty_minutes(self):
        result = self.settle({PULL_PATH: pull_request()}, substitutions=self.FAST, SETTLE_MINUTES="30")
        self.assertEqual(self.decision(result), PUSH)

    def test_a_wait_that_is_not_a_whole_number_of_minutes_up_to_thirty_fails_without_asking_github(self):
        for minutes in ("", "-1", "31", "2.5", "five", "1e3", " 5", "\uff15", None):
            with self.subTest(minutes=minutes):
                result = self.settle({PULL_PATH: pull_request()}, substitutions=self.FAST, SETTLE_MINUTES=minutes)
                self.assert_failed(result, "settle-minutes")
                self.assertEqual(self.stub.paths(), [])


class GivenADecisionThatCannotBeChecked(SettleTest):
    def test_a_decision_without_a_commit_after_the_push_fails_without_asking_github(self):
        for head_sha in (None, "", "abc", HEAD.upper(), HEAD + "0", 7):
            with self.subTest(head_sha=head_sha):
                result = self.settle(DECISION=compact({**PUSH, "head_sha": head_sha}))
                self.assert_failed(result, "names no commit after the push")
                self.assertEqual(self.stub.paths(), [])

    def test_a_decision_without_a_pull_request_number_fails_without_asking_github(self):
        for pull in (None, {}, {"number": "42"}, {"number": 0}, {"number": True}, {"number": "42/../../x"}):
            with self.subTest(pull_request=pull):
                result = self.settle(DECISION=compact({**PUSH, "pull_request": pull}))
                self.assert_failed(result, "names no pull request")
                self.assertEqual(self.stub.paths(), [])

    def test_a_decision_that_is_not_a_push_fire_fails_without_asking_github(self):
        for value in ("", "not json", "[]", compact({**PUSH, "kind": "ready"}), compact({"decision": "skip"})):
            with self.subTest(value=value):
                self.assert_failed(self.settle(DECISION=value), "is not a Push request")
                self.assertEqual(self.stub.paths(), [])

    def test_a_repository_name_that_is_not_valid_fails_without_asking_github(self):
        for repository in ("", "cipherstash", "cipherstash/example/x", "../example", "cipher stash/example"):
            with self.subTest(repository=repository):
                with StubServer({PULL_PATH: pull_request()}) as stub:
                    result = run_step(
                        "settle", "check", inputs(), api_url=stub.url, runner={"GITHUB_REPOSITORY": repository}
                    )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_failed(result, "repository")
                self.assertEqual(stub.paths(), [])


class GivenTheStepAsTheWorkflowWritesIt(unittest.TestCase):
    """The step as the workflow writes it, run by bash: it runs the checked-out file, or, without it, still leaves the
    settle-check-failed skip, an error and the summary line, as the file does when it cannot check."""

    def run_as_written(self, step_file, outcome="success"):
        with StubServer({PULL_PATH: pull_request()}) as stub:
            env = inputs(STEP_FILE=str(step_file), CHECKOUT_OUTCOME=outcome)
            result = run_step_as_written("settle", "check", env, api_url=stub.url)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def assert_failed(self, result):
        self.assertEqual(json.loads(result.outputs["decision"]), {"decision": "skip", "reason": "settle-check-failed"})
        self.assertIn("no review was requested", result.errors()[-1])
        self.assertTrue(result.summary.endswith("Claude review: skipped (settle-check-failed)\n"), result.summary)

    def test_with_the_file_the_step_runs_it(self):
        result = self.run_as_written(step_file_path("settle", "check"))
        self.assertEqual(json.loads(result.outputs["decision"]), PUSH)
        self.assertEqual(result.errors(), [])
        self.assertEqual(result.summary, "Claude review: requested (push, by @octocat, pull request #42)\n")

    def test_without_the_file_the_step_writes_the_settle_check_failed_skip(self):
        self.assert_failed(self.run_as_written("/nonexistent/steps/settle.py"))

    def test_a_failed_checkout_writes_the_settle_check_failed_skip(self):
        self.assert_failed(self.run_as_written(step_file_path("settle", "check"), outcome="failure"))

    def test_missing_or_broken_helpers_leave_the_settle_check_failed_skip(self):
        for helpers_source in (None, "def broken(:\n"):
            with self.subTest(helpers=helpers_source), step_file_copy("settle", "check", helpers_source) as step_file:
                self.assert_failed(self.run_as_written(step_file))


class GivenTheSettleCheckFailedSkipIsWrittenInSeveralPlaces(unittest.TestCase):
    def test_the_job_output_fallback_the_wrapper_and_the_step_file_agree(self):
        failed = re.search(r"^FAILED = '(.*)'$", step_file_path("settle", "check").read_text(encoding="utf-8"), re.M)
        if failed is None:
            self.fail("steps/settle.py has no FAILED line")
        self.assertEqual(failed.group(1), compact({"decision": "skip", "reason": "settle-check-failed"}))
        self.assertIn(f"|| '{failed.group(1)}' }}}}", _yq(".jobs.settle.outputs.decision"))
        script, _ = step_script("settle", "check")
        self.assertIn(f"echo 'decision={failed.group(1)}' >>\"$GITHUB_OUTPUT\"", script)


if __name__ == "__main__":
    unittest.main()
