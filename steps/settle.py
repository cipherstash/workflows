"""The settle job's check: after the settle wait, is a Push request still the last push to a ready pull request?

Waits SETTLE_MINUTES, then reads the pull request once. Writes the step output decision: the decide job's decision,
passed on as it was written, if the pull request is still open, still not a draft and its head is still the commit
after the push; otherwise a skip with the reason closed, draft or superseded (a newer push), in that order. Anything
but a clear answer is the settle-check-failed skip, with an error annotation saying why.

Then, unless PUSH_REVIEW_LIMIT is 0, the Push review limit: the workflow keeps no state between runs, so it counts the
Push requests sent for the pull request since a person last asked for a review from the calling workflow's own runs,
newest first, leaving out this run. A run's record job, which runs only when the routine trigger accepted the request,
names the kind sent and the pull request. An accepted Push request counts one; an accepted Ready, comment command or
requested reviewer request is the reset point, where counting stops; a run that sent nothing is passed over. At the
limit, the request is skipped as push-review-limit, and the step output pause-comment is "true" unless the workflow's
pause comment is already on the pull request since the oldest Push request counted. Anything but a clear count is the
push-review-limit-check-failed skip, with an error, so a broken count never sends.

Writes the run summary's lines for the final decision and, for the limit, the count. The step never fails: it writes the
settle-check-failed skip first, so that if anything below breaks, that skip is what the fire job sees.

Inputs, all environment variables: GITHUB_TOKEN (the job's token, which can only read pull requests and actions),
DECISION (the decide job's decision), SETTLE_MINUTES (the settle wait), PUSH_REVIEW_LIMIT, WORKFLOW_REF (the calling
workflow's github.workflow_ref), RUN_ID (this run) and the runner's GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_OUTPUT
and GITHUB_STEP_SUMMARY.
Python's standard library only (3.10 features); tests/test_settle.py and tests/test_push_review_limit.py run this
file.
"""

import json
import os
import re
import time
import urllib.request
from collections.abc import Iterator
from typing import Any

from helpers import Unreachable, error, github_headers, output, report_summary, send, summary, warning

FAILED = '{"decision":"skip","reason":"settle-check-failed"}'
SECONDS_PER_MINUTE = 60
# The longest settle wait, in minutes. The settle job's timeout-minutes leaves room for it and the check.
MAX_MINUTES = 30
# The most of an answer's body that is read. A pull request is far smaller; a larger answer is not one.
MAX_BODY_BYTES = 1024 * 1024

# The largest Push review limit.
MAX_LIMIT = 100
# Runs and comments are read this many to a page, GitHub's most.
PER_PAGE = 100
# The most pages of the calling workflow's runs, and of the pull request's comments, read for the Push review limit.
MAX_RUN_PAGES = 20
MAX_COMMENT_PAGES = 10
# The most of a list's body that is read: a page of 100 runs, each with its repositories, is a few MiB.
MAX_LIST_BYTES = 16 * 1024 * 1024
# Seconds the count may take in all, and then again the check for the pause comment. The settle job's timeout-minutes
# leaves room for both after the longest wait.
COUNT_SECONDS = 300
# The account the pause job's token posts as, and the hidden text its comment carries (steps/pause.py writes both).
WORKFLOW_ACCOUNT = "github-actions[bot]"
PAUSE_MARK = "<!-- cipherstash-workflows:push-review-limit -->"
# The name the record job gets when the routine trigger accepted a request: the kind and the pull request's number.
# It must match the record job's name in .github/workflows/claude-review.yml.
SENT_PREFIX = "sent: "
SENT_JOB = re.compile(r"sent: (push|ready|comment-command|requested-reviewer) request for pull request ([1-9][0-9]*)")
# github.workflow_ref: owner/repository/.github/workflows/<file>@<ref>.
WORKFLOW_REF = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*)/\.github/workflows/([A-Za-z0-9_][A-Za-z0-9_.-]*\.ya?ml)@.+"
)
# A time as GitHub's REST API gives it, in UTC, so two compare as text.
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

# A whole number, of minutes or of Push requests, in ASCII digits.
WHOLE_NUMBER = re.compile(r"[0-9]+")
# A commit id, as the request decision accepts one: exactly 40 lower-case hex characters.
COMMIT = re.compile(r"[0-9a-f]{40}")
# The runner's owner/repository, which goes into the URL: each part starts with a letter, digit or underscore, which
# keeps "." and ".." out.
REPOSITORY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")


class CheckFailed(Exception):
    """Whether the push was superseded could not be checked; the message says why."""


class LimitCheckFailed(Exception):
    """How many Push requests were sent could not be counted; the message says why."""


