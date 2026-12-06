"""The pause job's step: posts the comment saying Push reviews are paused on a pull request at the Push review limit.

Runs only when the settle job skipped a Push request as push-review-limit and found no such comment since a person last
asked for a review. Only HTTP 201 counts as posted. Anything else is a warning annotation and a failed step, which the
step's continue-on-error keeps from turning the check red. A missing comment is cosmetic: this step never reports an
error.

Inputs, all environment variables: GITHUB_TOKEN (the job's token, which needs pull-requests: write), DECISION (the
decide job's decision), REVIEW_AGENT and PUSH_REVIEW_LIMIT (the workflow's inputs), and the runner's GITHUB_API_URL and
GITHUB_REPOSITORY.
Python's standard library only (3.10 features); tests/test_pause.py runs this file.
"""

import json
import os
import re
import sys
import urllib.request

try:
    from helpers import Unreachable, github_headers, send, warning
except Exception as failure:  # noqa: BLE001 A broken helper module is still only a warning, like any other failure.
    print(
        f"::warning::Could not post the comment saying Push reviews are paused: the shared helper module could not be "
        f"loaded ({type(failure).__name__}); Push reviews are still paused",
        flush=True,
    )
    sys.exit(1)

# The hidden text that tells a later run's settle job this comment is there (steps/settle.py's PAUSE_MARK).
PAUSE_MARK = "<!-- cipherstash-workflows:push-review-limit -->"
# A GitHub login: letters, digits and hyphens, at most 39 characters, starting with a letter or digit.
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
# The Push review limit, as the settle job accepts it, from 1 (0 never pauses) to 100.
LIMIT = re.compile(r"[1-9][0-9]?|100")


class NotPosted(Exception):
    """The comment was not posted; the message says why."""


def pull_request_number(decision: str) -> int:
    try:
        pull_request = json.loads(decision).get("pull_request")
    except (ValueError, AttributeError):
        pull_request = None
    number = pull_request.get("number") if isinstance(pull_request, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise NotPosted("Could not post the comment saying Push reviews are paused: the decision names no pull request")
    return number


def comment(review_agent: str, limit: str) -> str:
    """The comment's text. Only a valid login and limit go into it, so no input can add to it."""
    if limit == "1":
        sent = "1 Push review has"
    elif LIMIT.fullmatch(limit):
        sent = f"{limit} Push reviews have"
    else:
        sent = "The most Push reviews allowed have"
    ask = f"comment `@{review_agent} review`" if LOGIN.fullmatch(review_agent) else "post a comment command"
    return (
        f"Push reviews are paused on this pull request. {sent} been sent since a person last asked for a review, so "
        "later pushes are not reviewed.\n\n"
        f"To get another review, {ask}. That, requesting a review from the review agent, or marking the pull request "
        f"ready for review also starts the count again.\n\n{PAUSE_MARK}"
    )


def post(url: str, token: str, body: str) -> int:
    """POSTs the comment to url once and returns the answer's status. There is no retry: a second try could post the
    comment twice. The token is only ever a request header."""
    # The URL is the runner's GITHUB_API_URL with a digits-only part added, so no event field can choose its scheme.
    request = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps({"body": body}, separators=(",", ":")).encode("utf-8"),
        method="POST",
        headers={**github_headers(token), "Content-Type": "application/json"},
    )
    try:
        status, _ = send(request)
    except Unreachable as failure:
        raise NotPosted(
            f"Could not reach GitHub to post the comment saying Push reviews are paused ({failure.kind}); Push "
            "reviews are still paused"
        ) from None
    return status


def pause(token: str, decision: str, review_agent: str, limit: str) -> None:
    number = pull_request_number(decision)
    if not token:
        raise NotPosted("Could not post the comment saying Push reviews are paused: GITHUB_TOKEN is empty")
    api_url, repository = os.environ["GITHUB_API_URL"], os.environ["GITHUB_REPOSITORY"]
    status = post(f"{api_url}/repos/{repository}/issues/{number}/comments", token, comment(review_agent, limit))
    if status != 201:
        raise NotPosted(
            f"Could not post the comment saying Push reviews are paused (HTTP {status}); Push reviews are still "
            "paused. Check that the calling job grants pull-requests: write"
        )
    print(f"Posted the comment saying Push reviews are paused on pull request #{number}", flush=True)


try:
    pause(
        os.environ.get("GITHUB_TOKEN", ""),
        os.environ.get("DECISION", ""),
        os.environ.get("REVIEW_AGENT", ""),
        os.environ.get("PUSH_REVIEW_LIMIT", ""),
    )
except NotPosted as failure:
    warning(str(failure))
    sys.exit(1)
except Exception as failure:  # noqa: BLE001 Anything unexpected is reported by its kind only.
    warning(f"Could not post the comment saying Push reviews are paused: the step broke ({type(failure).__name__})")
    sys.exit(1)
