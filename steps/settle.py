"""The settle job's check: after the settle wait, is a Push request still the last push to a ready pull request, and
does it change what the pull request adds and removes?

Waits SETTLE_MINUTES, then reads the pull request once. Writes the step output decision: the decide job's decision,
passed on as it was written, if the pull request is still open, still not a draft and its head is still the commit
after the push; otherwise a skip with the reason closed, draft or superseded (a newer push), in that order. Anything
but a clear answer is the settle-check-failed skip, with an error annotation saying why.

Then the unchanged-push check: a push that leaves the pull request adding and removing the same lines, at the same
places, as at the reviewed commit is the diff-unchanged skip, which names that commit as reviewed_sha. The reviewed
commit is the one the review agent's last review attestation on the pull request names, when it is the commit before
the push or an ancestor of it. With no such commit (no attestation, one by another account, or one whose commit is not
on that history), or if the pull request's base branch was changed after that review started, the request is passed
on. The review started no earlier than when its commit was made, so a change at or after that time counts. A change
to a file's mode alone does not show in GitHub's comparison, so it is not seen in a file the pull request already
changes.
Anything but a clear and complete answer from GitHub, such as a failed or truncated comparison, passes the request on
too, with a warning annotation saying why: an extra review costs less than a missed one.

Then, for a request still passed on, unless PUSH_REVIEW_LIMIT is 0, the Push review limit: the workflow keeps no state
between runs, so it counts the Push requests sent for the pull request since a person last asked for a review from the
calling workflow's own runs, newest first, leaving out this run. A run's record job, which runs only when the routine
trigger accepted the request, names the kind sent and the pull request. An accepted Push request counts one; an
accepted Ready, comment command or requested reviewer request is the reset point, where counting stops; a run that
sent nothing, such as one skipped as diff-unchanged, is passed over. At the limit, the request is skipped as
push-review-limit, and the step output pause-comment is "true" unless the workflow's pause comment is already on the
pull request since the oldest Push request counted. Anything but a clear count is the push-review-limit-check-failed
skip, with an error, so a broken count never sends.

Writes the run summary's lines for the final decision and, for the limit, the count. The step never fails: it writes the
settle-check-failed skip first, so that if anything below breaks, that skip is what the fire job sees.

Inputs, all environment variables: GITHUB_TOKEN (the job's token, which can only read pull requests, issues, actions and
the repository's contents), DECISION (the decide job's decision), SETTLE_MINUTES (the settle wait), REVIEW_AGENT (the
review agent's login), PUSH_REVIEW_LIMIT, WORKFLOW_REF (the calling workflow's github.workflow_ref), RUN_ID (this run)
and the runner's GITHUB_RUN_ATTEMPT, GITHUB_API_URL, GITHUB_REPOSITORY, GITHUB_OUTPUT and GITHUB_STEP_SUMMARY.
Python's standard library only (3.10 features); tests/test_settle.py and tests/test_push_review_limit.py run this
file.
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from typing import Any, NamedTuple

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
# Reviews, events, runs, jobs and comments are read this many to a page, GitHub's most. For reviews and events, this
# many pages of each is the most read; a pull request with more is not checked.
PAGE_SIZE = 100
MAX_REVIEW_PAGES = 5
MAX_EVENT_PAGES = 5
# GitHub lists at most this many files in a comparison, so a list this long may have been cut off.
MAX_FILES = 300

# The largest Push review limit.
MAX_LIMIT = 100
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
TIME_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# A whole number, of minutes or of Push requests, in ASCII digits.
WHOLE_NUMBER = re.compile(r"[0-9]+")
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
# A hunk header of a unified diff: the hunk's first line and number of lines before the change, then after it, then
# the section heading (the function or block the hunk is in, as git finds it).
HUNK = re.compile(r"@@ -([0-9]+)(?:,([0-9]+))? \+[0-9]+(?:,[0-9]+)? @@(.*)")
# A time as GitHub's REST API gives one, in UTC.
TIME = "%Y-%m-%dT%H:%M:%SZ"


class CheckFailed(Exception):
    """Whether the push was superseded could not be checked; the message says why."""


class Unclear(Exception):
    """Whether the push changed the pull request's changes could not be told; the message says why."""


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


