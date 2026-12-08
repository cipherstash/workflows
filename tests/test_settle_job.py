"""The settle job's place in the review workflow: when it runs, what it holds, and how the fire and react jobs and the
workflow's decision output use its result."""

import json
import re
import unittest

from harness import STEPS_DIR, Expression, _yq, step_field

PUSH = {
    "decision": "fire",
    "kind": "push",
    "requester": "octocat",
    "pull_request": {"number": 42, "url": "https://github.com/cipherstash/example/pull/42"},
    "react": False,
    "before_sha": "1111111111111111111111111111111111111111",
    "head_sha": "2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e",
    "text": "Review pull request #42 in cipherstash/example.",
}
COMMENT = {**PUSH, "kind": "comment-command", "react": True, "comment_id": 7}
READY = {**PUSH, "kind": "ready"}
for kind_only in ("before_sha", "head_sha"):
    del COMMENT[kind_only]
    del READY[kind_only]
REQUESTED = {**READY, "kind": "requested-reviewer"}
SKIP = {"decision": "skip", "reason": "draft"}
SUPERSEDED = {"decision": "skip", "reason": "superseded"}
SETTLE_FAILED = {"decision": "skip", "reason": "settle-check-failed"}


def compact(value):
    return json.dumps(value, separators=(",", ":"))


def needs(decision, settle_result="skipped", settle_decision=None, decide_result="success", **more):
    """The needs context of a job after decide and settle, as GitHub gives it: a skipped job has empty outputs."""
    context = {
        "decide": {"result": decide_result, "outputs": {"decision": compact(decision)}},
        "settle": {
            "result": settle_result,
            "outputs": {} if settle_decision is None else {"decision": compact(settle_decision)},
        },
    }
    context.update(more)
    return context


def runs(job, context, cancelled=False):
    return Expression(_yq(f".jobs.{job}.if").strip(), {"needs": context, "cancelled": cancelled}).evaluate()


