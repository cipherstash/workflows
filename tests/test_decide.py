"""The decide job's first step, run as the workflow writes it: the decision's input it builds from the run."""

import json
import re
import subprocess
import unittest

from harness import ROOT, RUN_URL, _yq, run_decide, step_field

CASES = ROOT / "request-decision" / "cases"
CASE = CASES / "opened-review-agent-author-fires-without-lookup"
# A team member's pull request comment, before the membership lookup.
COMMENT_CASE = CASES / "comment-command-looks-up-membership"


class GivenAnOpenedRequestByTheReviewAgent(unittest.TestCase):
    def decide(self, **runner):
        event = json.loads((CASE / "input.json").read_text(encoding="utf-8"))["event"]
        result = run_decide(event, "pull_request", runner=runner)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.outputs["decision"])

    def test_the_request_text_includes_a_link_to_this_run_attempt(self):
        text = self.decide()["text"]
        self.assertTrue(text.endswith(f"\n\nSent by workflow run: {RUN_URL}"), text)

    def test_without_the_runs_details_the_request_is_sent_without_the_link(self):
        for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
            with self.subTest(missing=name):
                decision = self.decide(**{name: None})
                self.assertEqual(decision["decision"], "fire")
                self.assertNotIn("Sent by workflow run", decision["text"])


class GivenAPullRequestComment(unittest.TestCase):
    def decide(self, body, **env):
        event = json.loads((COMMENT_CASE / "input.json").read_text(encoding="utf-8"))["event"]
        event["comment"]["body"] = body
        result = run_decide(event, "issue_comment", **env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.outputs["decision"])

    def test_the_configured_comment_command_asks_for_a_membership_lookup(self):
        decision = self.decide("@project-helper inspect Focus on retries", COMMENT_COMMAND="@project-helper inspect")
        self.assertEqual(decision, {"decision": "lookup", "requester": "octocat"})

    def test_with_a_configured_command_the_default_command_is_not_a_command(self):
        decision = self.decide("@cipherstash-agent review", COMMENT_COMMAND="@project-helper inspect")
        self.assertEqual(decision, {"decision": "skip", "reason": "not-a-command"})

    def test_without_a_configured_command_the_default_command_still_works(self):
        for env in ({}, {"COMMENT_COMMAND": ""}):
            with self.subTest(env=env):
                decision = self.decide("@cipherstash-agent review", **env)
                self.assertEqual(decision, {"decision": "lookup", "requester": "octocat"})

    def test_the_step_reads_the_configured_command_from_the_input(self):
        self.assertEqual(step_field("decide", "first", ".env.COMMENT_COMMAND"), "${{ inputs.comment-command }}")

    def test_the_input_is_optional_and_empty_by_default(self):
        inputs = '.on.workflow_call.inputs."comment-command"'
        self.assertEqual(_yq(f"{inputs}.type").strip(), "string")
        self.assertIn(_yq(f"{inputs}.required").strip(), ("false", "null"))
        self.assertEqual(_yq(f"{inputs}.default").strip(), "")


class GivenTheTriggerEventsInput(unittest.TestCase):
    """The decision's own rules for trigger-events are in the saved cases (trigger-events-* and owner-trigger-events-*).
    These tests check that the decide job passes the input to the decision."""

    def decide(self, case, event_name, **env):
        event = json.loads((CASES / case / "input.json").read_text(encoding="utf-8"))["event"]
        result = run_decide(event, event_name, **env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.outputs

    def test_a_trigger_event_left_out_skips_without_a_lookup(self):
        outputs = self.decide(COMMENT_CASE.name, "issue_comment", TRIGGER_EVENTS="opened, push")
        self.assertEqual(json.loads(outputs["decision"]), {"decision": "skip", "reason": "trigger-event-off"})
        self.assertEqual(outputs["needs-lookup"], "false")

    def test_a_trigger_event_listed_asks_for_a_membership_lookup(self):
        outputs = self.decide(COMMENT_CASE.name, "issue_comment", TRIGGER_EVENTS="Comment-Command")
        self.assertEqual(json.loads(outputs["decision"]), {"decision": "lookup", "requester": "octocat"})

    def test_an_unknown_name_skips_as_invalid(self):
        outputs = self.decide("opened-looks-up-membership", "pull_request", TRIGGER_EVENTS="ready")
        self.assertEqual(json.loads(outputs["decision"]), {"decision": "skip", "reason": "trigger-events-invalid"})

    def test_unset_or_empty_accepts_every_trigger_event(self):
        for env in ({}, {"TRIGGER_EVENTS": ""}):
            with self.subTest(env=env):
                outputs = self.decide("push-looks-up-membership", "pull_request", **env)
                self.assertEqual(json.loads(outputs["decision"]), {"decision": "lookup", "requester": "octocat"})

    def test_the_step_reads_the_input(self):
        self.assertEqual(step_field("decide", "first", ".env.TRIGGER_EVENTS"), "${{ inputs.trigger-events }}")

    def test_the_input_is_optional_and_empty_by_default(self):
        inputs = '.on.workflow_call.inputs."trigger-events"'
        self.assertEqual(_yq(f"{inputs}.type").strip(), "string")
        self.assertIn(_yq(f"{inputs}.required").strip(), ("false", "null"))
        self.assertEqual(_yq(f"{inputs}.default").strip(), "")


class TheReadmeTriggerEventsTest(unittest.TestCase):
    """The README's section on choosing the trigger events."""

    def section(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        _, heading, after = text.partition("#### Choosing the trigger events\n")
        self.assertTrue(heading, "the README has no section on choosing the trigger events")
        return after.split("\n#", 1)[0]

    def test_shows_the_review_on_open_only_setup(self):
        match = re.search(r"```yaml\n(.*?)```", self.section(), re.DOTALL)
        if match is None:
            self.fail("the section has no yaml block")
        result = subprocess.run(
            ["yq", "-r", '.jobs.review.with."trigger-events"', "-"],
            input=match.group(1),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout.strip(), "opened, comment-command, requested-reviewer")

    def test_names_both_skip_reasons(self):
        for reason in ("trigger-event-off", "trigger-events-invalid"):
            with self.subTest(reason=reason):
                self.assertIn(f"`{reason}`", self.section())
                self.assertIn(f"| `{reason}` |", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_says_how_to_turn_on_push(self):
        self.assertIn("`synchronize`", self.section())
        self.assertIn("`push`", self.section())


if __name__ == "__main__":
    unittest.main()