def repository_request(token: str, path: str) -> urllib.request.Request:
    """A GET request for path under the runner's repository in GitHub's REST API."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPOSITORY.fullmatch(repository):
        raise CheckFailed("The runner's repository is not a valid owner/repository name")
    # The URL starts with the runner's GITHUB_API_URL, which no input can change.
    return urllib.request.Request(  # noqa: S310
        f"{os.environ['GITHUB_API_URL']}/repos/{repository}/{path}", headers=github_headers(token)
    )


def read_json(token: str, path: str, what: str, limit: int) -> Any:
    """The JSON answer to a GET of path, read once, with no retry and no redirect followed, or Unclear. what names the
    answer in messages, and limit is the most of it that is read."""
    try:
        # Read with the time limit running: a 200's body is the answer, so one cut off is not a clear answer.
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


def read_pull_request(token: str, number: int) -> dict[str, Any]:
    """The pull request as GitHub's REST API gives it, read once, with no retry and no redirect followed, or
    CheckFailed."""
    what = f"pull request #{number}"
    try:
        pull = read_json(token, f"pulls/{number}", what, MAX_BODY_BYTES)
    except Unclear as why:
        message = str(why)
        raise CheckFailed(message[:1].upper() + message[1:]) from None
    head = pull.get("head") if isinstance(pull, dict) else None
    if not (
        isinstance(pull, dict)
        and isinstance(pull.get("state"), str)
        and isinstance(pull.get("draft"), bool)
        and isinstance(head, dict)
        and isinstance(head.get("sha"), str)
    ):
        raise CheckFailed(f"GitHub's answer for {what} was not a pull request")
    return pull


class Attested(NamedTuple):
    """The commit the review agent's last review attestation names, and when the review agent posted it."""

    commit: str
    posted: datetime


def time_of(value: Any) -> datetime | None:
    """A time as GitHub's REST API gives one, or None if value is not one."""
    try:
        return datetime.strptime(value, TIME) if isinstance(value, str) else None
    except ValueError:
        return None


def listed_items(token: str, path: str, items_of: str, max_pages: int) -> list[dict[str, Any]]:
    """Every one of the pull request's items_of (such as "reviews") at path, read PAGE_SIZE to a page, or Unclear if
    there are more than max_pages pages or a page is not a list of objects."""
    what = f"the pull request's {items_of}"
    found: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        items = read_json(token, f"{path}?per_page={PAGE_SIZE}&page={page}", what, MAX_BODY_BYTES)
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise Unclear(f"GitHub's answer was not a page of {what}")
        found.extend(items)
        if len(items) < PAGE_SIZE:
            return found
    raise Unclear(f"the pull request has more {items_of} than the {max_pages * PAGE_SIZE} this check reads")


def attested_commit(token: str, number: int, agent: str) -> Attested | None:
    """The commit the review agent's last review attestation on the pull request names, and when it was posted, or None
    if it posted none, or its last one does not name the commit its review was posted on, so which commit it covered is
    not clear."""
    last = None
    for item in listed_items(token, f"pulls/{number}/reviews", "reviews", MAX_REVIEW_PAGES):
        user = item.get("user")
        login = user.get("login") if isinstance(user, dict) else None
        body = item.get("body")
        # GitHub logins are not case-sensitive. Only the review agent's attestations count, so another account cannot
        # move the reviewed commit.
        by_agent = isinstance(login, str) and login.lower() == agent.lower()
        if by_agent and isinstance(body, str) and ATTESTATION.match(body):
            last = item
    if last is None:
        return None
    named = REVIEWED.search(last["body"])
    commit = last.get("commit_id")
    if named is None or not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        return None
    if not commit.startswith(named.group(1)):
        return None
    posted = time_of(last.get("submitted_at"))
    if posted is None:
        raise Unclear("GitHub's answer does not say when the review agent posted its last review attestation")
    return Attested(commit, posted)


