"""The self-test's verify step: checks that the review workflow requested a review from the stub routine, then, for a
comment command, that the comment got the review workflow's 👀 reaction, then waits for the stub's reply on the pull
request.

A push that the review workflow's settle wait skipped (superseded by a newer push, its pull request made a draft or
closed during the wait, or unchanged since the last reviewed commit) passes with a notice and no reply to wait for. The
skip passes only when the settle job's own decision (SETTLE_DECISION) is that skip, so the same skip from the decide
job fails, and only when the pull request (PULL_REQUEST_NUMBER), read once, is in the state the skip names: its head is
no longer the commit after the push (PUSHED_COMMIT), it is a draft, it is not open, or, for an unchanged push, it is
still open and ready at the commit after the push. So a settle wait that skips every push as superseded, draft or
closed fails. An unchanged push also fails when GitHub's comparison of the commit before the push (BEFORE_COMMIT) with
the commit after it shows only new commits, none a merge, that change files: such a push always changes what the
pull request adds and removes, so a settle wait that skips every push as diff-unchanged fails too.

Otherwise passes only when a comment on the pull request, by the stub routine's account (REPLY_AUTHOR), contains the
marker `integration-test: received` and this run attempt's link (`<server>/<repo>/actions/runs/<id>/attempts/<n>`),
which the review request includes and the stub echoes back. For a comment command, the comment that started the run
(COMMENT_ID) must also have an `eyes` reaction by REACTION_AUTHOR within REACTION_WAIT_SECONDS. Fails with one error
annotation that says what went wrong: no account to expect, the review workflow decided not to request a review
(naming the skip reason), the request was not of the kind the event makes, the request was not sent, the decision is
not for the comment that started the run, no 👀 reaction came in time, or no reply came within WAIT_SECONDS (saying
how many comments were read and how many carried the marker and this attempt's link but came from another author).

Inputs, all environment variables: DECISION, SETTLE_DECISION and SENT (the review workflow's outputs), EVENT_NAME and
EVENT_ACTION (the event that started the run), PULL_REQUEST_NUMBER, BEFORE_COMMIT and PUSHED_COMMIT (a push's pull
request and the commits before and after the push), COMMENT_ID (the id of the comment that started a comment
command's run), REPLY_AUTHOR (the login the stub routine posts as), REACTION_AUTHOR (the login the review workflow's
react job reacts as), GITHUB_TOKEN (the job's token, which only reads comments, reactions, pull requests and the
repository's contents) and the runner's GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_RUN_ID,
GITHUB_RUN_ATTEMPT, GITHUB_OUTPUT and GITHUB_STEP_SUMMARY.
Python's standard library only (3.10 features); tests/test_verify.py runs this file.
"""

import json
import os
import re
import sys
import time
import urllib.request
from typing import Any

from helpers import Unreachable, error, escaped, github_headers, send, warning

# How long to wait for the stub's reply in all, and between two reads of the comments, in seconds.
WAIT_SECONDS = 300
POLL_SECONDS = 15
# How long to wait for a comment command's 👀 reaction in all, and between two reads of the reactions, in seconds. The
# review workflow's react job has finished before this step starts, so the reaction is normally there at once.
REACTION_WAIT_SECONDS = 60
REACTION_POLL_SECONDS = 5
# The reaction the review workflow's react job adds, as GitHub's reactions API names it.
REACTION = "eyes"
# The text the stub's reply starts with, as its prompt asks.
MARKER = "integration-test: received"
# Comments and reactions are read 100 to a page; this many pages is the most read each time.
PAGE_SIZE = 100
MAX_PAGES = 30
# The most of a page's body that is read. A larger answer is not read as a page.
MAX_BODY_BYTES = 8 * 1024 * 1024

