# Review the commits pushed to a ready pull request

After the first review of a pull request, a new review starts only when someone posts a comment command, requests the review agent, or reopens the pull request or toggles it to draft and back. Pushing new commits starts nothing. Asking for a review is easy to forget after each round of changes. An agent that pushes fixes under the review agent's account cannot ask at all. The workflow ignores the review agent's own comment commands and reviewer requests, so that one review cannot start another. So we added a fourth kind of review request, **Push**, decided in [#50](https://github.com/cipherstash/workflows/issues/50):

- Push reviews only commits pushed to a ready pull request, never to a draft. Drafts stay free for work in progress, and marking a draft ready still makes one Ready review of the whole pull request.
- Push is opt-in per caller. A repository turns it on by adding the `synchronize` event to its caller. A caller that is not changed keeps today's behaviour.
- A Push request waits for pushes to settle (5 minutes by default, set by the caller, 0 to fire at once). If the pull request was pushed again, closed or made a draft in that time, the request is skipped. So a burst of pushes gets one review, of the last push.
- The review covers only the pushed commits, with the whole pull request as context. After a force push or a rebase, it covers the whole pull request.
- Pushes made under the review agent's account are reviewed like anyone else's. One review still cannot start another, because the review routine never pushes.

The settle wait and the opt-in answer the worry behind spec [#1](https://github.com/cipherstash/workflows/issues/1)'s choice: that a busy branch would start a review per commit. That worry still stands. It is now handled by the wait and by each repository's choice, not by never reviewing pushes.

## Replaces

This decision replaces two parts of spec #1:

- Story 5: "As an engineer, I want no automatic review on every push, so that a busy branch does not start a review per commit."
- The out-of-scope line "Reviewing on every push (`synchronize`)."

## Consequences

We accept these trade-offs:

- **Runner minutes for the wait.** Only a push that makes a Push request takes a runner for the settle wait. A push to a draft takes none. On private repositories, each such push costs about 5 billed minutes at the default. Runner minutes are free on public repositories.
- **Two attestations when a push lands during a review.** A review session that is already running is not stopped when a new push arrives. Both reviews post an attestation, and each names the commit it reviewed.
- **A duplicate when a push and a comment command arrive within the wait.** A Push request never cancels or delays a comment command, so both can start a review of the same commits.
