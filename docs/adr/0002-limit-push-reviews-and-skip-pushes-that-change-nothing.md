# Limit Push reviews per pull request, and skip pushes that change nothing

Decision record 0001 says one review cannot start another, because the review routine never pushes. That stops being true once an agent fixes review findings and pushes the fixes: each push gets a Push review, which can find more for the agent to fix. Some pushes also change nothing a reviewer needs, such as a clean rebase, GitHub's "Update branch" button or an empty commit, yet each one starts a review, and after a rebase the review covers the whole pull request. So we added two rules to the settle wait, decided in [#64](https://github.com/cipherstash/workflows/issues/64):

- **A limit on Push reviews per pull request**, 3 by default and set by each caller, with 0 for no limit. Only Push requests that were sent count. The count starts again when a Ready request, a comment command or a requested reviewer request is sent, because that means a person is paying attention again. Past the limit, a push ends green as `push-review-limit`, and the pull request gets one comment saying how to get another review. Comment commands and requested reviewers are never limited.
- **No review for an unchanged push.** When the pull request adds and removes the same lines as at the commit the review agent's last review covered (or, with no earlier review, the commit before the push), the push ends green as `diff-unchanged` and does not count toward the limit. Comparing with the last reviewed commit, not only the commit before the push, stops a code push that a quick rebase superseded from going unreviewed.

The workflow keeps no state between runs, so the count is rebuilt each time from the calling workflow's own runs, which needs `actions: read`. We chose that over counting the review agent's posted reviews, which needs no new permission but cannot tell a Push review from other kinds and misses a review whose session failed to post.

The two rules fail in opposite directions on purpose. A count that cannot be made skips, because sending is what the limit exists to stop. A comparison that cannot be made sends, because skipping could leave a change unreviewed.

## Considered options

- **No limit, leave stopping to the agent.** Rejected: the workflow is the one place every caller shares, and other review tools limit automatic reviews in the same way (CodeRabbit pauses after 5 reviewed pushes; Bugbot's fixing agent stops after 3). [Prior-art report](https://claude.ai/artifact/1fppCBup8hWttzRPfBrzJh).
- **Reset only by a dedicated resume command.** Rejected: the comment command already means "review this now", and a new command is one more thing to learn.

## Consequences

- Callers that turn on Push reviews must grant `actions: read` as well as adding the `synchronize` event.
- A busy pull request that reaches the limit gets no more automatic reviews until someone asks for one. The pause comment makes that visible.
