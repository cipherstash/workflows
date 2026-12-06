"""The settle job's check: after the settle wait, is a Push request still the last push to a ready pull request, and
does it change what the pull request adds and removes?

Waits SETTLE_MINUTES, then reads the pull request once. Writes the step output decision: the decide job's decision,
passed on as it was written, if the pull request is still open, still not a draft and its head is still the commit
after the push; otherwise a skip with the reason closed, draft or superseded (a newer push), in that order. Anything
but a clear answer is the settle-check-failed skip, with an error annotation saying why.

Then the unchanged-push check: a push that leaves the pull request adding and removing the same lines, at the same
places, as at the reviewed commit is the diff-unchanged skip. The reviewed commit is the one the review agent's last
review attestation on the pull request names, when it is the commit before the push or an ancestor of it. With no such
commit (no attestation, one by another account, or one whose commit is not on that history) the request is passed on.
Anything but a clear and complete answer from GitHub, such as a failed or truncated comparison, passes the request on
too, with a warning annotation saying why: an extra review costs less than a missed one.

Writes the run summary's line for the final decision. The step never fails: it writes the settle-check-failed skip
first, so that if anything below breaks, that skip is what the fire job sees.

Inputs, all environment variables: GITHUB_TOKEN (the job's token, which can only read pull requests and the
repository's contents), DECISION (the decide job's decision), SETTLE_MINUTES (the settle wait), REVIEW_AGENT (the
review agent's login) and the runner's GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_OUTPUT and GITHUB_STEP_SUMMARY.
Python's standard library only (3.10 features); tests/test_settle.py runs this file.
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Any

from helpers import Unreachable, error, github_headers, output, report_summary, send, summary, warning

FAILED = '{"decision":"skip","reason":"settle-check-failed"}'
SECONDS_PER_MINUTE = 60
# The longest settle wait, in minutes. The settle job's timeout-minutes leaves room for it and the check.
MAX_MINUTES = 30
# The most of an answer's body that is read. A pull request, or a page of its reviews, is far smaller; a larger answer
# is not one.
MAX_BODY_BYTES = 1024 * 1024
# The most of a comparison's body that is read. A larger answer is not a complete one.
MAX_COMPARISON_BYTES = 32 * 1024 * 1024
# Reviews are read 100 to a page; this many pages is the most read. A pull request with more is not checked.
PAGE_SIZE = 100
MAX_REVIEW_PAGES = 5
# GitHub lists at most this many files in a comparison, so a list this long may have been cut off.
MAX_FILES = 300

# A whole number of minutes, in ASCII digits.
MINUTES = re.compile(r"[0-9]+")
# A commit id, as the request decision accepts one: exactly 40 lower-case hex characters.
COMMIT = re.compile(r"[0-9a-f]{40}")
# The runner's owner/repository, which goes into the URL: each part starts with a letter, digit or underscore, which
# keeps "." and ".." out.
REPOSITORY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
# A GitHub login, as the request decision accepts one for the review agent.
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
# A review attestation, as the review agent posts one: a review whose body starts with this heading, and which names
# the commit it reviewed, by an id of at least 7 hex characters, on a line of its own starting "Reviewed `<id>`".
ATTESTATION = re.compile(r"\A\s*## Review attestation[ \t]*\r?\n")
REVIEWED = re.compile(r"^Reviewed `([0-9a-f]{7,40})`", re.M)
# A hunk header of a unified diff. The line numbers are dropped; the section heading after it (the function or block
# the hunk is in, as git finds it) is kept.
HUNK = re.compile(r"@@ -[0-9]+(?:,[0-9]+)? \+[0-9]+(?:,[0-9]+)? @@(.*)")


class CheckFailed(Exception):
    """Whether the push was superseded could not be checked; the message says why."""


class Unclear(Exception):
    """Whether the push changed the pull request's changes could not be told; the message says why."""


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


