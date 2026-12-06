# Limit Push reviews per pull request

Decision record 0001 added Push reviews: each push to a ready pull request requests a review once pushes settle. It said that one review cannot start another, because the review routine never pushes. That no longer holds once an agent fixes review findings and pushes the fixes: each push gets a review, which can find more, which the agent fixes and pushes again. Each round starts a Claude session and posts an attestation, and nothing in the workflow ended the cycle. So we added a limit, decided in spec [#64](https://github.com/cipherstash/workflows/issues/64) and ticket [#62](https://github.com/cipherstash/workflows/issues/62):

- **The limit.** After 3 Push requests have been sent for a pull request, later pushes are not reviewed. A caller sets the limit with the `push-review-limit` input, a whole number from 0 to 100, and 0 turns it off.
- **What counts.** Only Push requests the routine trigger accepted. Superseded and skipped pushes, and Push requests the routine trigger refused, do not count, so they cannot use up the limit. Ready, comment command and requested reviewer requests are never limited and never count.
- **The reset.** The count starts again at 0 whenever a person asks for a review and the request is sent: a comment command, a requested reviewer, or the pull request being marked ready (or opened or reopened). A pull request someone is actively working on gets Push reviews again, and a comment command or a requested reviewer always works past the limit.
- **Where it runs.** In the settle job, after the settle wait and after its superseded, draft and closed checks, just before a Push request would be sent. A push past the limit ends green with the skip `push-review-limit`.
- **The pause comment.** The first time a push is skipped for the limit after the reset point, the pull request gets one comment saying Push reviews are paused and that a comment command gets another review. Later skips post nothing more, so a busy pull request is not filled with the same notice. A separate small job posts it, holding only `pull-requests: write`, so the settle job stays read-only.
- **Counting from runs.** The workflow keeps no state between runs, so the settle job counts each time from the calling workflow's own runs for the pull request, newest first, leaving out the current run, and stops at the reset point. A green fire job cannot say the request was accepted, because its send step has `continue-on-error`. So each run that sent a request records it in a `record` job, which runs only when the fire job reports `sent`, and whose name says the kind of request and the pull request. This needs `actions: read` on the settle job.
- **Failing safe.** Anything but a clear count skips with `push-review-limit-check-failed` and an error. A broken count never sends, because sending is what the limit exists to stop, and never turns the check red.

Other review tools stop in the same way. CodeRabbit pauses automatic reviews after 5 and Bugbot's autofix stops after 3 pushes, and in both an explicit request still works past the limit ([prior-art report](https://claude.ai/artifact/1fppCBup8hWttzRPfBrzJh)).

## Corrects

Decision record 0001's statement that "one review still cannot start another, because the review routine never pushes". An agent that pushes in response to reviews makes a loop; the limit bounds it.

## Consequences

We accept these trade-offs:

- **Every caller grants `actions: read`.** GitHub refuses to start a reusable workflow whose job asks for a permission the calling job does not grant, even a job that will not run. So a caller must add `actions: read` before it pins a release with this limit, whether or not it turns Push reviews on. The example caller grants it.
- **The count costs API calls and time.** Each Push request that passes the settle wait lists the calling workflow's runs and reads the jobs of each run that could be for the pull request: its own pull request runs, and comment runs that started the review workflow. It reads at most 2,000 runs, and stops after 5 minutes. A long-lived pull request in a busy repository can hit those bounds before it finds the reset point; it then skips with `push-review-limit-check-failed` until a person asks for a review.
- **A count in a race can be one short.** A run whose fire job is still sending is counted as having sent nothing, so two runs close together can let one push past the limit. A run whose fire job finished but whose record job has not yet is not guessed at: it fails the count.
- **A Push request the routine trigger refused does not count.** That run's fire job is green but sent nothing, and its record job is skipped.
- **The pause comment is found by its author and a hidden mark.** Only a comment by `github-actions[bot]` with the mark, written after the oldest Push request counted, counts. If the comments cannot be read, no comment is posted and the run shows a warning; the skip still stands.
- **The limit does not stop a review session already running.** It stops new Push requests only.
