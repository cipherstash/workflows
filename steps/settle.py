"""The settle job's check: after the settle wait, is a Push request still the last push to a ready pull request?

Waits SETTLE_MINUTES, then reads the pull request once. Writes the step output decision: the decide job's decision,
passed on as it was written, if the pull request is still open, still not a draft and its head is still the commit
after the push; otherwise a skip with the reason closed, draft or superseded (a newer push), in that order. Anything
but a clear answer is the settle-check-failed skip, with an error annotation saying why. Writes the run summary's line
for the final decision. The step never fails: it writes the settle-check-failed skip first, so that if anything below
breaks, that skip is what the fire job sees.

Inputs, all environment variables: GITHUB_TOKEN (the job's token, which can only read pull requests), DECISION (the
decide job's decision), SETTLE_MINUTES (the settle wait) and the runner's GITHUB_API_URL, GITHUB_REPOSITORY,
GITHUB_OUTPUT and GITHUB_STEP_SUMMARY.
Python's standard library only (3.10 features); tests/test_settle.py runs this file.
"""

import json
import os
import re
import time
import urllib.request
from typing import Any

from helpers import Unreachable, error, github_headers, output, report_summary, send, summary

FAILED = '{"decision":"skip","reason":"settle-check-failed"}'
SECONDS_PER_MINUTE = 60
# The longest settle wait, in minutes. The settle job's timeout-minutes leaves room for it and the check.
MAX_MINUTES = 30
# The most of an answer's body that is read. A pull request is far smaller; a larger answer is not one.
MAX_BODY_BYTES = 1024 * 1024

# A whole number of minutes, in ASCII digits.
MINUTES = re.compile(r"[0-9]+")
# A commit id, as the request decision accepts one: exactly 40 lower-case hex characters.
COMMIT = re.compile(r"[0-9a-f]{40}")
# The runner's owner/repository, which goes into the URL: each part starts with a letter, digit or underscore, which
# keeps "." and ".." out.
REPOSITORY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")


class CheckFailed(Exception):
    """Whether the push was superseded could not be checked; the message says why."""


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
    if not MINUTES.fullmatch(minutes) or int(minutes) > MAX_MINUTES:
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


def settle(token: str, value: str, minutes: str) -> dict[str, Any]:
    decision, number, head_sha = push_request(value)
    seconds = wait_seconds(minutes)
    # An empty token stops here, before the wait, so it never reaches a request.
    if not token:
        raise CheckFailed("The settle job has no token to read the pull request with")
    time.sleep(seconds)
    pull = read_pull_request(token, number)
    if pull["state"] != "open":
        return skip("closed")
    if pull["draft"]:
        return skip("draft")
    if pull["head"]["sha"] != head_sha:
        return skip("superseded")
    return decision


try:
    output("decision", FAILED)
    value = os.environ.get("DECISION", "")
    try:
        final = settle(os.environ.get("GITHUB_TOKEN", ""), value, os.environ.get("SETTLE_MINUTES", ""))
    except CheckFailed as failure:
        error(f"{failure}; no review was requested")
        final = json.loads(FAILED)
    report_summary(summary(final))
    # A fire is passed on as the decide job wrote it. It is written last, so a failure before it leaves the skip.
    output("decision", value if final.get("decision") == "fire" else json.dumps(final, separators=(",", ":")))
except Exception as failure:  # noqa: BLE001 The settle-check-failed skip, written first, stands.
    error(f"Could not check whether the push was superseded ({type(failure).__name__}); no review was requested")