def repository_request(token: str, path: str) -> urllib.request.Request:
    """A GET request for path under the runner's repository in GitHub's REST API."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPOSITORY.fullmatch(repository):
        raise CheckFailed("The runner's repository is not a valid owner/repository name")
    # The URL starts with the runner's GITHUB_API_URL, which no input can change.
    return urllib.request.Request(  # noqa: S310
        f"{os.environ['GITHUB_API_URL']}/repos/{repository}/{path}", headers=github_headers(token)
    )


def read_pull_request(token: str, number: int) -> dict[str, Any]:
    """The pull request as GitHub's REST API gives it, read once, with no retry and no redirect followed."""
    request = repository_request(token, f"pulls/{number}")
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


def read(token: str, path: str, what: str, limit: int) -> Any:
    """The JSON answer to a GET of path, read once, with no retry and no redirect followed, or Unclear. what names the
    answer in messages."""
    try:
        status, body = send(repository_request(token, path), read_ok_bytes=limit + 1)
    except Unreachable as failure:
        raise Unclear(f"could not reach GitHub to read {what} ({failure.kind})") from None
    if status != 200:
        raise Unclear(f"GitHub answered HTTP {status} when asked for {what}")
    if len(body) > limit:
        raise Unclear(f"GitHub's answer for {what} was larger than this check reads")
    try:
        return json.loads(body)
    except ValueError:
        raise Unclear(f"GitHub's answer for {what} was not JSON") from None


def attested_commit(token: str, number: int, agent: str) -> str | None:
    """The commit the review agent's last review attestation on the pull request names, or None if it posted none, or
    its last one does not name the commit its review was posted on, so which commit it covered is not clear."""
    what = "the pull request's reviews"
    last = None
    for page in range(1, MAX_REVIEW_PAGES + 1):
        items = read(token, f"pulls/{number}/reviews?per_page={PAGE_SIZE}&page={page}", what, MAX_BODY_BYTES)
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise Unclear(f"GitHub's answer was not a page of {what}")
        for item in items:
            user = item.get("user")
            login = user.get("login") if isinstance(user, dict) else None
            body = item.get("body")
            # GitHub logins are not case-sensitive. Only the review agent's attestations count, so another account
            # cannot move the reviewed commit.
            by_agent = isinstance(login, str) and login.lower() == agent.lower()
            if by_agent and isinstance(body, str) and ATTESTATION.match(body):
                last = item
        if len(items) < PAGE_SIZE:
            break
    else:
        raise Unclear(f"the pull request has more reviews than the {MAX_REVIEW_PAGES * PAGE_SIZE} this check reads")
    if last is None:
        return None
    named = REVIEWED.search(last["body"])
    commit = last.get("commit_id")
    if named is None or not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        return None
    return commit if commit.startswith(named.group(1)) else None


def is_ancestor(token: str, commit: str, descendant: str) -> bool:
    """Whether commit is descendant or one of its ancestors, from GitHub's comparison of the two, or Unclear."""
    if commit == descendant:
        return True
    what = f"the comparison of commit {commit} with commit {descendant}"
    comparison = read(token, f"compare/{commit}...{descendant}", what, MAX_COMPARISON_BYTES)
    status = comparison.get("status") if isinstance(comparison, dict) else None
    if status not in ("ahead", "behind", "diverged", "identical"):
        raise Unclear(f"GitHub's answer for {what} was not a comparison")
    # "ahead": descendant has commits that commit has not, and none the other way.
    return status in ("ahead", "identical")


