# CipherStash shared workflows

Reusable GitHub Actions workflows shared by CipherStash repositories, starting with asking Claude to review a pull request.

## Language

**Review request**:
A GitHub event that asks for a Claude review of one pull request: the pull request becoming ready, a comment command, a requested reviewer, or a push.
_Avoid_: trigger, review trigger

**Ready**:
The review request made when a non-draft pull request is opened or reopened, or a draft is marked ready for review.
_Avoid_: auto review

**Comment command**:
The review request made by a member's comment whose first line starts, with no leading whitespace, with `@cipherstash-agent review`; the rest of the comment is the request's instructions.
_Avoid_: mention, slash command

**Requested reviewer**:
The review request made by requesting a review from the review agent in a pull request's Reviewers box.
_Avoid_: assigned reviewer

**Push**:
The review request made when commits are pushed to a pull request that is ready (not a draft). It asks for a review of the commits pushed, and of an earlier push's commits that got no review of their own, with the whole pull request as context. It is sent only after the settle wait. A caller turns it on by listing the pull request `synchronize` event.
_Avoid_: sync, update, review on push

**Settle wait**:
The minutes a Push request waits before it is sent, so a burst of pushes gets one review (5 by default, set by the `settle-minutes` input). After the wait, the request is sent only if the pull request is still open and ready and no newer commit was pushed; otherwise it is skipped as superseded, draft or closed. The one review covers the earlier pushes' commits too, because a Push request asks for every change not yet reviewed. A newer push supersedes even when its own request is skipped, such as a bot's push; then no review is sent, and the commits are reviewed with the next push that is.
_Avoid_: debounce, delay, cooldown

**Superseded push**:
A push whose Push request is not sent because a newer push came during the settle wait. Its commits are reviewed with the next Push request that is sent, which starts from the last commit the review agent's review covered.
_Avoid_: skipped push, look-back

**Push review limit**:
How many Push requests are sent for a pull request before Push reviews pause (3 by default, set by the `push-review-limit` input, 0 for no limit). Only Push requests the routine trigger accepted count. The count starts again at 0 whenever a person asks for a review, the **Reset point**. A push past the limit is skipped as `push-review-limit`, and the first such skip since the reset point posts one **Pause comment**. Ready, comment command and requested reviewer requests are never limited.
_Avoid_: quota, rate limit, cap

**Reset point**:
The last review request a person made for a pull request that was sent: a Ready request, a comment command or a requested reviewer. The **Push review limit** counts only the Push requests sent after it.
_Avoid_: reset, resume

**Pause comment**:
The one comment the workflow posts on a pull request when its Push reviews first pause at the **Push review limit** after a **Reset point**. It says Push reviews are paused, and that a comment command gets another review.
_Avoid_: limit notice, warning comment

**Team member**:
A member of the GitHub team allowed to make review requests (by default `@cipherstash/developers`); nobody else can cause a review.
_Avoid_: member, collaborator, maintainer

**Review agent**:
The `cipherstash-agent` GitHub account that people mention or request to ask for a review, and under which the review is posted.
_Avoid_: bot, Claude user

**Routine trigger**:
The Claude code-review routine's endpoint (`trig_…`) that a review request fires to start a review session.
_Avoid_: trigger, webhook
