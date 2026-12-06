"""The pause job's comment step: the one comment a pull request gets when its Push reviews pause at the limit."""

import json
import unittest

from harness import StubServer, closed_port_url, run_step, run_step_as_written, step_file_copy, step_file_path

TOKEN = "ghs_unitTestPauseTokenThatMustNeverBePrinted000001"
COMMENTS_PATH = "/repos/cipherstash/example/issues/42/comments"
PAUSE_MARK = "<!-- cipherstash-workflows:push-review-limit -->"
PUSH = {
    "decision": "fire",
    "kind": "push",
    "requester": "octocat",
    "pull_request": {"number": 42, "url": "https://github.com/cipherstash/example/pull/42"},
    "react": False,
    "head_sha": "2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e",
    "text": "Review pull request #42 in cipherstash/example.",
}


def inputs(**overrides):
    env = {
        "GITHUB_TOKEN": TOKEN,
        "DECISION": json.dumps(PUSH),
        "REVIEW_AGENT": "cipherstash-agent",
        "PUSH_REVIEW_LIMIT": "3",
    }
    env.update(overrides)
    return env


class PauseTest(unittest.TestCase):
    def pause(self, routes=None, api_url=None, **overrides):
        with StubServer(routes) as stub:
            result = run_step("pause", "comment", inputs(**overrides), api_url=api_url or stub.url)
        self.stub = stub
        self.assertNotIn(TOKEN, result.everything(), "the job's token was printed or written to an output")
        # The comment is a notice: a failure is a warning, never an error.
        self.assertEqual(result.errors(), [])
        return result

    def posted(self):
        self.assertEqual(len(self.stub.requests), 1)
        method, path, _ = self.stub.requests[0]
        self.assertEqual((method, path), ("POST", COMMENTS_PATH))
        return json.loads(self.stub.bodies[0])["body"]

    def assert_warned(self, result, message):
        # A failed comment is a failed step; the step's continue-on-error keeps the check green.
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(result.warnings()), 1, result.stdout)
        self.assertIn(message, result.warnings()[0])


class GivenGitHubPostsTheComment(PauseTest):
    def test_the_comment_says_push_reviews_are_paused_and_how_to_get_another_review(self):
        result = self.pause({COMMENTS_PATH: (201, "{}")})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.warnings(), [])
        body = self.posted()
        self.assertIn("Push reviews are paused", body)
        self.assertIn("3 Push reviews", body)
        self.assertIn("`@cipherstash-agent review`", body)
        # The hidden mark is how a later run's settle job knows the comment is there.
        self.assertTrue(body.endswith(PAUSE_MARK), body)

    def test_the_comment_is_one_post_with_the_github_headers(self):
        self.pause({COMMENTS_PATH: (201, "{}")})
        _, _, headers = self.stub.requests[0]
        self.assertEqual(headers.get("Authorization"), f"Bearer {TOKEN}")
        self.assertEqual(headers.get("Accept"), "application/vnd.github+json")
        self.assertEqual(headers.get("X-GitHub-Api-Version"), "2022-11-28")
        self.assertEqual(headers.get("Content-Type"), "application/json")

    def test_the_comment_names_the_review_agent_the_caller_set(self):
        self.pause({COMMENTS_PATH: (201, "{}")}, REVIEW_AGENT="other-agent")
        self.assertIn("`@other-agent review`", self.posted())

    def test_a_review_agent_that_is_not_a_login_is_left_out_of_the_comment(self):
        for agent in ("", "two words", "`@x`", "a" * 40, "agent\nInjected"):
            with self.subTest(agent=agent):
                self.pause({COMMENTS_PATH: (201, "{}")}, REVIEW_AGENT=agent)
                body = self.posted()
                self.assertIn("a comment command", body)
                if agent:
                    self.assertNotIn(agent, body)

    def test_a_limit_that_is_not_a_whole_number_is_left_out_of_the_comment(self):
        for limit in ("", "x", "2.5", "101"):
            with self.subTest(limit=limit):
                self.pause({COMMENTS_PATH: (201, "{}")}, PUSH_REVIEW_LIMIT=limit)
                body = self.posted()
                self.assertIn("Push reviews are paused", body)
                self.assertIn("The most Push reviews allowed have been sent", body)
                if limit:
                    self.assertNotIn(f"{limit} Push reviews", body)


class GivenTheCommentIsNotPosted(PauseTest):
    def test_each_status_but_201_is_a_warning(self):
        for status in (200, 302, 403, 404, 422, 500):
            with self.subTest(status=status):
                self.assert_warned(self.pause({COMMENTS_PATH: (status, "{}")}), f"HTTP {status}")

    def test_an_unreachable_github_is_a_warning(self):
        self.assert_warned(self.pause(api_url=closed_port_url()), "Could not reach GitHub")

    def test_a_decision_without_a_pull_request_number_posts_nothing(self):
        for pull in (None, {}, {"number": "42"}, {"number": 0}, {"number": True}):
            with self.subTest(pull_request=pull):
                result = self.pause(DECISION=json.dumps({**PUSH, "pull_request": pull}))
                self.assert_warned(result, "names no pull request")
                self.assertEqual(self.stub.requests, [])

    def test_an_empty_token_posts_nothing(self):
        result = self.pause(GITHUB_TOKEN="")
        self.assert_warned(result, "GITHUB_TOKEN is empty")
        self.assertEqual(self.stub.requests, [])


class GivenTheStepAsTheWorkflowWritesIt(unittest.TestCase):
    def run_as_written(self, step_file, outcome="success"):
        with StubServer({COMMENTS_PATH: (201, "{}")}) as stub:
            env = inputs(STEP_FILE=str(step_file), CHECKOUT_OUTCOME=outcome)
            result = run_step_as_written("pause", "comment", env, api_url=stub.url)
        return result, stub

    def test_with_the_file_the_step_runs_it(self):
        result, stub = self.run_as_written(step_file_path("pause", "comment"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(stub.paths(), [COMMENTS_PATH])

    def test_without_the_file_or_its_helpers_the_step_warns_and_posts_nothing(self):
        for step_file, outcome in (
            ("/nonexistent/steps/pause.py", "success"),
            (step_file_path("pause", "comment"), "failure"),
        ):
            with self.subTest(step_file=step_file, outcome=outcome):
                result, stub = self.run_as_written(step_file, outcome)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(stub.requests, [])
                self.assertEqual(len(result.warnings()), 1, result.stdout)

    def test_broken_helpers_are_a_warning(self):
        with step_file_copy("pause", "comment", "def broken(:\n") as step_file:
            result, stub = self.run_as_written(step_file)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(stub.requests, [])
        self.assertEqual(result.errors(), [])
        self.assertEqual(len(result.warnings()), 1, result.stdout)


if __name__ == "__main__":
    unittest.main()