def hunks(patch: str, what: str) -> tuple[str, ...]:
    """A file's patch with the line numbers taken out of its hunk headers, so an edit that only moved up or down the
    file reads the same. The section headings and the context lines stay: they place each edit."""
    lines = []
    for line in patch.split("\n"):
        # A line of a hunk starts with " ", "+", "-" or "\", so a line starting "@@" is a hunk header.
        if not line.startswith("@@"):
            lines.append(line)
            continue
        header = HUNK.fullmatch(line)
        if header is None:
            raise Unclear(f"{what} has a patch whose hunk header cannot be read")
        lines.append("@@" + header.group(1))
    if patch and not lines[0].startswith("@@"):
        raise Unclear(f"{what} has a patch that does not start with a hunk header")
    return tuple(lines)


def changes_at(token: str, base: str, commit: str) -> dict[str, tuple[Any, ...]]:
    """What the pull request adds and removes at commit, file by file, from GitHub's comparison of the base branch with
    it, or Unclear if that comparison is not clear and complete."""
    what = f"the comparison of the base branch with commit {commit}"
    path = f"compare/{urllib.parse.quote(base, safe='/')}...{commit}"
    comparison = read(token, path, what, MAX_COMPARISON_BYTES)
    files = comparison.get("files") if isinstance(comparison, dict) else None
    if not isinstance(files, list):
        raise Unclear(f"GitHub's answer for {what} lists no files")
    if len(files) >= MAX_FILES:
        raise Unclear(f"{what} lists {len(files)} files, and GitHub lists at most {MAX_FILES}, so it may be cut off")
    changes: dict[str, tuple[Any, ...]] = {}
    for file in files:
        name = file.get("filename") if isinstance(file, dict) else None
        status = file.get("status") if isinstance(file, dict) else None
        if not isinstance(file, dict) or not isinstance(name, str) or not isinstance(status, str) or name in changes:
            raise Unclear(f"GitHub's answer for {what} was not a list of changed files")
        patch = file.get("patch")
        contents = file.get("sha")
        if isinstance(patch, str):
            content: tuple[Any, ...] = ("patch", hunks(patch, what))
        elif isinstance(contents, str) and COMMIT.fullmatch(contents):
            # GitHub gives no patch for a binary file or a very large one: its contents' id stands for it, so any
            # change to it, even one a rebase made, counts.
            content = ("contents", contents)
        else:
            raise Unclear(f"{what} gives neither a patch nor the contents of a changed file")
        # A rename counts as a change, so the name it had goes in too.
        changes[name] = (status, file.get("previous_filename"), content)
    return changes


def unchanged(token: str, decision: dict[str, Any], number: int, head_sha: str, pull: dict[str, Any]) -> bool:
    """Whether the push leaves the pull request adding and removing what it did at the reviewed commit, or Unclear."""
    before = decision.get("before_sha")
    if not isinstance(before, str) or not COMMIT.fullmatch(before):
        print("The Push request names no commit before the push, so there is no reviewed commit to compare with")
        return False
    agent = os.environ.get("REVIEW_AGENT", "")
    if not LOGIN.fullmatch(agent):
        raise Unclear("the review agent's login is not a GitHub login, so its review attestations cannot be found")
    base = pull.get("base")
    base_ref = base.get("ref") if isinstance(base, dict) else None
    if not isinstance(base_ref, str) or not base_ref:
        raise Unclear("the pull request names no base branch")
    attested = attested_commit(token, number, agent)
    if attested is None:
        print("No review attestation by the review agent names the commit it reviewed, so none is compared with")
        return False
    if not is_ancestor(token, attested, before):
        print(f"The last reviewed commit, {attested}, is not the commit before the push or an ancestor of it")
        return False
    return changes_at(token, base_ref, attested) == changes_at(token, base_ref, head_sha)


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
    try:
        if unchanged(token, decision, number, head_sha, pull):
            return skip("diff-unchanged")
    except Unclear as why:
        warning(f"Could not tell whether the push changed the pull request: {why}; the review is requested")
    except Exception as failure:  # noqa: BLE001 Anything unexpected sends the request: a missed review costs more.
        warning(
            f"Could not tell whether the push changed the pull request ({type(failure).__name__}); "
            "the review is requested"
        )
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