def committed(token: str, commit: str) -> datetime:
    """When commit was made, as its committer's time, from GitHub's answer for it, or Unclear."""
    what = f"commit {commit}"
    answer = read_json(token, f"commits/{commit}", what, MAX_BODY_BYTES)
    details = answer.get("commit") if isinstance(answer, dict) else None
    committer = details.get("committer") if isinstance(details, dict) else None
    made = time_of(committer.get("date")) if isinstance(committer, dict) else None
    if made is None:
        raise Unclear(f"GitHub's answer for {what} does not say when it was made")
    return made


def base_changed_since(token: str, number: int, since: datetime) -> bool:
    """Whether the pull request's base branch was changed (it was retargeted) at or after since, from its events, or
    Unclear. Retargeting requests no review, so the pull request's changes against its new base branch were not
    reviewed."""
    for item in listed_items(token, f"issues/{number}/events", "events", MAX_EVENT_PAGES):
        if item.get("event") != "base_ref_changed":
            continue
        retargeted = time_of(item.get("created_at"))
        if retargeted is None:
            raise Unclear("GitHub's answer for the pull request's events does not say when the base branch was changed")
        # GitHub's times are to the second, so a change in the same second as since may have come after it.
        if retargeted >= since:
            return True
    return False


def review_started_by(token: str, attested: Attested) -> datetime:
    """A time no later than the start of the review that posted the attestation: when its commit was made, or when the
    attestation was posted, whichever is earlier. The review read the pull request's changes when it started, after its
    commit was made, and posted the attestation at the end, so a change of base branch while it ran counts too. A
    commit's time is set by whoever made it, so the attestation's own time is the latest this can be."""
    return min(committed(token, attested.commit), attested.posted)


def is_ancestor(token: str, commit: str, descendant: str) -> bool:
    """Whether commit is descendant or one of its ancestors, from GitHub's comparison of the two, or Unclear."""
    if commit == descendant:
        return True
    # Asked this way round, an ancestor gives "behind" and a comparison that lists no files, so the answer stays small
    # however far apart the two commits are.
    what = f"the comparison of commit {descendant} with commit {commit}"
    comparison = read_json(token, f"compare/{descendant}...{commit}", what, MAX_COMPARISON_BYTES)
    status = comparison.get("status") if isinstance(comparison, dict) else None
    if status not in ("ahead", "behind", "diverged", "identical"):
        raise Unclear(f"GitHub's answer for {what} was not a comparison")
    # "behind": descendant has commits that commit has not, and none the other way.
    return status in ("behind", "identical")


class Hunk(NamedTuple):
    """One hunk of a file's patch: where it starts in the file before the change (its first line, counting from 1),
    how many lines of that file it spans, and its text with the line numbers taken out of its header. The section
    heading and the context lines stay in the text: they place the edit."""

    start: int
    length: int
    text: tuple[str, ...]


class Edit(NamedTuple):
    """One run of removed and added lines in a patch: the first line it removes, or for lines only added the line they
    go before, in the file before the change; how many lines it removes; and how many lines it adds."""

    start: int
    removed: int
    added: int


def hunks(patch: str, what: str) -> tuple[Hunk, ...]:
    """A file's patch, hunk by hunk, or Unclear if it cannot be read."""
    if not patch:
        return ()
    found: list[Hunk] = []
    start = length = 0
    text: list[str] = []
    for line in patch.split("\n"):
        # A line of a hunk starts with " ", "+", "-" or "\", so a line starting "@@" is a hunk header.
        if not line.startswith("@@"):
            if not found and not text:
                raise Unclear(f"{what} has a patch that does not start with a hunk header")
            text.append(line)
            continue
        header = HUNK.fullmatch(line)
        if header is None:
            raise Unclear(f"{what} has a patch whose hunk header cannot be read")
        if text:
            found.append(Hunk(start, length, tuple(text)))
        start = int(header.group(1))
        length = 1 if header.group(2) is None else int(header.group(2))
        text = ["@@" + header.group(3)]
    if text:
        found.append(Hunk(start, length, tuple(text)))
    return tuple(found)