class SettleJobTest(unittest.TestCase):
    def test_it_runs_after_the_decide_job_only_for_a_push_fire(self):
        self.assertEqual(_yq(".jobs.settle.needs").strip(), "decide")
        self.assertTrue(runs("settle", needs(PUSH)))
        for decision in (READY, COMMENT, REQUESTED, SKIP, {"decision": "skip", "reason": "draft", "kind": "push"}):
            with self.subTest(decision=decision):
                self.assertFalse(runs("settle", needs(decision)))

    def test_it_holds_only_read_permissions(self):
        entries = _yq('.jobs.settle.permissions | to_entries | map(.key + "=" + .value) | .[]').split()
        self.assertEqual(sorted(entries), ["actions=read", "contents=read", "issues=read", "pull-requests=read"])

    def test_it_holds_no_secrets(self):
        job = _yq(".jobs.settle | tojson")
        self.assertNotIn("secrets.", job)
        self.assertNotIn("secrets[", job)
        # Its only token is the job's own, which the permissions above limit.
        self.assertEqual(step_field("settle", "check", ".env.GITHUB_TOKEN"), "${{ github.token }}")

    def test_it_has_no_concurrency_group_so_nothing_is_cancelled_or_kept_waiting(self):
        self.assertEqual(_yq(".jobs.settle.concurrency").strip(), "null")
        # The fire job's queue is unchanged: it waits, and never cancels.
        self.assertEqual(_yq('.jobs.fire.concurrency."cancel-in-progress"').strip(), "false")

    def test_its_step_gets_the_decide_jobs_decision_and_the_settle_wait(self):
        self.assertEqual(step_field("settle", "check", ".env.DECISION"), "${{ needs.decide.outputs.decision }}")
        self.assertEqual(step_field("settle", "check", ".env.SETTLE_MINUTES"), "${{ inputs.settle-minutes }}")
        self.assertEqual(step_field("settle", "check", '."continue-on-error"'), "true")

    def test_its_step_gets_the_review_agent_whose_attestations_count(self):
        self.assertEqual(step_field("settle", "check", ".env.REVIEW_AGENT"), "${{ inputs.review-agent }}")

    def test_the_settle_wait_is_an_input_of_five_minutes_by_default(self):
        self.assertEqual(_yq('.on.workflow_call.inputs."settle-minutes".type').strip(), "number")
        self.assertEqual(_yq('.on.workflow_call.inputs."settle-minutes".default').strip(), "5")

    def test_its_timeout_leaves_room_for_the_longest_wait_and_every_request(self):
        source = (STEPS_DIR / "settle.py").read_text(encoding="utf-8")
        minutes = re.search(r"^MAX_MINUTES = ([0-9]+)$", source, re.M)
        pages = re.search(r"^MAX_REVIEW_PAGES = ([0-9]+)$", source, re.M)
        event_pages = re.search(r"^MAX_EVENT_PAGES = ([0-9]+)$", source, re.M)
        count = re.search(r"^COUNT_SECONDS = ([0-9]+)$", source, re.M)
        if minutes is None or pages is None or event_pages is None or count is None:
            self.fail("steps/settle.py has no MAX_MINUTES, MAX_REVIEW_PAGES, MAX_EVENT_PAGES or COUNT_SECONDS line")
        # The wait, then the shared helper's 30-second limit for each request: the pull request, each page of its
        # reviews, each page of its events, the ancestry comparison, the two comparisons with the base branch, and the
        # comparison of their two merge bases when they differ. Then the Push review limit's count and pause comment
        # check (each may run one 30-second request past its time). Two minutes for the checkout.
        requests = 1 + int(pages.group(1)) + int(event_pages.group(1)) + 1 + 3
        count_minutes = 2 * (int(count.group(1)) + 30) / 60
        needed = int(minutes.group(1)) + -(-requests * 30 // 60) + count_minutes + 2
        self.assertGreaterEqual(int(_yq('.jobs.settle."timeout-minutes"').strip()), needed)


class FireJobTest(unittest.TestCase):
    def test_it_waits_for_the_settle_job(self):
        self.assertEqual(_yq(".jobs.fire.needs[]").split(), ["decide", "settle"])

    def test_every_other_kind_fires_on_the_decision_alone(self):
        for decision in (READY, COMMENT, REQUESTED):
            with self.subTest(kind=decision["kind"]):
                self.assertTrue(runs("fire", needs(decision)))

    def test_a_push_fires_only_when_the_settle_job_passes_it_on(self):
        self.assertTrue(runs("fire", needs(PUSH, "success", PUSH)))
        for result, decision in (
            ("success", SUPERSEDED),
            ("success", SETTLE_FAILED),
            ("success", {"decision": "skip", "reason": "draft"}),
            ("success", {"decision": "skip", "reason": "closed"}),
            ("success", {"decision": "skip", "reason": "diff-unchanged"}),
            ("failure", PUSH),
            ("failure", None),
            ("skipped", None),
            ("cancelled", None),
        ):
            with self.subTest(result=result, decision=decision):
                self.assertFalse(runs("fire", needs(PUSH, result, decision)))

    def test_a_skip_never_fires(self):
        self.assertFalse(runs("fire", needs(SKIP)))

    def test_nothing_fires_in_a_cancelled_run_or_after_a_failed_decide_job(self):
        self.assertFalse(runs("fire", needs(READY), cancelled=True))
        self.assertFalse(runs("fire", needs(PUSH, "success", PUSH), cancelled=True))
        self.assertFalse(runs("fire", needs(READY, decide_result="failure")))

    def test_it_and_the_react_job_check_for_cancellation_not_success(self):
        # A condition with no status function gets GitHub's success(), which is false once any job before it was
        # skipped, as the settle job is for every kind but Push: the fire and react jobs would then never run.
        for job in ("fire", "react"):
            with self.subTest(job=job):
                self.assertTrue(_yq(f".jobs.{job}.if").strip().startswith("${{ !cancelled()"))

    def test_it_sends_the_decide_jobs_decision(self):
        # The settle job passes a Push request on unchanged, so the request text is always the decide job's.
        self.assertEqual(step_field("fire", "send", ".env.DECISION"), "${{ needs.decide.outputs.decision }}")


class ReactJobTest(unittest.TestCase):
    def context(self, sent="true", fire_result="success", decision=COMMENT):
        fire = {"result": fire_result, "outputs": {"sent": sent} if sent else {}}
        return needs(decision, fire=fire)

    def test_a_sent_comment_command_gets_its_reaction_though_the_settle_job_was_skipped(self):
        self.assertTrue(runs("react", self.context()))

    def test_no_reaction_without_a_sent_request_or_in_a_cancelled_run(self):
        self.assertFalse(runs("react", self.context(sent="")))
        self.assertFalse(runs("react", self.context(sent="", fire_result="skipped")))
        self.assertFalse(runs("react", self.context(), cancelled=True))

    def test_no_reaction_for_a_request_that_does_not_ask_for_one(self):
        for decision in (READY, PUSH, REQUESTED):
            with self.subTest(kind=decision["kind"]):
                self.assertFalse(runs("react", self.context(decision=decision)))


class PushReviewLimitTest(unittest.TestCase):
    def test_the_limit_is_an_input_of_three_by_default(self):
        self.assertEqual(_yq('.on.workflow_call.inputs."push-review-limit".type').strip(), "number")
        self.assertEqual(_yq('.on.workflow_call.inputs."push-review-limit".default').strip(), "3")

    def test_the_settle_step_gets_the_limit_the_calling_workflow_and_this_run(self):
        self.assertEqual(step_field("settle", "check", ".env.PUSH_REVIEW_LIMIT"), "${{ inputs.push-review-limit }}")
        # In a reusable workflow, the github context is the caller's: github.workflow_ref names the calling workflow.
        self.assertEqual(step_field("settle", "check", ".env.WORKFLOW_REF"), "${{ github.workflow_ref }}")
        self.assertEqual(step_field("settle", "check", ".env.RUN_ID"), "${{ github.run_id }}")

    def test_the_settle_job_passes_on_whether_to_post_the_pause_comment(self):
        output = _yq('.jobs.settle.outputs."pause-comment"').strip()
        self.assertEqual(output, "${{ steps.check.outputs.pause-comment }}")

    def test_the_fire_job_keeps_its_id_as_its_name_which_the_count_looks_for(self):
        self.assertEqual(_yq(".jobs.fire.name").strip(), "null")


class RecordJobTest(unittest.TestCase):
    def context(self, sent="true", fire_result="success", decision=PUSH):
        return needs(decision, "success", decision, fire={"result": fire_result, "outputs": {"sent": sent}})

    def test_it_runs_after_the_fire_job_only_when_the_request_was_sent(self):
        self.assertEqual(_yq(".jobs.record.needs[]").split(), ["decide", "fire"])
        for decision in (PUSH, READY, COMMENT, REQUESTED):
            with self.subTest(kind=decision["kind"]):
                self.assertTrue(runs("record", self.context(decision=decision)))
        self.assertFalse(runs("record", self.context(sent="")))
        self.assertFalse(runs("record", self.context(sent="", fire_result="skipped")))
        self.assertFalse(runs("record", self.context(fire_result="failure")))
        self.assertFalse(runs("record", self.context(), cancelled=True))

    def test_its_name_says_which_kind_of_request_was_sent_for_which_pull_request(self):
        name = _yq(".jobs.record.name").strip()
        context = {"needs": needs(COMMENT)}
        rendered = re.sub(r"\$\{\{(.*?)\}\}", lambda match: Expression(match.group(1), context).render(), name)
        self.assertEqual(rendered, "sent: comment-command request for pull request 42")
        # steps/settle.py reads that name back.
        settle = (STEPS_DIR / "settle.py").read_text(encoding="utf-8")
        self.assertIn('SENT_PREFIX = "sent: "', settle)
        self.assertIn("request for pull request ([1-9][0-9]*)", settle)


class PauseJobTest(unittest.TestCase):
    def context(self, pause_comment="true", decision=None, settle_result="success"):
        settled = {"decision": "skip", "reason": "push-review-limit"} if decision is None else decision
        context = needs(PUSH, settle_result, settled)
        context["settle"]["outputs"]["pause-comment"] = pause_comment
        return context

    def test_it_runs_after_the_settle_job_only_to_post_the_pause_comment(self):
        self.assertEqual(_yq(".jobs.pause.needs[]").split(), ["decide", "settle"])
        self.assertTrue(runs("pause", self.context()))
        self.assertFalse(runs("pause", self.context(pause_comment="")))
        self.assertFalse(runs("pause", self.context(decision=SUPERSEDED)))
        self.assertFalse(runs("pause", self.context(decision=PUSH)))
        self.assertFalse(runs("pause", self.context(settle_result="failure")))
        self.assertFalse(runs("pause", self.context(), cancelled=True))

    def test_it_never_runs_for_another_kind(self):
        for decision in (READY, COMMENT, REQUESTED):
            with self.subTest(kind=decision["kind"]):
                self.assertFalse(runs("pause", needs(decision)))

    def test_its_step_gets_the_decision_the_review_agent_and_the_limit(self):
        self.assertEqual(step_field("pause", "comment", ".env.DECISION"), "${{ needs.decide.outputs.decision }}")
        self.assertEqual(step_field("pause", "comment", ".env.REVIEW_AGENT"), "${{ inputs.review-agent }}")
        self.assertEqual(step_field("pause", "comment", ".env.PUSH_REVIEW_LIMIT"), "${{ inputs.push-review-limit }}")
        self.assertEqual(step_field("pause", "comment", ".env.GITHUB_TOKEN"), "${{ github.token }}")
        self.assertEqual(step_field("pause", "comment", '."continue-on-error"'), "true")

    def test_it_holds_no_secrets(self):
        self.assertNotIn("secrets.", _yq(".jobs.pause | tojson"))


class DecisionOutputTest(unittest.TestCase):
    def output(self, context):
        value = _yq(".on.workflow_call.outputs.decision.value").strip()
        jobs = {name: {"outputs": job["outputs"]} for name, job in context.items()}
        return Expression(value, {"jobs": jobs}).render()

    def test_it_is_the_settle_jobs_decision_for_a_push(self):
        limit = {"decision": "skip", "reason": "push-review-limit"}
        limit_failed = {"decision": "skip", "reason": "push-review-limit-check-failed"}
        for decision in (PUSH, SUPERSEDED, SETTLE_FAILED, limit, limit_failed):
            with self.subTest(decision=decision):
                self.assertEqual(self.output(needs(PUSH, "success", decision)), compact(decision))

    def test_it_is_the_settle_check_failed_skip_for_a_push_whose_settle_job_left_no_output(self):
        # Such as a settle job whose runner was lost: the decide job's fire must not stand, as fire was skipped.
        context = needs(PUSH, "failure")
        context["settle"]["outputs"] = {"decision": ""}
        self.assertEqual(self.output(context), compact(SETTLE_FAILED))

    def test_it_is_the_decide_jobs_decision_for_every_other_kind_and_a_skip(self):
        for decision in (READY, COMMENT, REQUESTED, SKIP):
            with self.subTest(decision=decision):
                self.assertEqual(self.output(needs(decision)), compact(decision))


if __name__ == "__main__":
    unittest.main()
