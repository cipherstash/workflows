"""The Push review limit, checked by the settle job after the settle wait: how many Push requests were sent since a
person last asked for a review, counted from the calling workflow's own runs for the pull request."""

import datetime
import json
import re
import unittest
from typing import ClassVar

from harness import Expression, StubServer, _yq, run_step
from test_settle import (
    CURRENT_RUN,
    NO_REVIEWS,
    PULL_PATH,
    PUSH,
    REVIEWS_PATH,
    TOKEN,
    compact,
    inputs,
    pull_request,
    unchanged_skip,
)
from test_settle import routes as unchanged_routes

REPOSITORY = "/repos/cipherstash/example"
RUNS_PATH = f"{REPOSITORY}/actions/workflows/claude-review.yml/runs?per_page=100&page={{page}}"
JOBS_PATH = f"{REPOSITORY}/actions/runs/{{run}}/jobs?filter=all&per_page=100"
COMMENTS_PATH = f"{REPOSITORY}/issues/42/comments?since={{since}}&per_page=100&page={{page}}"
# The hidden text the pause comment carries, so a later run can tell it was posted.
PAUSE_MARK = "<!-- cipherstash-workflows:push-review-limit -->"
# The account the pause job's token posts as.
WORKFLOW_BOT = "github-actions[bot]"
LIMIT_FAILED = {"decision": "skip", "reason": "push-review-limit-check-failed"}
PAUSED = {"decision": "skip", "reason": "push-review-limit"}


def sent_job_name(kind, number=42):
    """The name the record job gets in a run that sent a request of this kind, as GitHub works it out from the
    workflow: each expression in the record job's name, evaluated for a decision of that kind."""
    decision = {"decision": "fire", "kind": kind, "pull_request": {"number": number}}
    context = {"needs": {"decide": {"outputs": {"decision": compact(decision)}}}}
    name = _yq(".jobs.record.name").strip()
    return re.sub(r"\$\{\{(.*?)\}\}", lambda match: Expression(match.group(1), context).render(), name)


