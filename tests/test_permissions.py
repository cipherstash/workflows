"""Which permissions the review workflow's jobs hold, and what its callers grant them.

A reusable workflow's jobs can hold no more than the job that calls them, and GitHub refuses to start the workflow if
any of its jobs asks for more, even one that will not run, so the example caller, this repository's own caller and the
self-test must grant every permission any job holds.
"""

import pathlib
import unittest

from harness import EXAMPLE, OWN_CALLER, SELF_TEST, WORKFLOW, _yq

# Adding a reaction to a pull request's conversation comment needs pull-requests: write. With issues: write alone,
# GitHub answered HTTP 403 on the first live comment command (run 44665882864).
REACT_PERMISSIONS = ["issues=write", "pull-requests=write"]
# The settle job reads the pull request, its reviews and its events after the settle wait, and compares commits, for the
# unchanged-push check: GitHub's compare endpoint needs contents: read. For the Push review limit, it reads the calling
# workflow's runs and their jobs, which needs actions: read, and the pull request's comments.
SETTLE_PERMISSIONS = ["actions=read", "contents=read", "issues=read", "pull-requests=read"]
# The pause job posts the one comment saying Push reviews are paused.
PAUSE_PERMISSIONS = ["pull-requests=write"]
# What the calling job must grant: every permission any job above holds (the settle job's issues: read and
# pull-requests: read are covered by the react job's issues: write and pull-requests: write).
CALLER_PERMISSIONS = ["actions=read", "contents=read", "issues=write", "pull-requests=write"]


def permissions(path: str, workflow: pathlib.Path) -> list[str]:
    entries = _yq(f'{path}.permissions | to_entries | map(.key + "=" + .value) | .[]', workflow).split()
    return sorted(entries)


class PermissionsTest(unittest.TestCase):
    def test_the_react_job_can_react_to_a_pull_request_comment(self) -> None:
        self.assertEqual(permissions(".jobs.react", WORKFLOW), REACT_PERMISSIONS)

    def test_the_settle_job_can_only_read(self) -> None:
        self.assertEqual(permissions(".jobs.settle", WORKFLOW), SETTLE_PERMISSIONS)

    def test_only_the_settle_job_can_read_actions(self) -> None:
        for job in _yq(".jobs | keys | .[]").split():
            with self.subTest(job=job):
                holds = "actions=read" in permissions(f".jobs.{job}", WORKFLOW)
                self.assertEqual(holds, job == "settle")

    def test_the_pause_job_can_only_write_pull_requests(self) -> None:
        self.assertEqual(permissions(".jobs.pause", WORKFLOW), PAUSE_PERMISSIONS)

    def test_only_the_react_and_pause_jobs_can_write(self) -> None:
        for job in _yq(".jobs | keys | .[]").split():
            with self.subTest(job=job):
                writes = [entry for entry in permissions(f".jobs.{job}", WORKFLOW) if entry.endswith("=write")]
                if job not in ("react", "pause"):
                    self.assertEqual(writes, [])

    def test_the_other_jobs_hold_no_permissions(self) -> None:
        jobs = _yq(".jobs | keys | .[]").split()
        self.assertIn("record", jobs)
        for job in jobs:
            if job in ("react", "settle", "pause"):
                continue
            with self.subTest(job=job):
                self.assertEqual(_yq(f".jobs.{job}.permissions | length").strip(), "0")

    def test_the_callers_grant_every_permission_a_job_holds(self) -> None:
        # The strongest level of each permission any job holds: write includes read.
        held: dict[str, str] = {}
        for job in _yq(".jobs | keys | .[]").split():
            for entry in permissions(f".jobs.{job}", WORKFLOW):
                scope, level = entry.split("=")
                if held.get(scope) != "write":
                    held[scope] = level
        self.assertEqual(sorted(f"{scope}={level}" for scope, level in held.items()), CALLER_PERMISSIONS)

    def test_the_example_caller_grants_what_the_jobs_hold(self) -> None:
        self.assertEqual(permissions(".jobs.review", EXAMPLE), CALLER_PERMISSIONS)
        self.assertEqual(_yq(".permissions | length", EXAMPLE).strip(), "0")

    def test_this_repositorys_own_caller_grants_what_the_jobs_hold(self) -> None:
        self.assertEqual(permissions(".jobs.review", OWN_CALLER), CALLER_PERMISSIONS)

    def test_the_self_test_grants_what_the_jobs_hold(self) -> None:
        self.assertEqual(permissions(".jobs.review", SELF_TEST), CALLER_PERMISSIONS)


if __name__ == "__main__":
    unittest.main()
