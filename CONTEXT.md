# CipherStash shared workflows

Reusable GitHub Actions workflows shared by CipherStash repositories, starting with asking Claude to review a pull request.

## Language

**Review request**:
A GitHub event that asks for a Claude review of one pull request: the pull request becoming ready, a comment command, or a requested reviewer.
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

**Team member**:
A member of the GitHub team allowed to make review requests (by default `@cipherstash/developers`); with team authorization, the default, nobody else can cause a review.
_Avoid_: member, collaborator, maintainer

**Repository owner**:
The user account that owns a personal repository, as the event's `repository.owner.login` names it; with owner authorization, the only person who can cause a review there, and no team is checked.
_Avoid_: admin, maintainer

**Authorization**:
Who may make review requests for a repository: team authorization (team members, checked with the membership GitHub App) or owner authorization (the repository owner, with no App and no lookup).
_Avoid_: permission, access mode

**Review agent**:
The `cipherstash-agent` GitHub account that people mention or request to ask for a review, and under which the review is posted.
_Avoid_: bot, Claude user

**Routine trigger**:
The Claude code-review routine's endpoint (`trig_…`) that a review request fires to start a review session.
_Avoid_: trigger, webhook
