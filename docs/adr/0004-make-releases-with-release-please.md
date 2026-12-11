# Make releases with release-please

Status: accepted, 11 December 2026. Spec: [#92](https://github.com/cipherstash/workflows/issues/92).

release-please now makes the releases of the shared review workflow. The cipherstash/skills repository does the same, and this decision follows its decision record, [ADR 0022](https://github.com/cipherstash/skills/blob/main/docs/adr/0022-releases-are-made-by-release-please.md).

Before this, a maintainer made each release by hand. v1.0.0 was a tag on a merge commit. Its release notes were written from memory and published days later. Nothing decided when a release was due or which version it needed. So a change that breaks callers could go out as a minor version. After each release, someone also had to move the pin in two caller files by hand.

## How releases work

- On each push to `main`, `.github/workflows/release.yml` runs release-please. release-please keeps one Release PR open. The Release PR collects the changes merged since the last release. The Release PR raises the version in `version.txt` and adds the changes to `CHANGELOG.md`.
- A maintainer merges the Release PR when they want a release. Merging it tags `v<version>` and publishes a GitHub Release, with notes made from the pull request titles.
- After the release, the same workflow opens a pin PR, titled `chore(release): pin v<version>`. The pin PR moves `examples/claude-review.yml` and `.github/workflows/code-review.yml` to the release's commit, as `<sha> # v<version>`. `.github/scripts/pin_release.py` makes the change, so both files stay the same byte for byte.

## What we decided

- **Pull requests merge by squash only, and the title follows Conventional Commits.** release-please reads every commit on `main`. With squash merges, the pull request title becomes the commit title, so only the title needs checking. The `pull-request-title` job checks it with `.github/scripts/check_pr_title.py`. The job runs again when the title is edited.
- **A breaking change is marked with `!` in the title.** The pull request body also has a `BREAKING CHANGE:` footer that says what callers must do. The squash commit message is the pull request body, so the footer reaches `main` and the release notes.
- **Only the Release PR changes the version.** `.github/scripts/check_release_version.py`, in the `release-version` job, fails a pull request into `main` that changes `version.txt`, unless its head branch starts with `release-please--`. Anyone who can push a branch can give it that name, but the pull request still needs a review to merge.
- **The release workflow acts as the release GitHub App.** A pull request opened with `GITHUB_TOKEN` starts no workflows, so the Release PR and the pin PR would never run the required checks. The App also creates the `v<version>` tags, as a bypass actor on the `release-tags` ruleset.
- **The pin PR's commit is made through GitHub's API,** with GraphQL's `createCommitOnBranch`. GitHub signs a commit that the App makes this way, so the commit passes the signed-commit rule on `main`. A `git commit` on the runner would not be signed.

The changelog shows `feat`, `fix`, `docs` and `revert` changes, and each of them makes a release. The changelog hides `perf`, `refactor`, `chore`, `test`, `ci`, `build` and `style` changes, and none of them makes a release.

## Differences from cipherstash/skills

- **The pin PR.** Users of cipherstash/skills install from `main` and pin nothing. Callers of this workflow pin it by commit. The pin must name the commit that merging the Release PR makes, so it cannot be part of the Release PR. A second job opens the pin PR after the release.
- **The version starts at 1.x.** `bump-minor-pre-major` is off, so a breaking change raises the major version.
- **The version is in `version.txt`,** with release type `simple`. The changelog is at the root. The whole repository is one package. The tag has no component name, so it is `v<version>`, like `v1.0.0`.
- **The first release is v2.0.0.** The manifest starts at `1.0.0`, from v1.0.0's commit. The `kind` output change since v1.0.0 breaks callers, but it merged without a `!`, so the config sets `release-as: 2.0.0`. The pin PR for v2.0.0 removes it, so later releases follow the titles again. `tests/test_release_workflow.py` fails once the callers pin v2.0.0 or later while `release-as` is still set, so the pin PR cannot merge without removing it. The Release PR keeps it, because release-please reads it to make v2.0.0. Once the manifest is at v2.0.0, the version check fails every other pull request into `main` until the pin PR merges. release-please makes the `release-as` version whenever it is set, so the next releasable change would make v2.0.0 again.
- **The title check allows `style`.** The changelog already hides it, so all 11 types can be used. The check also names what is wrong with a title. It tells the author of a title from GitHub's Revert button to retitle it `revert: <description>`.
- **The version check passes while `main` has no `version.txt`.** The pull request that adds release-please adds the file, so there is nothing on `main` to compare it with.
- **The checks are jobs of their own,** in `.github/workflows/release-checks.yml`, so each one can be a required status check. In cipherstash/skills, they are steps of the `validate` job. They are apart from `.github/workflows/checks.yml` because they run again whenever a pull request is edited. In `checks.yml`, that would run the whole test matrix on every edit. Skipping the other jobs on an edit would not work: a skipped job reports as passing, so it would hide an earlier failure.
- **The release workflow pins every action by full commit,** like the rest of this repository. So the `zizmor` and `actions-lock` jobs check it too.

## Differences from the spec

- **The version check runs on every pull request, and passes for a base other than `main`.** The spec ([#92](https://github.com/cipherstash/workflows/issues/92)) has it fail whenever the version differs from the base branch's. A stacked pull request into a feature branch does not release anything, so the check passes it without comparing. The check still runs, and reports a result, on every pull request, so it can be a required status check: a check that did not run at all would leave the pull request waiting for it. It also compares with the point where the branch left `main`, not the tip of `main`, so a release merged after the branch started does not fail it.
- **The version check reads the base from the local branch when `origin/<base>` is missing.** The spec reads it from `origin/<base>` only. CI always fetches `origin/<base>`, so the fallback only applies when the check is run by hand.

## Settings this needs

A repository admin makes these changes by hand ([#94](https://github.com/cipherstash/workflows/issues/94), [#96](https://github.com/cipherstash/workflows/issues/96)). Make them before the release workflow first runs.

- Allow squash merges only.
- Set the squash commit title to the pull request title, and the squash commit message to the pull request body.
- Reduce the `main` ruleset's allowed merge methods to squash.
- Install the release GitHub App on this repository with contents write, pull requests write and workflows write. The pin PR changes `.github/workflows/code-review.yml`, and a GitHub App can change a workflow file only with workflows write.
- Set the App's client ID as the repository variable `RELEASE_APP_CLIENT_ID`, and its private key as the secret `RELEASE_APP_PRIVATE_KEY`.
- Add the App as a bypass actor on the `release-tags` ruleset. Otherwise only the maintain and admin roles can create `v*` tags.
- Turn on immutable releases.
- Make `pull-request-title` and `release-version` required status checks on `main`.

## Considered options

- **Keep releasing by hand.** Rejected: the problems above stay, and nothing reminds anyone to move the pins.
- **Move the pins in the Release PR.** Rejected: the commit the pin must name does not exist until the Release PR merges.
- **Commit the pin with `git commit` on the runner.** Rejected: the commit would not be signed, and `main` requires signed commits.
- **Keep a `release` branch that moves to each tag.** Rejected for now: callers pin a commit, so a moving branch gives them nothing.

## Consequences

- A merged change reaches callers only after a maintainer merges the Release PR, and Dependabot then proposes the new tag to each caller.
- Every pull request title must name a type. A contributor must mark a change that breaks callers with `!`.
- A maintainer must merge the pin PR. Edits that depend on the release, such as removing a caller condition the release makes redundant, are added to it by hand.
- Until squash-only merging is set, a merge commit can still reach `main` with commit titles nobody checked.