def edits(found: tuple[Hunk, ...]) -> list[Edit]:
    """The runs of removed and added lines in a file's hunks, with where each is in the file before the change."""
    runs: list[Edit] = []
    for hunk in found:
        line, _ = lines_of(hunk)
        run: Edit | None = None
        for text in hunk.text[1:]:
            kind = text[:1]
            if kind in ("-", "+"):
                run = run or Edit(line, 0, 0)
                if kind == "-":
                    run = run._replace(removed=run.removed + 1)
                    line += 1
                else:
                    run = run._replace(added=run.added + 1)
                continue
            if kind == "\\":
                # "\ No newline at end of file" is about the line before it, not a line of its own.
                continue
            if run is not None:
                runs.append(run)
                run = None
            line += 1
        if run is not None:
            runs.append(run)
    return runs


def lines_of(hunk: Hunk) -> tuple[int, int]:
    """The lines of the file before the change that a hunk spans, as the first and the one after the last. A hunk that
    spans none sits just after its start line."""
    first = hunk.start if hunk.length else hunk.start + 1
    return first, first + hunk.length


def moved_by(base_edits: list[Edit], hunk: Hunk) -> int:
    """How many lines the base branch's edits moved a pull request's hunk down the file (up, if negative), or Unclear
    if one of them is in the lines the hunk spans, so where the hunk went cannot be told."""
    first, end = lines_of(hunk)
    shift = 0
    for edit in base_edits:
        # Two runs of lines only added, at the same place, are in each other's way: which comes first is not clear.
        same_gap = edit.removed == 0 and hunk.length == 0 and edit.start == first
        if edit.start + edit.removed <= first and not same_gap:
            shift += edit.added - edit.removed
        elif not (edit.start >= end and not same_gap):
            raise Unclear("the base branch changed lines that an edit of the pull request spans")
    return shift


class FileChange(NamedTuple):
    """One file of the pull request's changes: its status, the name it had before a rename (None if it was not
    renamed), and either its patch's hunks or, when GitHub gives no patch, its contents' id. Exactly one of patch and
    contents is set."""

    status: str
    previous: str | None
    patch: tuple[Hunk, ...] | None
    contents: str | None


class Changes(NamedTuple):
    """What the pull request adds and removes at a commit, from GitHub's comparison of the base branch with it: the
    base branch commit the comparison starts from (the merge base), and each changed file by name."""

    merge_base: str
    files: dict[str, FileChange]