def created(index):
    """A creation time for the run at this place in the list, newest first, all after the pull request was opened."""
    return (datetime.datetime(2026, 12, 7, 12, 0, 0) - datetime.timedelta(seconds=index)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Run:
    """One run of the calling workflow, and the jobs it ran. sent is the kind of request it sent, if any; fire is the
    fire job's conclusion; marker is the record job's conclusion, or None for no record job."""

    def __init__(self, id, event="pull_request", number=42, sent=None, fire="success", marker="success",
                 status="completed", conclusion="success", created_at=None, numbers=None, jobs=None):
        self.id = id
        self.event = event
        self.number = number
        self.sent = sent
        self.fire = fire
        self.marker = marker if sent else None
        self.status = status
        self.conclusion = conclusion
        self.created_at = created_at
        self.numbers = numbers
        self.jobs_answer = jobs

    def listing(self, index):
        numbers = [self.number] if self.event == "pull_request" else []
        if self.numbers is not None:
            numbers = self.numbers
        return {
            "id": self.id,
            "event": self.event,
            "status": self.status,
            "conclusion": self.conclusion,
            "created_at": self.created_at or created(index),
            "run_attempt": 1,
            "pull_requests": [{"number": number} for number in numbers],
        }

    def jobs(self):
        if self.jobs_answer is not None:
            return self.jobs_answer

        def job(name, conclusion):
            status = "completed" if conclusion in ("success", "skipped", "failure", "cancelled") else conclusion
            return {
                "name": f"review / {name}",
                "status": status,
                "conclusion": conclusion if status == "completed" else None,
                "run_attempt": 1,
            }

        jobs = [job("decide", "success"), job("settle", "success"), job("fire", self.fire)]
        if self.marker is not None:
            jobs.append(job(sent_job_name(self.sent, self.number) if self.marker != "skipped" else "record",
                            self.marker))
        return (200, json.dumps({"total_count": len(jobs), "jobs": jobs}))


def push(id, **more):
    return Run(id, sent="push", **more)


def reset_point(id, kind, **more):
    event = "issue_comment" if kind == "comment-command" else "pull_request"
    return Run(id, event=event, sent=kind, **more)


def routes(runs, pull=None, comments=None, per_page=100):
    """The stub's answers: the pull request, no reviews (so the unchanged-push check, which runs first, finds no
    reviewed commit and passes the request on), the calling workflow's runs, newest first, in pages, and each run's
    jobs. comments maps a since value to the pull request's comments."""
    answers = {PULL_PATH: pull or pull_request(), REVIEWS_PATH: NO_REVIEWS}
    listed = [run.listing(index) for index, run in enumerate(runs)]
    pages = [listed[start:start + per_page] for start in range(0, len(listed), per_page)] or [[]]
    for number, page in enumerate(pages, start=1):
        answers[RUNS_PATH.format(page=number)] = (
            200, json.dumps({"total_count": len(listed), "workflow_runs": page})
        )
    for run in runs:
        answers[JOBS_PATH.format(run=run.id)] = run.jobs()
    for since, found in (comments or {}).items():
        answers[COMMENTS_PATH.format(since=since, page=1)] = (200, json.dumps(found))
    return answers


class LimitTest(unittest.TestCase):
    def settle(self, answers, limit="3", runner=None, **overrides):
        with StubServer(answers) as stub:
            result = run_step(
                "settle", "check", inputs(PUSH_REVIEW_LIMIT=limit, **overrides), api_url=stub.url, runner=runner
            )
        self.stub = stub
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(TOKEN, result.everything(), "the job's token was printed or written to an output")
        return result

    def decision(self, result):
        return json.loads(result.outputs["decision"])

    def assert_sent(self, result, count, limit=3):
        self.assertEqual(self.decision(result), PUSH, result.stdout)
        self.assertEqual(result.errors(), [])
        self.assertNotEqual(result.outputs.get("pause-comment"), "true")
        self.assertEqual(
            result.summary,
            "Claude review: requested (push, by @octocat, pull request #42)\n"
            f"Push reviews sent since a person last asked for a review: {count} of {limit}\n",
        )

    def assert_paused(self, result, comment, limit=3):
        self.assertEqual(self.decision(result), PAUSED, result.stdout)
        # Reaching the limit is an expected outcome, not an error: the run stays green and quiet.
        self.assertEqual(result.errors(), [])
        self.assertEqual(result.outputs.get("pause-comment", ""), "true" if comment else "")
        self.assertEqual(
            result.summary,
            "Claude review: skipped (push-review-limit)\n"
            f"Push reviews paused: the limit of {limit} was reached since a person last asked for a review\n",
        )

    def assert_failed(self, result, message):
        self.assertEqual(self.decision(result), LIMIT_FAILED, result.stdout)
        self.assertEqual(len(result.errors()), 1, result.stdout)
        self.assertIn(message, result.errors()[0])
        self.assertIn("no review was requested", result.errors()[0])
        self.assertEqual(result.summary, "Claude review: skipped (push-review-limit-check-failed)\n")
        self.assertNotEqual(result.outputs.get("pause-comment"), "true")


class GivenTheLimitInput(LimitTest):
    def test_a_limit_of_zero_sends_without_counting(self):
        result = self.settle(routes([push(9), push(8), push(7), push(6)]), limit="0")
        self.assertEqual(self.decision(result), PUSH)
        self.assertEqual(result.errors(), [])
        self.assertEqual(result.summary, "Claude review: requested (push, by @octocat, pull request #42)\n")
        self.assertEqual(self.stub.paths(), [PULL_PATH, REVIEWS_PATH])

    def test_a_limit_that_is_not_a_whole_number_from_0_to_100_fails_without_asking_github(self):
        for limit in ("", "-1", "101", "2.5", "three", "1e2", " 3", "\uff13", None):
            with self.subTest(limit=limit):
                self.assert_failed(self.settle(routes([]), limit=limit), "push-review-limit")
                self.assertEqual(self.stub.paths(), [])

    def test_the_largest_limit_is_100(self):
        self.assert_sent(self.settle(routes([push(9)]), limit="100"), 1, limit=100)


class GivenPushRequestsSentSinceAPersonAsked(LimitTest):
    def test_under_the_limit_the_request_is_sent(self):
        for sent in range(3):
            with self.subTest(sent=sent):
                runs = [push(10 + index) for index in range(sent)] + [reset_point(5, "ready")]
                self.assert_sent(self.settle(routes(runs)), sent)

    def test_at_the_limit_the_request_is_skipped(self):
        runs = [push(12), push(11), push(10), reset_point(5, "ready")]
        self.assert_paused(self.settle(routes(runs, comments={created(2): []})), comment=True)

    def test_past_the_limit_the_request_is_still_skipped(self):
        # A limit lowered after more were sent.
        runs = [push(14), push(13), push(12), push(11), push(10)]
        self.assert_paused(self.settle(routes(runs, comments={created(1): []}), limit="2"), comment=True, limit=2)

    def test_a_limit_of_one_pauses_after_one(self):
        self.assert_paused(self.settle(routes([push(10)], comments={created(0): []}), limit="1"), True, limit=1)

    def test_the_count_reads_the_calling_workflows_runs_and_the_jobs_of_the_runs_for_this_pull_request(self):
        runs = [push(11), Run(10, number=7, sent="push"), reset_point(5, "ready")]
        self.settle(routes(runs))
        self.assertEqual(
            self.stub.paths(),
            [PULL_PATH, REVIEWS_PATH, RUNS_PATH.format(page=1), JOBS_PATH.format(run=11), JOBS_PATH.format(run=5)],
        )
        for _, _, headers in self.stub.requests:
            self.assertEqual(headers.get("Authorization"), f"Bearer {TOKEN}")
            self.assertEqual(headers.get("X-GitHub-Api-Version"), "2022-11-28")

    def test_the_count_stops_at_the_limit_without_reading_older_runs(self):
        runs = [push(12), push(11), push(10), push(9), push(8)]
        self.settle(routes(runs, comments={created(2): []}))
        self.assertNotIn(JOBS_PATH.format(run=9), self.stub.paths())


class GivenAPersonAskedForAReview(LimitTest):
    def test_each_kind_of_request_a_person_makes_starts_the_count_again(self):
        for kind in ("ready", "comment-command", "requested-reviewer"):
            with self.subTest(kind=kind):
                runs = [push(13), reset_point(12, kind), push(11), push(10), push(9)]
                self.assert_sent(self.settle(routes(runs)), 1)
                # Counting stops there: older runs are not read.
                self.assertNotIn(JOBS_PATH.format(run=11), self.stub.paths())

    def test_a_request_a_person_made_that_was_not_sent_does_not_start_the_count_again(self):
        # The fire job is green, because its send step has continue-on-error, but the routine trigger refused it.
        for kind in ("ready", "comment-command", "requested-reviewer"):
            with self.subTest(kind=kind):
                runs = [push(13), reset_point(12, kind, marker="skipped"), push(11), push(10)]
                self.assert_paused(self.settle(routes(runs, comments={created(3): []})), comment=True)

    def test_a_comment_command_for_another_pull_request_does_not_start_the_count_again(self):
        runs = [push(13), reset_point(12, "comment-command", number=7), push(11), push(10)]
        self.assert_paused(self.settle(routes(runs, comments={created(3): []})), comment=True)


class GivenRunsThatSentNothing(LimitTest):
    def assert_not_counted(self, *others):
        runs = [push(20), *others, push(10), reset_point(5, "ready")]
        self.assert_sent(self.settle(routes(runs)), 2)

    def test_a_push_the_routine_trigger_refused_is_not_counted(self):
        self.assert_not_counted(push(15, marker="skipped"))

    def test_a_refused_push_is_not_counted_whatever_name_github_gives_the_skipped_record_job(self):
        # GitHub may or may not work out a skipped job's name from its expressions.
        for name in (sent_job_name("push"), _yq(".jobs.record.name").strip(), "record"):
            with self.subTest(name=name):
                jobs = [
                    {"name": "review / fire", "status": "completed", "conclusion": "success"},
                    {"name": f"review / {name}", "status": "completed", "conclusion": "skipped"},
                ]
                self.assert_not_counted(Run(15, jobs=(200, json.dumps({"total_count": 2, "jobs": jobs}))))

    def test_a_push_whose_fire_job_did_not_run_or_failed_is_not_counted(self):
        for fire in ("skipped", "failure", "cancelled"):
            with self.subTest(fire=fire):
                self.assert_not_counted(Run(15, fire=fire))

    def test_a_push_whose_fire_job_has_not_finished_is_not_counted(self):
        for fire in ("queued", "in_progress"):
            with self.subTest(fire=fire):
                self.assert_not_counted(Run(15, fire=fire, status="in_progress", conclusion=None))

    def test_a_run_whose_calling_job_was_skipped_is_not_counted_and_its_jobs_are_not_read(self):
        # Such as a comment that does not mention the review agent.
        self.assert_not_counted(Run(15, event="issue_comment", conclusion="skipped"))
        self.assertNotIn(JOBS_PATH.format(run=15), self.stub.paths())

    def test_a_run_for_another_pull_request_is_not_counted_and_its_jobs_are_not_read(self):
        self.assert_not_counted(Run(15, number=7, sent="push"))
        self.assertNotIn(JOBS_PATH.format(run=15), self.stub.paths())

    def test_a_run_of_another_event_is_not_counted_and_its_jobs_are_not_read(self):
        self.assert_not_counted(Run(15, event="workflow_dispatch", numbers=[42], sent="push"))
        self.assertNotIn(JOBS_PATH.format(run=15), self.stub.paths())

    def test_the_current_run_is_left_out(self):
        self.assert_not_counted(push(int(CURRENT_RUN)))
        self.assertNotIn(JOBS_PATH.format(run=CURRENT_RUN), self.stub.paths())

    def test_runs_from_before_the_pull_request_was_opened_are_not_read(self):
        runs = [push(20), push(10), push(9, created_at="2026-11-30T09:00:00Z"), push(8)]
        self.assert_sent(self.settle(routes(runs)), 2)
        self.assertNotIn(JOBS_PATH.format(run=9), self.stub.paths())

    def test_a_run_of_a_pull_request_event_that_names_no_pull_request_has_its_jobs_read(self):
        # GitHub can leave a run's pull requests empty; its record job still names the pull request.
        self.assert_sent(self.settle(routes([push(20, numbers=[]), push(10, numbers=[]), reset_point(5, "ready")])), 2)


class GivenManyRuns(LimitTest):
    def test_the_count_reads_the_next_page_of_runs(self):
        others = [Run(1000 + index, number=7, sent="push") for index in range(150)]
        runs = [push(2000), *others, push(10), reset_point(5, "ready")]
        self.assert_sent(self.settle(routes(runs)), 2)
        self.assertIn(RUNS_PATH.format(page=2), self.stub.paths())

    def test_a_run_listed_twice_as_runs_move_between_pages_is_counted_once(self):
        others = [Run(1000 + index, number=7, sent="push") for index in range(99)]
        answers = routes([push(20), *others])
        second = [push(20).listing(0), push(10).listing(100), reset_point(5, "ready").listing(101)]
        answers[RUNS_PATH.format(page=2)] = (200, json.dumps({"total_count": 103, "workflow_runs": second}))
        for run in (push(10), reset_point(5, "ready")):
            answers[JOBS_PATH.format(run=run.id)] = run.jobs()
        self.assert_sent(self.settle(answers), 2)


class GivenThePauseComment(LimitTest):
    AT_LIMIT: ClassVar[list] = [push(12), push(11), push(10), reset_point(5, "ready")]
    SINCE = created(2)

    def comment(self, login=WORKFLOW_BOT, body=f"Push reviews are paused.\n\n{PAUSE_MARK}", at=None):
        return {"user": {"login": login}, "body": body, "created_at": at or created(0)}

    def test_the_first_time_the_limit_is_reached_the_comment_is_posted(self):
        result = self.settle(routes(self.AT_LIMIT, comments={self.SINCE: []}))
        self.assert_paused(result, comment=True)
        self.assertIn(COMMENTS_PATH.format(since=self.SINCE, page=1), self.stub.paths())

    def test_once_the_comment_is_posted_later_pushes_post_nothing(self):
        result = self.settle(routes(self.AT_LIMIT, comments={self.SINCE: [self.comment()]}))
        self.assert_paused(result, comment=False)

    def test_a_comment_posted_before_a_person_last_asked_does_not_count(self):
        # Since is when the comment was last changed; a comment edited since but written before still does not count.
        old = self.comment(at="2026-12-02T09:00:00Z")
        self.assert_paused(self.settle(routes(self.AT_LIMIT, comments={self.SINCE: [old]})), comment=True)

    def test_a_comment_by_anyone_else_does_not_count(self):
        for login in ("octocat", "cipherstash-agent", "github-actions"):
            with self.subTest(login=login):
                comments = {self.SINCE: [self.comment(login=login)]}
                self.assert_paused(self.settle(routes(self.AT_LIMIT, comments=comments)), comment=True)

    def test_a_comment_by_the_workflow_without_the_mark_does_not_count(self):
        comments = {self.SINCE: [self.comment(body="Push reviews are paused.")]}
        self.assert_paused(self.settle(routes(self.AT_LIMIT, comments=comments)), comment=True)

    def test_the_comment_on_a_later_page_counts(self):
        others = [self.comment(login="octocat") for _ in range(100)]
        answers = routes(self.AT_LIMIT, comments={self.SINCE: others})
        answers[COMMENTS_PATH.format(since=self.SINCE, page=2)] = (200, json.dumps([self.comment()]))
        self.assert_paused(self.settle(answers), comment=False)

    def test_comments_that_cannot_be_read_post_nothing_and_warn(self):
        for answer in ((500, "{}"), (200, "{}"), (200, "not json"), StubServer.DROP):
            with self.subTest(answer=answer):
                answers = routes(self.AT_LIMIT)
                answers[COMMENTS_PATH.format(since=self.SINCE, page=1)] = answer
                result = self.settle(answers)
                self.assert_paused(result, comment=False)
                self.assertEqual(len(result.warnings()), 1, result.stdout)
                self.assertIn("paused", result.warnings()[0])

    def test_after_a_person_asks_again_the_comment_is_posted_again(self):
        # The earlier comment came before the comment command, so it is older than the oldest Push request counted.
        runs = [push(22), push(21), push(20), reset_point(15, "comment-command"), push(12), push(11), push(10)]
        earlier = self.comment(at=created(4))
        self.assert_paused(self.settle(routes(runs, comments={self.SINCE: [earlier]})), comment=True)


class GivenNoClearCount(LimitTest):
    def answers_with(self, path, answer, runs=None):
        answers = routes(runs or [push(12), push(11), reset_point(5, "ready")])
        answers[path] = answer
        return answers

    def test_runs_that_cannot_be_read_fail_the_count(self):
        for answer, message in (
            ((403, '{"message":"Resource not accessible by integration"}'), "GitHub answered HTTP 403"),
            ((404, "{}"), "GitHub answered HTTP 404"),
            ((500, "{}"), "GitHub answered HTTP 500"),
            ((302, ""), "GitHub answered HTTP 302"),
            ((200, "not json"), "not a list of runs"),
            ((200, "[]"), "not a list of runs"),
            ((200, '{"workflow_runs": {}}'), "not a list of runs"),
            ((200, '{"workflow_runs": [{"id": "1"}]}'), "not a list of runs"),
            (StubServer.DROP, "Could not reach GitHub to read the calling workflow's runs"),
        ):
            with self.subTest(answer=answer):
                result = self.settle(self.answers_with(RUNS_PATH.format(page=1), answer))
                self.assert_failed(result, message)

    def test_runs_without_a_creation_time_or_pull_requests_fail_the_count(self):
        good = push(12).listing(0)
        for change in ({"created_at": None}, {"created_at": "yesterday"}, {"pull_requests": None},
                       {"pull_requests": [{"number": "42"}]}, {"event": None}, {"id": True}):
            with self.subTest(change=change):
                body = json.dumps({"total_count": 1, "workflow_runs": [{**good, **change}]})
                result = self.settle(self.answers_with(RUNS_PATH.format(page=1), (200, body)))
                self.assert_failed(result, "not a list of runs")

    def test_jobs_that_cannot_be_read_fail_the_count(self):
        for answer, message in (
            ((403, "{}"), "GitHub answered HTTP 403"),
            ((200, "not json"), "not a whole list of jobs"),
            ((200, '{"total_count": 1}'), "not a whole list of jobs"),
            ((200, '{"total_count": 101, "jobs": []}'), "not a whole list of jobs"),
            ((200, '{"total_count": 1, "jobs": [{"name": 7, "status": "completed"}]}'), "not a whole list of jobs"),
            (StubServer.DROP, "Could not reach GitHub to read the jobs of run 11"),
        ):
            with self.subTest(answer=answer):
                result = self.settle(self.answers_with(JOBS_PATH.format(run=11), answer))
                self.assert_failed(result, message)

    def test_a_record_job_that_did_not_finish_or_fail_cleanly_fails_the_count(self):
        # The fire job is green, so whether the request was sent is in the record job alone.
        for marker in ("failure", "cancelled", "in_progress"):
            with self.subTest(marker=marker):
                result = self.settle(routes([push(12), push(11, marker=marker), reset_point(5, "ready")]))
                self.assert_failed(result, "Cannot tell from the jobs of run 11 whether its review request was sent")

    def test_a_record_job_whose_name_cannot_be_read_fails_the_count(self):
        job = {"name": "review / sent: push request for pull request #42", "status": "completed",
               "conclusion": "success"}
        answer = (200, json.dumps({"total_count": 1, "jobs": [job]}))
        result = self.settle(self.answers_with(JOBS_PATH.format(run=11), answer))
        self.assert_failed(result, "Cannot tell from the jobs of run 11 whether its review request was sent")

    def test_a_run_still_going_whose_fire_job_finished_but_not_its_record_job_fails_the_count(self):
        run = Run(11, status="in_progress", conclusion=None)
        self.assert_failed(self.settle(routes([push(12), run, reset_point(5, "ready")])), "run 11")

    def test_too_many_runs_to_count_through_fail_the_count(self):
        runs = [Run(10000 + index, number=7, sent="push") for index in range(2000)]
        for index, run in enumerate(runs):
            run.created_at = created(index)
        self.assert_failed(self.settle(routes(runs)), "more than 2000 runs")

    def test_a_count_that_takes_too_long_fails(self):
        with StubServer(routes([push(12), push(11), reset_point(5, "ready")])) as stub:
            result = run_step("settle", "check", inputs(PUSH_REVIEW_LIMIT="3"), api_url=stub.url,
                              substitutions={"COUNT_SECONDS = 300": "COUNT_SECONDS = 0"})
        self.assert_failed(result, "took longer than 0 seconds")

    def test_a_pull_request_without_its_opening_time_fails_the_count(self):
        for created_at in (None, "", "2026-12-01"):
            with self.subTest(created_at=created_at):
                result = self.settle(routes([], pull=pull_request(created_at=created_at)))
                self.assert_failed(result, "does not say when it was opened")

    def test_a_workflow_ref_that_names_no_workflow_in_this_repository_fails_without_reading_runs(self):
        for ref in ("", "cipherstash/other/.github/workflows/claude-review.yml@refs/heads/main",
                    "cipherstash/example/.github/workflows/../x.yml@refs/heads/main",
                    "cipherstash/example/.github/workflows/claude-review.yml", "claude-review.yml"):
            with self.subTest(ref=ref):
                result = self.settle(routes([push(11)]), WORKFLOW_REF=ref)
                self.assert_failed(result, "calling workflow's ref")
                self.assertEqual(self.stub.paths(), [PULL_PATH, REVIEWS_PATH])

    def test_the_count_is_made_only_after_the_settle_wait_finds_the_push_still_the_last(self):
        for pull, reason in ((pull_request(head="0" * 40), "superseded"), (pull_request(draft=True), "draft")):
            with self.subTest(reason=reason):
                result = self.settle(routes([push(12), push(11), push(10)], pull=pull))
                self.assertEqual(self.decision(result), {"decision": "skip", "reason": reason})
                self.assertEqual(self.stub.paths(), [PULL_PATH])

    def test_a_push_that_changes_nothing_is_skipped_as_unchanged_without_counting(self):
        # A diff-unchanged push sends nothing, so it neither counts toward the limit nor pauses, even at the limit.
        answers = routes([push(12), push(11), push(10), reset_point(5, "ready")])
        answers.update(unchanged_routes())
        result = self.settle(answers)
        self.assertEqual(self.decision(result), unchanged_skip())
        self.assertEqual(result.errors(), [])
        self.assertEqual(result.warnings(), [])
        self.assertNotEqual(result.outputs.get("pause-comment"), "true")
        self.assertEqual(result.summary, "Claude review: skipped (diff-unchanged)\n")
        self.assertNotIn(RUNS_PATH.format(page=1), self.stub.paths())

    def test_a_push_whose_change_cannot_be_told_is_still_counted(self):
        # The unchanged-push check passes an unclear push on, with a warning; the limit still applies to it.
        answers = routes([push(12), push(11), push(10), reset_point(5, "ready")], comments={created(2): []})
        answers[REVIEWS_PATH] = (500, "{}")
        result = self.settle(answers)
        self.assert_paused(result, comment=True)
        self.assertEqual(len(result.warnings()), 1, result.stdout)
        self.assertIn("Could not tell whether the push changed the pull request", result.warnings()[0])


def attempt_job(name, attempt, status="completed", conclusion="success"):
    """One job of a run attempt, as GitHub lists it with filter=all."""
    return {
        "name": f"review / {name}",
        "status": status,
        "conclusion": conclusion if status == "completed" else None,
        "run_attempt": attempt,
    }


def push_attempt(attempt):
    """The jobs of an attempt that sent a Push request for pull request 42."""
    return [attempt_job(name, attempt) for name in ("decide", "settle", "fire", sent_job_name("push"))]


def jobs_answer(jobs):
    return (200, json.dumps({"total_count": len(jobs), "jobs": jobs}))


class GivenAnotherPullRequestsRunStillGoing(LimitTest):
    def test_a_comment_command_for_another_pull_request_whose_record_job_is_running_is_not_counted(self):
        other = reset_point(
            12, "comment-command", number=7, marker="in_progress", status="in_progress", conclusion=None
        )
        self.assert_sent(self.settle(routes([push(13), other, push(11), reset_point(5, "ready")])), 2)

    def test_a_comment_command_for_another_pull_request_that_is_still_reacting_is_not_counted(self):
        # Its record job finished, for pull request 7, but the run goes on while its react job runs.
        other = reset_point(12, "comment-command", number=7, status="in_progress", conclusion=None)
        self.assert_sent(self.settle(routes([push(13), other, push(11), reset_point(5, "ready")])), 2)

    def test_a_comment_command_for_this_pull_request_whose_record_job_is_running_still_fails_the_count(self):
        run = reset_point(12, "comment-command", marker="in_progress", status="in_progress", conclusion=None)
        result = self.settle(routes([push(13), run, push(11), reset_point(5, "ready")]))
        self.assert_failed(result, "Cannot tell from the jobs of run 12 whether its review request was sent")


class GivenARunReRun(LimitTest):
    def test_a_re_run_counts_the_push_request_its_earlier_attempt_sent(self):
        # "Re-run all jobs" on the run that sent the third Push request: attempt 1 sent it, attempt 2 is this one.
        jobs = [*push_attempt(1), attempt_job("decide", 2), attempt_job("settle", 2, status="in_progress")]
        current = push(int(CURRENT_RUN), status="in_progress", conclusion=None, jobs=jobs_answer(jobs))
        answers = routes([current, push(12), push(11), reset_point(5, "ready")], comments={created(2): []})
        result = self.settle(answers, runner={"GITHUB_RUN_ATTEMPT": "2"})
        self.assert_paused(result, comment=True)

    def test_each_attempt_of_a_run_that_sent_a_push_request_is_counted(self):
        twice = push(12, jobs=jobs_answer([*push_attempt(1), *push_attempt(2)]))
        answers = routes([twice, push(11), reset_point(5, "ready")], comments={created(1): []})
        self.assert_paused(self.settle(answers), comment=True)


if __name__ == "__main__":
    unittest.main()