def skip(reason: str) -> dict[str, Any]:
    return {"decision": "skip", "reason": reason}


def push_request(value: str) -> tuple[dict[str, Any], int, str]:
    """The decide job's decision, its pull request's number and the commit after the push, or CheckFailed."""
    try:
        decision = json.loads(value)
    except ValueError:
        decision = None
    if not isinstance(decision, dict) or decision.get("decision") != "fire" or decision.get("kind") != "push":
        raise CheckFailed("The decision passed to the settle wait is not a Push request")
    pull_request = decision.get("pull_request")
    number = pull_request.get("number") if isinstance(pull_request, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise CheckFailed("The Push request names no pull request")
    head_sha = decision.get("head_sha")
    if not isinstance(head_sha, str) or not COMMIT.fullmatch(head_sha):
        raise CheckFailed("The Push request names no commit after the push, so a newer push cannot be told from it")
    return decision, number, head_sha


def wait_seconds(minutes: str) -> float:
    if not WHOLE_NUMBER.fullmatch(minutes) or int(minutes) > MAX_MINUTES:
        raise CheckFailed(f"The settle-minutes input is not a whole number of minutes from 0 to {MAX_MINUTES}")
    return int(minutes) * SECONDS_PER_MINUTE


def read_pull_request(token: str, number: int) -> dict[str, Any]:
    """The pull request as GitHub's REST API gives it, read once, with no retry and no redirect followed."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPOSITORY.fullmatch(repository):
        raise CheckFailed("The runner's repository is not a valid owner/repository name")
    # The URL starts with the runner's GITHUB_API_URL, which no input can change.
    request = urllib.request.Request(  # noqa: S310
        f"{os.environ['GITHUB_API_URL']}/repos/{repository}/pulls/{number}", headers=github_headers(token)
    )
    try:
        # Read with the time limit running: a 200's body is the answer, so one cut off is a failed check.
        status, body = send(request, read_ok_bytes=MAX_BODY_BYTES + 1)
    except Unreachable as failure:
        raise CheckFailed(f"Could not reach GitHub to read the pull request ({failure.kind})") from None
    if status != 200:
        raise CheckFailed(f"Cannot read pull request #{number}: GitHub answered HTTP {status}")
    try:
        pull = json.loads(body) if len(body) <= MAX_BODY_BYTES else None
    except ValueError:
        pull = None
    head = pull.get("head") if isinstance(pull, dict) else None
    if not (
        isinstance(pull, dict)
        and isinstance(pull.get("state"), str)
        and isinstance(pull.get("draft"), bool)
        and isinstance(head, dict)
        and isinstance(head.get("sha"), str)
    ):
        raise CheckFailed(f"Cannot read pull request #{number}: GitHub's answer was not a pull request")
    return pull


def review_limit(text: str) -> int:
    if not WHOLE_NUMBER.fullmatch(text) or int(text) > MAX_LIMIT:
        raise LimitCheckFailed(f"The push-review-limit input is not a whole number from 0 to {MAX_LIMIT}")
    return int(text)


def get_json(token: str, path: str, what: str, deadline: float) -> Any:
    """GitHub's answer to a GET of path, as JSON, read once, with no retry and no redirect followed. Anything but a
    clear answer before the deadline (a time.monotonic() value) is LimitCheckFailed, naming what was being read."""
    if time.monotonic() > deadline:
        raise LimitCheckFailed(f"Counting the Push requests sent took longer than {COUNT_SECONDS} seconds")
    # The URL starts with the runner's GITHUB_API_URL, which no input can change; every part of path is checked first.
    request = urllib.request.Request(f"{os.environ['GITHUB_API_URL']}{path}", headers=github_headers(token))  # noqa: S310
    try:
        status, body = send(request, read_ok_bytes=MAX_LIST_BYTES + 1)
    except Unreachable as failure:
        raise LimitCheckFailed(f"Could not reach GitHub to read {what} ({failure.kind})") from None
    if status != 200:
        raise LimitCheckFailed(f"Cannot read {what}: GitHub answered HTTP {status}")
    try:
        return json.loads(body) if len(body) <= MAX_LIST_BYTES else None
    except ValueError:
        return None


def calling_workflow(workflow_ref: str, repository: str) -> str:
    """The calling workflow's file name, from github.workflow_ref, which in a reusable workflow names the caller."""
    found = WORKFLOW_REF.fullmatch(workflow_ref)
    if found is None or found.group(1) != repository:
        raise LimitCheckFailed("The calling workflow's ref does not name a workflow file in this repository")
    return found.group(2)


def is_time(value: object) -> bool:
    return isinstance(value, str) and TIME.fullmatch(value) is not None


def listed_runs(token: str, repository: str, workflow: str, deadline: float) -> Iterator[dict[str, Any]]:
    """The calling workflow's runs, newest first, each once, page by page until GitHub has no more. Stops with
    LimitCheckFailed after MAX_RUN_PAGES pages, or at an answer that is not a list of runs."""
    seen: set[int] = set()
    for page in range(1, MAX_RUN_PAGES + 1):
        path = f"/repos/{repository}/actions/workflows/{workflow}/runs?per_page={PER_PAGE}&page={page}"
        answer = get_json(token, path, "the calling workflow's runs", deadline)
        runs = answer.get("workflow_runs") if isinstance(answer, dict) else None
        if not isinstance(runs, list) or not all(valid_run(run) for run in runs):
            raise LimitCheckFailed("Cannot read the calling workflow's runs: GitHub's answer was not a list of runs")
        for run in runs:
            if run["id"] not in seen:
                seen.add(run["id"])
                yield run
        if len(runs) < PER_PAGE:
            return
    raise LimitCheckFailed(f"The calling workflow has more than {MAX_RUN_PAGES * PER_PAGE} runs to count through")


def valid_run(run: object) -> bool:
    if not isinstance(run, dict):
        return False
    pulls = run.get("pull_requests")
    return (
        isinstance(run.get("id"), int)
        and not isinstance(run.get("id"), bool)
        and isinstance(run.get("event"), str)
        and is_time(run.get("created_at"))
        and isinstance(pulls, list)
        and all(isinstance(pull, dict) and isinstance(pull.get("number"), int) for pull in pulls)
    )


def needs_jobs(run: dict[str, Any], number: int) -> bool:
    """Whether the run could have sent a request for the pull request, so its jobs must be read. A run whose calling
    job was skipped, or that never started, ran nothing. A pull_request run lists its pull request, unless GitHub left
    the list empty; an issue_comment run lists none, so its jobs say which pull request it was for."""
    if run.get("conclusion") in ("skipped", "startup_failure"):
        return False
    if run["event"] in ("pull_request", "pull_request_target"):
        numbers = [pull["number"] for pull in run["pull_requests"]]
        return not numbers or number in numbers
    return bool(run["event"] == "issue_comment")


def sent_request(token: str, repository: str, run: dict[str, Any], number: int, deadline: float) -> str | None:
    """What the run sent for the pull request, from its jobs in every attempt: "push" for a Push request the routine
    trigger accepted, "person" for an accepted Ready, comment command or requested reviewer request, or None for
    nothing. Raises LimitCheckFailed when the jobs cannot say."""
    what = f"the jobs of run {run['id']}"
    path = f"/repos/{repository}/actions/runs/{run['id']}/jobs?filter=all&per_page={PER_PAGE}"
    answer = get_json(token, path, what, deadline)
    jobs = answer.get("jobs") if isinstance(answer, dict) else None
    total = answer.get("total_count") if isinstance(answer, dict) else None
    if not (
        isinstance(jobs, list)
        and isinstance(total, int)
        and total <= len(jobs)
        and all(
            isinstance(job, dict) and isinstance(job.get("name"), str) and isinstance(job.get("status"), str)
            for job in jobs
        )
    ):
        raise LimitCheckFailed(f"Cannot read {what}: GitHub's answer was not a whole list of jobs")
    fired = False
    found: str | None = None
    for job in jobs:
        # Inside a reusable workflow, GitHub names a job "<calling job's name> / <job's name>".
        name = job["name"].rsplit(" / ", 1)[-1]
        finished = job["status"] == "completed"
        if name == "fire" and finished and job.get("conclusion") == "success":
            fired = True
        if not name.startswith(SENT_PREFIX) or (finished and job.get("conclusion") == "skipped"):
            continue
        sent = SENT_JOB.fullmatch(name)
        if not finished or job.get("conclusion") != "success" or sent is None:
            raise LimitCheckFailed(f"Cannot tell from {what} whether its review request was sent")
        if int(sent.group(2)) == number:
            found = "push" if sent.group(1) == "push" else "person"
    if found is None and fired and run.get("status") != "completed":
        # The fire job finished, but the record job that says whether the request was sent has not yet.
        raise LimitCheckFailed(f"Cannot tell from {what} whether its review request was sent")
    return found


def count_push_requests(
    token: str, number: int, opened: str, limit: int, workflow_ref: str, run_id: str
) -> tuple[int, str | None]:
    """How many Push requests the calling workflow's earlier runs sent for the pull request since a person last asked
    for a review, counting no further than limit, and when the oldest run counted was created."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    workflow = calling_workflow(workflow_ref, repository)
    deadline = time.monotonic() + COUNT_SECONDS
    count, oldest = 0, None
    for run in listed_runs(token, repository, workflow, deadline):
        # Runs come newest first, and none from before the pull request was opened can be for it.
        if run["created_at"] < opened:
            break
        if str(run["id"]) == run_id or not needs_jobs(run, number):
            continue
        sent = sent_request(token, repository, run, number, deadline)
        if sent == "person":
            break
        if sent == "push":
            count, oldest = count + 1, run["created_at"]
            if count >= limit:
                break
    return count, oldest


def pause_comment_posted(token: str, number: int, since: str) -> bool | None:
    """Whether this workflow has posted the pause comment on the pull request since the given time, or None if the
    comments could not be read. Only a comment by the workflow's own account that carries PAUSE_MARK counts."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    deadline = time.monotonic() + COUNT_SECONDS
    try:
        for page in range(1, MAX_COMMENT_PAGES + 1):
            path = f"/repos/{repository}/issues/{number}/comments?since={since}&per_page={PER_PAGE}&page={page}"
            comments = get_json(token, path, "the pull request's comments", deadline)
            if not isinstance(comments, list) or not all(isinstance(comment, dict) for comment in comments):
                return None
            for comment in comments:
                user = comment.get("user")
                body = comment.get("body")
                if (
                    isinstance(user, dict)
                    and user.get("login") == WORKFLOW_ACCOUNT
                    and isinstance(body, str)
                    and PAUSE_MARK in body
                    and is_time(comment.get("created_at"))
                    and comment["created_at"] >= since
                ):
                    return True
            if len(comments) < PER_PAGE:
                return False
    except LimitCheckFailed:
        return None
    return None


class Settled:
    """The settle job's result: the final decision, the summary's lines and whether to post the pause comment."""

    def __init__(self, decision: dict[str, Any], note: str = "", pause_comment: bool = False) -> None:
        self.decision = decision
        self.note = note
        self.pause_comment = pause_comment


def settle(token: str, value: str, minutes: str, limit_text: str, workflow_ref: str, run_id: str) -> Settled:
    decision, number, head_sha = push_request(value)
    seconds = wait_seconds(minutes)
    limit = review_limit(limit_text)
    # An empty token stops here, before the wait, so it never reaches a request.
    if not token:
        raise CheckFailed("The settle job has no token to read the pull request with")
    time.sleep(seconds)
    pull = read_pull_request(token, number)
    if pull["state"] != "open":
        return Settled(skip("closed"))
    if pull["draft"]:
        return Settled(skip("draft"))
    if pull["head"]["sha"] != head_sha:
        return Settled(skip("superseded"))
    if limit == 0:
        return Settled(decision)
    if not is_time(pull.get("created_at")):
        raise LimitCheckFailed(f"Cannot read pull request #{number}: GitHub's answer does not say when it was opened")
    count, oldest = count_push_requests(token, number, pull["created_at"], limit, workflow_ref, run_id)
    if count < limit or oldest is None:
        return Settled(decision, f"Push reviews sent since a person last asked for a review: {count} of {limit}")
    note = f"Push reviews paused: the limit of {limit} was reached since a person last asked for a review"
    # A pause comment posted before the oldest Push request counted was posted before a person last asked for a
    # review, so it does not count.
    posted = pause_comment_posted(token, number, oldest)
    if posted is None:
        warning(
            "Could not tell whether the pull request already has the comment saying Push reviews are paused, so none "
            "was posted"
        )
    return Settled(skip("push-review-limit"), note, pause_comment=posted is False)


try:
    output("decision", FAILED)
    value = os.environ.get("DECISION", "")
    try:
        settled = settle(
            os.environ.get("GITHUB_TOKEN", ""),
            value,
            os.environ.get("SETTLE_MINUTES", ""),
            os.environ.get("PUSH_REVIEW_LIMIT", ""),
            os.environ.get("WORKFLOW_REF", ""),
            os.environ.get("RUN_ID", ""),
        )
    except CheckFailed as failure:
        error(f"{failure}; no review was requested")
        settled = Settled(json.loads(FAILED))
    except LimitCheckFailed as failure:
        error(f"{failure}; no review was requested")
        settled = Settled(skip("push-review-limit-check-failed"))
    final = settled.decision
    report_summary(summary(final))
    if settled.note:
        report_summary(settled.note)
    if settled.pause_comment:
        output("pause-comment", "true")
    # A fire is passed on as the decide job wrote it. It is written last, so a failure before it leaves the skip.
    output("decision", value if final.get("decision") == "fire" else json.dumps(final, separators=(",", ":")))
except Exception as failure:  # noqa: BLE001 The settle-check-failed skip, written first, stands.
    error(f"Could not check whether the push was superseded ({type(failure).__name__}); no review was requested")