def comparison_files(token: str, path: str, what: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """GitHub's comparison at path, and the files it lists, or Unclear if it is not a clear and complete list."""
    comparison = read_json(token, path, what, MAX_COMPARISON_BYTES)
    files = comparison.get("files") if isinstance(comparison, dict) else None
    if not isinstance(comparison, dict) or not isinstance(files, list):
        raise Unclear(f"GitHub's answer for {what} lists no files")
    if len(files) >= MAX_FILES:
        raise Unclear(f"{what} lists {len(files)} files, and GitHub lists at most {MAX_FILES}, so it may be cut off")
    names = set()
    for file in files:
        name = file.get("filename") if isinstance(file, dict) else None
        status = file.get("status") if isinstance(file, dict) else None
        if not isinstance(name, str) or not isinstance(status, str) or name in names:
            raise Unclear(f"GitHub's answer for {what} was not a list of changed files")
        names.add(name)
    return comparison, files


def changes_at(token: str, base: str, commit: str) -> Changes:
    """What the pull request adds and removes at commit, file by file, from GitHub's comparison of the base branch with
    it, or Unclear if that comparison is not clear and complete."""
    what = f"the comparison of the base branch with commit {commit}"
    path = f"compare/{urllib.parse.quote(base, safe='/')}...{commit}"
    comparison, files = comparison_files(token, path, what)
    merge_base = comparison.get("merge_base_commit")
    merge_base_sha = merge_base.get("sha") if isinstance(merge_base, dict) else None
    if not isinstance(merge_base_sha, str) or not COMMIT.fullmatch(merge_base_sha):
        raise Unclear(f"GitHub's answer for {what} names no merge base")
    changes: dict[str, FileChange] = {}
    for file in files:
        patch = file.get("patch")
        contents = file.get("sha")
        # A rename counts as a change, so the name it had goes in too.
        previous = file.get("previous_filename")
        change = FileChange(file["status"], previous if isinstance(previous, str) else None, None, None)
        if isinstance(patch, str):
            change = change._replace(patch=hunks(patch, what))
        elif isinstance(contents, str) and COMMIT.fullmatch(contents):
            # GitHub gives no patch for a binary file or a very large one: its contents' id stands for it, so any
            # change to it, even one a rebase made, counts, and so does any change the base branch made to it.
            change = change._replace(contents=contents)
        else:
            raise Unclear(f"{what} gives neither a patch nor the contents of a changed file")
        changes[file["filename"]] = change
    return Changes(merge_base_sha, changes)


def without_lines(changes: Changes) -> dict[str, FileChange]:
    """The changes with every hunk's line numbers left out, so an edit that only moved up or down the file reads the
    same."""
    return {
        name: file if file.patch is None else file._replace(patch=tuple(Hunk(0, 0, hunk.text) for hunk in file.patch))
        for name, file in changes.files.items()
    }


def base_edits(token: str, start: str, end: str) -> dict[str, list[Edit] | None]:
    """What the base branch changed from its commit start to its commit end, file by file: the runs of lines it
    changed, or None for a file it added, removed or renamed, or one GitHub gives no patch for, whose lines' moves
    cannot be told. Unclear if the comparison is not clear and complete, or end is not ahead of start on the base
    branch's history, so the comparison is not what the base branch changed."""
    what = f"the comparison of base branch commit {start} with {end}"
    comparison, files = comparison_files(token, f"compare/{start}...{end}", what)
    if comparison.get("status") != "ahead":
        raise Unclear(f"the base branch at {end} is not ahead of the base branch at {start}, so {what} is not clear")
    by_file: dict[str, list[Edit] | None] = {}
    for file in files:
        patch = file.get("patch")
        if file["status"] == "modified" and isinstance(patch, str):
            by_file[file["filename"]] = edits(hunks(patch, what))
            continue
        by_file[file["filename"]] = None
        previous = file.get("previous_filename")
        if isinstance(previous, str):
            by_file[previous] = None
    return by_file


def same_places(token: str, reviewed: Changes, pushed: Changes) -> bool:
    """Whether each hunk of the pull request is at the same place in the file before the change at the reviewed commit
    and at the commit after the push, given what the base branch changed between their merge bases, or Unclear."""
    if reviewed.merge_base == pushed.merge_base:
        base_edits_by_file: dict[str, list[Edit] | None] = {}
    else:
        base_edits_by_file = base_edits(token, reviewed.merge_base, pushed.merge_base)
    for name, file in reviewed.files.items():
        if file.patch is None:
            # Only the contents' id stands for this file, and it does not say whether the pull request still makes the
            # base branch's change to it or now undoes it. So any change the base branch made to it cannot be told.
            if name in base_edits_by_file or (file.previous is not None and file.previous in base_edits_by_file):
                raise Unclear(f"the base branch changed {name}, which GitHub gives no patch for")
            continue
        after = pushed.files[name].patch
        if after is None:
            return False
        # The hunks' start lines are in the file before the pull request's change: the one it renamed, if it did.
        file_base_edits = base_edits_by_file.get(file.previous or name, [])
        if file_base_edits is None:
            raise Unclear(f"the base branch added, removed or renamed {name}, or GitHub gives no patch for it")
        for old, new in zip(file.patch, after, strict=True):
            if new.start != old.start + moved_by(file_base_edits, old):
                return False
    return True


def unchanged(token: str, decision: dict[str, Any], number: int, head_sha: str, pull: dict[str, Any]) -> str | None:
    """The reviewed commit, if the push leaves the pull request adding and removing what it did there, or None, or
    Unclear."""
    before = decision.get("before_sha")
    if not isinstance(before, str) or not COMMIT.fullmatch(before):
        print("The Push request names no commit before the push, so there is no reviewed commit to compare with")
        return None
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
        return None
    if base_changed_since(token, number, review_started_by(token, attested)):
        print("The pull request's base branch was changed after the last review started, so its changes are new")
        return None
    if not is_ancestor(token, attested.commit, before):
        print(f"The last reviewed commit, {attested.commit}, is not the commit before the push or an ancestor of it")
        return None
    reviewed = changes_at(token, base_ref, attested.commit)
    pushed = changes_at(token, base_ref, head_sha)
    if without_lines(reviewed) != without_lines(pushed):
        return None
    # The same edits, but each must also be where it was: the same lines around it can appear more than once in a
    # function, so the lines a base branch update added or removed above it are the only move allowed.
    return attested.commit if same_places(token, reviewed, pushed) else None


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
    return isinstance(value, str) and TIME_TEXT.fullmatch(value) is not None


def listed_runs(token: str, repository: str, workflow: str, deadline: float) -> Iterator[dict[str, Any]]:
    """The calling workflow's runs, newest first, each once, page by page until GitHub has no more. Stops with
    LimitCheckFailed after MAX_RUN_PAGES pages, or at an answer that is not a list of runs."""
    seen: set[int] = set()
    for page in range(1, MAX_RUN_PAGES + 1):
        path = f"/repos/{repository}/actions/workflows/{workflow}/runs?per_page={PAGE_SIZE}&page={page}"
        answer = get_json(token, path, "the calling workflow's runs", deadline)
        runs = answer.get("workflow_runs") if isinstance(answer, dict) else None
        if not isinstance(runs, list) or not all(valid_run(run) for run in runs):
            raise LimitCheckFailed("Cannot read the calling workflow's runs: GitHub's answer was not a list of runs")
        for run in runs:
            if run["id"] not in seen:
                seen.add(run["id"])
                yield run
        if len(runs) < PAGE_SIZE:
            return
    raise LimitCheckFailed(f"The calling workflow has more than {MAX_RUN_PAGES * PAGE_SIZE} runs to count through")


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


def sent_request(
    token: str, repository: str, run: dict[str, Any], number: int, deadline: float, before_attempt: int | None = None
) -> list[str]:
    """What each attempt of the run sent for the pull request, newest attempt first, from its jobs in every attempt:
    "push" for a Push request the routine trigger accepted, and "person" for an accepted Ready, comment command or
    requested reviewer request. An attempt that sent nothing for the pull request is left out. Given before_attempt,
    only the attempts before it are read. Raises LimitCheckFailed when the jobs cannot say."""
    what = f"the jobs of run {run['id']}"
    path = f"/repos/{repository}/actions/runs/{run['id']}/jobs?filter=all&per_page={PAGE_SIZE}"
    answer = get_json(token, path, what, deadline)
    jobs = answer.get("jobs") if isinstance(answer, dict) else None
    total = answer.get("total_count") if isinstance(answer, dict) else None
    if not (
        isinstance(jobs, list)
        and isinstance(total, int)
        and total <= len(jobs)
        and all(
            isinstance(job, dict)
            and isinstance(job.get("name"), str)
            and isinstance(job.get("status"), str)
            and isinstance(job.get("run_attempt", 1), int)
            and not isinstance(job.get("run_attempt", 1), bool)
            for job in jobs
        )
    ):
        raise LimitCheckFailed(f"Cannot read {what}: GitHub's answer was not a whole list of jobs")
    fired: set[int] = set()
    recorded: set[int] = set()
    found: dict[int, str] = {}
    for job in jobs:
        attempt = job.get("run_attempt", 1)
        if before_attempt is not None and attempt >= before_attempt:
            continue
        # Inside a reusable workflow, GitHub names a job "<calling job's name> / <job's name>".
        name = job["name"].rsplit(" / ", 1)[-1]
        finished = job["status"] == "completed"
        if name == "fire" and finished and job.get("conclusion") == "success":
            fired.add(attempt)
        if not (name.startswith(SENT_PREFIX) or name == "record"):
            continue
        if finished:
            recorded.add(attempt)
        if finished and job.get("conclusion") == "skipped":
            continue
        sent = SENT_JOB.fullmatch(name)
        # A record job named for another pull request says nothing about this one, finished or not.
        if sent is not None and int(sent.group(2)) != number:
            recorded.add(attempt)
            continue
        if not finished or job.get("conclusion") != "success" or sent is None:
            raise LimitCheckFailed(f"Cannot tell from {what} whether its review request was sent")
        found[attempt] = "push" if sent.group(1) == "push" else "person"
    if run.get("status") != "completed" and fired - recorded:
        # A fire job finished, but no record job has yet said whether the request was sent, or that it was for another
        # pull request.
        raise LimitCheckFailed(f"Cannot tell from {what} whether its review request was sent")
    return [found[attempt] for attempt in sorted(found, reverse=True)]


def current_attempt() -> int:
    """This run's attempt, from the runner's GITHUB_RUN_ATTEMPT. Raises LimitCheckFailed when it is not a whole
    number from 1."""
    text = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not WHOLE_NUMBER.fullmatch(text) or int(text) < 1:
        raise LimitCheckFailed("Cannot tell this run's attempt: GITHUB_RUN_ATTEMPT is not a whole number from 1")
    return int(text)


def count_push_requests(
    token: str, number: int, opened: str, limit: int, workflow_ref: str, run_id: str
) -> tuple[int, str | None]:
    """How many Push requests the calling workflow's runs sent for the pull request since a person last asked for a
    review, counting no further than limit, and when the oldest run counted was created. Each attempt of a run counts
    on its own. This run counts only its earlier attempts, so a re-run counts what the attempts before it sent."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    workflow = calling_workflow(workflow_ref, repository)
    attempt = current_attempt()
    deadline = time.monotonic() + COUNT_SECONDS
    count, oldest = 0, None
    for run in listed_runs(token, repository, workflow, deadline):
        # Runs come newest first, and none from before the pull request was opened can be for it.
        if run["created_at"] < opened:
            break
        this_run = str(run["id"]) == run_id
        if (this_run and attempt == 1) or not needs_jobs(run, number):
            continue
        before = attempt if this_run else None
        for sent in sent_request(token, repository, run, number, deadline, before):
            if sent == "person":
                return count, oldest
            count, oldest = count + 1, run["created_at"]
            if count >= limit:
                return count, oldest
    return count, oldest


def pause_comment_posted(token: str, number: int, since: str) -> bool | None:
    """Whether this workflow has posted the pause comment on the pull request since the given time, or None if the
    comments could not be read. Only a comment by the workflow's own account that carries PAUSE_MARK counts."""
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    deadline = time.monotonic() + COUNT_SECONDS
    try:
        for page in range(1, MAX_COMMENT_PAGES + 1):
            path = f"/repos/{repository}/issues/{number}/comments?since={since}&per_page={PAGE_SIZE}&page={page}"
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
            if len(comments) < PAGE_SIZE:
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
    try:
        reviewed = unchanged(token, decision, number, head_sha, pull)
        if reviewed is not None:
            # The commit compared with, so the self-test checks the skip against it, not a later attestation's commit.
            # A push that changes nothing sends nothing, so it neither counts toward the Push review limit nor pauses.
            return Settled({**skip("diff-unchanged"), "reviewed_sha": reviewed})
    except Unclear as why:
        warning(f"Could not tell whether the push changed the pull request: {why}; the review is requested")
    except Exception as failure:  # noqa: BLE001 Anything unexpected sends the request: a missed review costs more.
        warning(
            f"Could not tell whether the push changed the pull request ({type(failure).__name__}); "
            "the review is requested"
        )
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