# A run attempt's link, as the review workflow's decide job writes it and the request decision accepts it.
RUN_URL = re.compile(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/[0-9]+/attempts/[0-9]+")
# A comment's id, which goes into a URL, so anything but ASCII digits is refused.
COMMENT_ID_PATTERN = re.compile(r"[0-9]+")
# The kind of review request each event the self-test runs on makes, by the event's name and action.
KINDS = {
    ("pull_request", "opened"): "ready",
    ("pull_request", "reopened"): "ready",
    ("pull_request", "ready_for_review"): "ready",
    ("pull_request", "review_requested"): "requested-reviewer",
    ("pull_request", "synchronize"): "push",
    ("issue_comment", "created"): "comment-command",
}
# HTTP statuses that reading the comments again cannot fix: the token or the pull request is wrong.
REFUSED = (401, 403, 404)
# The skips the settle wait makes of a push: a newer push superseded it, the pull request was made a draft or closed
# during the wait, or the push left the pull request adding and removing what it did at the last reviewed commit, such
# as a clean rebase. They are the review workflow working as designed, and pass, but only when the settle job made them:
# the decide job also skips a draft or closed pull request, and for a push the self-test tests, that is a fault.
SETTLED = ("superseded", "draft", "closed", "diff-unchanged")
# What happens next after each settle skip, for the notice.
NOT_REVIEWED = {
    "superseded": "a newer push came, whose run is tested unless its own request is skipped too",
    "draft": "the pull request was made a draft, and is reviewed again when it is marked ready",
    "closed": "the pull request was closed",
    "diff-unchanged": "the push changed nothing the last review did not already cover, such as a clean rebase",
}


class Failed(Exception):
    """The self-test failed; the message says why."""


class NotReviewed(Exception):
    """The settle wait skipped the push, by design, so there is no reply to wait for; the message names the reason."""


class Unread(Exception):
    """The comments or reactions could not be read this time; the message says why."""


class Tally:
    """What the reads of the comments have seen, for the timeout's message and for noticing each near-match once."""

    def __init__(self) -> None:
        self.read = 0  # comments read in the last pass over the pages
        self.ignored: set[Any] = set()  # near-matches from another author, by comment id, across all passes


def reply_author() -> str:
    """The login the stub routine posts as. Anyone can comment on a public pull request, so a copy of the marker from
    another account is not the stub's reply; an empty login would accept everyone, so it is an error."""
    login = os.environ.get("REPLY_AUTHOR", "").strip()
    if not login:
        raise Failed(
            "REPLY_AUTHOR is empty or missing, so there is no account whose reply to accept: "
            "set it to the login the stub routine posts as in the self-test workflow"
        )
    return login


def run_url() -> str:
    """This run attempt's link. A re-run has the same run id and a new attempt, so only the attempt's link tells a reply
    to this attempt from a reply to an earlier one."""
    url = "{}/{}/actions/runs/{}/attempts/{}".format(
        os.environ.get("GITHUB_SERVER_URL", ""),
        os.environ.get("GITHUB_REPOSITORY", ""),
        os.environ.get("GITHUB_RUN_ID", ""),
        os.environ.get("GITHUB_RUN_ATTEMPT", ""),
    )
    if not RUN_URL.fullmatch(url):
        raise Failed("Cannot work out this run's link from the runner's variables, so no reply can be matched to it")
    return url


def reaction_author() -> str:
    """The login the review workflow's react job adds the 👀 reaction as. Anyone can react to a comment, so a 👀 from
    another account is not the review workflow's; an empty login would accept everyone, so it is an error."""
    login = os.environ.get("REACTION_AUTHOR", "").strip()
    if not login:
        raise Failed(
            "REACTION_AUTHOR is empty or missing, so there is no account whose 👀 reaction to accept: "
            "set it to the login the review workflow's react job reacts as in the self-test workflow"
        )
    return login


def parsed(text: str) -> Any:
    """The JSON value of text, or None if it is not JSON."""
    try:
        return json.loads(text)
    except ValueError:
        return None


def requested_pull_request(
    decision: str, sent: str, name: str, action: str, settle_decision: str
) -> tuple[int, dict[str, Any]]:
    """The number of the pull request a review was requested for, and the decision, or Failed if none was, or it was
    not the kind of request the event makes. NotReviewed if the settle job skipped the push by design: the settle
    job's own decision, settle_decision, must be the same skip."""
    expected = KINDS.get((name, action))
    if expected is None:
        raise Failed(f"The self-test does not test a {name or '(missing)'} event with the action {action!r}")
    value = parsed(decision)
    if not isinstance(value, dict) or value.get("decision") not in ("fire", "skip"):
        raise Failed("The review workflow gave no decision to request a review: see its decide job")
    if value["decision"] == "skip":
        reason = value.get("reason")
        if expected == "push" and reason in SETTLED and parsed(settle_decision) == value:
            raise NotReviewed(str(reason))
        raise Failed(f"The review workflow decided not to request a review ({reason}): see its decide job")
    kind = value.get("kind")
    if kind != expected:
        raise Failed(
            f"The review workflow decided to request a review of the wrong kind ({kind}): a {action} event makes a "
            f"{expected} request. See its decide job"
        )
    if sent != "true":
        raise Failed(
            "The review workflow decided to request a review, but the request was not sent to the stub routine: "
            "see the error in its fire job. If its fire job was cancelled, the request may have been replaced by a "
            "newer request"
        )
    pull_request = value.get("pull_request")
    number = pull_request.get("number") if isinstance(pull_request, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise Failed("The review workflow's decision has no pull request number, so its comments cannot be read")
    return number, value


def triggering_comment(decision: dict[str, Any]) -> str:
    """The id of the comment that started this run, as digits, or Failed if it is not known or the decision is about
    another comment."""
    comment = os.environ.get("COMMENT_ID", "")
    if not COMMENT_ID_PATTERN.fullmatch(comment):
        raise Failed(
            "COMMENT_ID is empty or not a number, so the comment whose 👀 reaction to check is not known: "
            "set it to the id of the comment that started the run in the self-test workflow"
        )
    value = decision.get("comment_id")
    if isinstance(value, bool) or not isinstance(value, int) or str(value) != comment:
        raise Failed(
            f"The review workflow's decision is for comment {value!r}, not the comment that started this run "
            f"({comment}): see its decide job"
        )
    return comment


def listing_page(token: str, path: str, what: str, noun: str) -> list[Any]:
    """One page of a GitHub listing at path, such as a pull request's comments. what names the listing in messages,
    and noun its items."""
    # The URL starts with the runner's GITHUB_API_URL, which no input can change.
    request = urllib.request.Request(  # noqa: S310
        f"{os.environ['GITHUB_API_URL']}/{path}", headers=github_headers(token)
    )
    try:
        status, body = send(request, read_ok_bytes=MAX_BODY_BYTES + 1)
    except Unreachable as failure:
        raise Unread(f"Could not reach GitHub to read {what} ({failure.kind})") from None
    if status in REFUSED:
        raise Failed(f"GitHub answered HTTP {status} when asked for {what}: check the job's token")
    if status != 200:
        raise Unread(f"GitHub answered HTTP {status} when asked for {what}")
    try:
        items = json.loads(body) if len(body) <= MAX_BODY_BYTES else None
    except ValueError:
        items = None
    if not isinstance(items, list):
        raise Unread(f"GitHub's answer was not a page of {noun}")
    return items


def read_json(token: str, path: str, what: str) -> Any:
    """The JSON answer to a GET of the repository's path, read once, or Failed. what names the answer in messages."""
    # The URL starts with the runner's GITHUB_API_URL, which no input can change.
    request = urllib.request.Request(  # noqa: S310
        f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        headers=github_headers(token),
    )
    try:
        status, body = send(request, read_ok_bytes=MAX_BODY_BYTES + 1)
    except Unreachable as failure:
        raise Failed(f"Could not reach GitHub to read {what} ({failure.kind}), to check the settle skip") from None
    if status != 200:
        raise Failed(f"GitHub answered HTTP {status} when asked for {what}, to check the settle skip")
    return parsed(body.decode("utf-8", "replace")) if len(body) <= MAX_BODY_BYTES else None


def changes_files(token: str, before: str, pushed: str) -> bool:
    """Whether the push was only new commits on top of the commit before it, none a merge, that change files, from
    GitHub's comparison of the two, or Failed. Such a push changes what the pull request adds and removes: no merge
    means its merge base with the base branch stayed where it was, so a changed file is a changed diff. A rebase, a
    merge, an empty commit, or more commits than the comparison lists cannot be told apart from an unchanged push here,
    so they are not counted."""
    what = f"the comparison of commit {before} with commit {pushed}"
    comparison = read_json(token, f"compare/{before}...{pushed}", what)
    status = comparison.get("status") if isinstance(comparison, dict) else None
    if not isinstance(comparison, dict) or status not in ("ahead", "behind", "diverged", "identical"):
        raise Failed(f"GitHub's answer for {what} was not a comparison, so the settle skip cannot be checked")
    commits = comparison.get("commits")
    files = comparison.get("files")
    if status != "ahead" or not isinstance(commits, list) or not isinstance(files, list):
        return False
    if comparison.get("total_commits") != len(commits):
        return False
    merges = [c for c in commits if not isinstance(c, dict) or not isinstance(c.get("parents"), list)
              or len(c["parents"]) != 1]
    return not merges and len(files) > 0


def settled_state(token: str, reason: str) -> None:
    """Failed unless the pull request is in the state the settle skip reason names. Read once: the skip was made after
    the same read by the settle job, and a pull request does not leave these states by itself."""
    number = os.environ.get("PULL_REQUEST_NUMBER", "")
    pushed = os.environ.get("PUSHED_COMMIT", "")
    if not re.fullmatch(r"[1-9][0-9]*", number):
        raise Failed("PULL_REQUEST_NUMBER is not a pull request number, so the settle skip cannot be checked")
    if not re.fullmatch(r"[0-9a-f]{40}", pushed):
        raise Failed("PUSHED_COMMIT is not a commit id, so the settle skip cannot be checked")
    what = f"pull request #{number}"
    pull = read_json(token, f"pulls/{number}", what)
    head = pull.get("head") if isinstance(pull, dict) else None
    if not isinstance(pull, dict) or not isinstance(head, dict):
        raise Failed(f"GitHub's answer for {what} was not a pull request, so the settle skip cannot be checked")
    holds = {
        "superseded": head.get("sha") != pushed,
        "draft": pull.get("draft") is True,
        "closed": pull.get("state") != "open",
        # The settle job compared only a pull request still open and ready at the commit after the push.
        "diff-unchanged": pull.get("state") == "open" and pull.get("draft") is False and head.get("sha") == pushed,
    }
    if not holds.get(reason, False):
        raise Failed(
            f"The settle wait skipped the push as {reason}, but {what} is not in that state "
            f"(state {pull.get('state')!r}, draft {pull.get('draft')!r}, head {head.get('sha')!r}): see its settle job"
        )
    if reason != "diff-unchanged":
        return
    before = os.environ.get("BEFORE_COMMIT", "")
    # GitHub gives a commit of all zeros when there was no commit before the push.
    if not re.fullmatch(r"[0-9a-f]{40}", before) or before == "0" * 40:
        raise Failed("BEFORE_COMMIT is not a commit id, so the diff-unchanged skip cannot be checked")
    if changes_files(token, before, pushed):
        raise Failed(
            f"The settle wait skipped the push as diff-unchanged, but the push added commits after {before}, none a "
            "merge, that change files, which changes what the pull request adds and removes: see its settle job"
        )


def comments_page(token: str, number: int, page: int) -> list[Any]:
    path = f"repos/{os.environ['GITHUB_REPOSITORY']}/issues/{number}/comments?per_page={PAGE_SIZE}&page={page}"
    return listing_page(token, path, "the pull request's comments", "comments")


def reactions_page(token: str, comment: str, page: int) -> list[Any]:
    # Only the 👀 reactions, so a comment with many other reactions needs no more pages.
    path = (
        f"repos/{os.environ['GITHUB_REPOSITORY']}/issues/comments/{comment}/reactions"
        f"?content={REACTION}&per_page={PAGE_SIZE}&page={page}"
    )
    return listing_page(token, path, "the comment's reactions", "reactions")


def login_of(item: dict[str, Any]) -> str | None:
    """The login of the account in the item's user field, or None if it has none or is not a string."""
    user = item.get("user")
    login = user.get("login") if isinstance(user, dict) else None
    return login if isinstance(login, str) else None


def find_reaction(
    token: str, comment: str, author: str, deadline: float, ignored_ids: set[Any]
) -> dict[str, Any] | None:
    """The first 👀 reaction on the comment by `author` (compared without regard to case). A 👀 by anyone else is
    counted in ignored_ids, by its id. Stops looking at the deadline, even part way through the pages."""
    for page in range(1, MAX_PAGES + 1):
        reactions = reactions_page(token, comment, page)
        for found in reactions:
            if not isinstance(found, dict) or found.get("content") != REACTION:
                continue
            login = login_of(found)
            if login is not None and login.casefold() == author.casefold():
                return found
            ignored_ids.add(found.get("id", len(ignored_ids)))
        if len(reactions) < PAGE_SIZE or time.monotonic() >= deadline:
            break
    return None


def wait_for_reaction(token: str, comment: str, author: str) -> dict[str, Any]:
    deadline = time.monotonic() + REACTION_WAIT_SECONDS
    ignored_ids: set[Any] = set()
    problem = ""
    while True:
        try:
            found = find_reaction(token, comment, author, deadline, ignored_ids)
            problem = ""
        except Unread as failure:
            found = None
            problem = str(failure)
        if found is not None:
            return found
        if time.monotonic() + REACTION_POLL_SECONDS > deadline:
            break
        time.sleep(REACTION_POLL_SECONDS)
    message = (
        f"No 👀 reaction from @{author} on comment {comment} within {REACTION_WAIT_SECONDS:g} seconds, so the review "
        f"workflow did not acknowledge the comment command: see the warning in its react job. Of the comment's 👀 "
        f"reactions, {len(ignored_ids)} from other accounts were not counted"
    )
    if problem:
        message += f". The last read of the reactions failed: {problem}"
    raise Failed(message)


def write_summary(text: str, failure_note: str = "") -> None:
    """Appends text to the job summary, if there is one. If it cannot be written, a warning says so, with failure_note
    added."""
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as file:
                file.write(text)
        except OSError as failure:
            warning(f"Could not write the job summary ({type(failure).__name__}){failure_note}")


def report_reaction(found: dict[str, Any], comment: str) -> None:
    login = login_of(found)
    who = f"@{login}" if login is not None else "an unknown account"
    text = f"The comment command, comment {comment}, has the 👀 reaction from {who}"
    print(f"::notice title=Comment command reacted to::{escaped(text)}", flush=True)
    # The login is GitHub's, from the reaction, and goes in code formatting so it cannot add Markdown.
    write_summary(f"Self-test: the comment command, comment {comment}, has the 👀 reaction from `{who}`.\n\n")


def find_reply(
    token: str, number: int, url: str, author: str, deadline: float, tally: Tally
) -> dict[str, Any] | None:
    """The first comment on the pull request by `author` (compared without regard to case) that holds the marker and
    this run attempt's link, not a longer number. A comment that holds both but is by someone else is counted in
    tally and noticed once. Stops looking at the deadline, even part way through the pages."""
    names_this_run = re.compile(re.escape(url) + r"(?![0-9])")
    tally.read = 0
    for page in range(1, MAX_PAGES + 1):
        comments = comments_page(token, number, page)
        for comment in comments:
            if not isinstance(comment, dict):
                continue
            tally.read += 1
            found: dict[str, Any] = comment
            body = found.get("body")
            if not (isinstance(body, str) and MARKER in body and names_this_run.search(body)):
                continue
            login = login_of(found)
            if login is not None and login.casefold() == author.casefold():
                return found
            key = found.get("id", len(tally.ignored))
            if key not in tally.ignored:
                tally.ignored.add(key)
                # The login and the association come from the comment, so they are untrusted: escaped, and quoted.
                who = f"@{login}" if login is not None else "an unknown author"
                association = found.get("author_association")
                print(
                    "::notice title=Reply ignored::"
                    + escaped(
                        f"A comment with the marker and this attempt's link is by {who} (association {association}), "
                        f"not by the expected author @{author}, so it is ignored"
                    ),
                    flush=True,
                )
        if len(comments) < PAGE_SIZE or time.monotonic() >= deadline:
            break
    return None


def wait_for_reply(token: str, number: int, url: str, author: str) -> dict[str, Any]:
    deadline = time.monotonic() + WAIT_SECONDS
    tally = Tally()
    problem = ""
    while True:
        try:
            reply = find_reply(token, number, url, author, deadline, tally)
            problem = ""
        except Unread as failure:
            reply = None
            problem = str(failure)
        if reply is not None:
            return reply
        if time.monotonic() + POLL_SECONDS > deadline:
            break
        time.sleep(POLL_SECONDS)
    count = len(tally.ignored)
    message = (
        f"No reply from the stub routine within {WAIT_SECONDS:g} seconds: no comment on pull request #{number} by "
        f"@{author} contains `{MARKER}` and this run attempt's link, {url}. The last read took {tally.read} "
        f"{'comment' if tally.read == 1 else 'comments'} from the pull request, and in all {count} with the marker "
        f"and this attempt's link were ignored for being from another author. Check that the stub routine's prompt "
        f"asks it to post that comment, that it posts as @{author}, and "
        "that it can comment on this repository (see Self-test in the README)"
    )
    if problem:
        message += f". The last read of the comments failed: {problem}"
    raise Failed(message)


def report(reply: dict[str, Any]) -> None:
    login = login_of(reply)
    author = f"@{login}" if login is not None else "an unknown author"
    body = str(reply.get("body", ""))
    print(f"::notice title=Stub routine replied::{escaped(f'Reply from {author}: {body}')}", flush=True)
    # The summary is Markdown, not read as workflow commands. The fence is longer than any run of tildes in the reply.
    fence = "~" * max([3, *(len(run) + 1 for run in re.findall("~+", body))])
    # If the summary cannot be written, the reply was still found, so the test passed; only its record is missing.
    write_summary(
        f"Self-test: passed. The stub routine's reply, from {author}:\n\n{fence}\n{body}\n{fence}\n",
        "; the test passed",
    )


try:
    author = reply_author()
    url = run_url()
    token = os.environ.get("GITHUB_TOKEN", "")
    number, decision = requested_pull_request(
        os.environ.get("DECISION", ""),
        os.environ.get("SENT", ""),
        os.environ.get("EVENT_NAME", ""),
        os.environ.get("EVENT_ACTION", ""),
        os.environ.get("SETTLE_DECISION", ""),
    )
    if decision.get("kind") == "comment-command":
        comment = triggering_comment(decision)
        report_reaction(wait_for_reaction(token, comment, reaction_author()), comment)
    report(wait_for_reply(token, number, url, author))
except NotReviewed as skipped:
    try:
        settled_state(os.environ.get("GITHUB_TOKEN", ""), str(skipped))
    except Failed as failure:
        error(str(failure))
        sys.exit(1)
    text = f"The settle wait skipped the push ({skipped}), so it was not reviewed: {NOT_REVIEWED[str(skipped)]}"
    print(f"::notice title=Push not reviewed::{escaped(text)}", flush=True)
    write_summary(f"Self-test: passed. The push was not reviewed ({skipped}): the settle wait skipped it, by design.\n")
except Failed as failure:
    error(str(failure))
    sys.exit(1)
except Exception as failure:  # noqa: BLE001 Anything unexpected is reported by its kind only.
    error(f"The self-test's check broke ({type(failure).__name__})")
    sys.exit(1)
