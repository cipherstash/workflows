# Changelog

## [2.0.0](https://github.com/cipherstash/workflows/compare/v1.0.0...v2.0.0) (2026-12-11)


### ⚠ BREAKING CHANGES

* **review:** the settle job now holds contents: read to compare commits, and GitHub refuses to start the reusable workflow unless the calling job grants it. Callers must add contents: read to the calling job's permissions, as the example caller now does, before pinning a release with this change.

### Features

* **claude-review:** let each repository choose its comment command ([57304eb](https://github.com/cipherstash/workflows/commit/57304eb719e9f54020c1b1b981b728f661db2a8d))
* **claude-review:** let each repository choose its comment command ([29450c4](https://github.com/cipherstash/workflows/commit/29450c41ae16f4b35a1414f57b92436cdf39d3f7)), closes [#69](https://github.com/cipherstash/workflows/issues/69)
* **release:** make releases with release-please and open a pin PR after each release ([#97](https://github.com/cipherstash/workflows/issues/97)) ([056c019](https://github.com/cipherstash/workflows/commit/056c019d40cc15b4431010629b66f9977465aed4))
* **review:** choose trigger events with the trigger-events input ([17c708a](https://github.com/cipherstash/workflows/commit/17c708a63ed6036f3992521031a9622263660678)), closes [#82](https://github.com/cipherstash/workflows/issues/82)
* **review:** let personal repository owners request reviews ([bc4e98c](https://github.com/cipherstash/workflows/commit/bc4e98ce900a178a6e03ac67b20ae85e736977f3))
* **review:** let personal repository owners request reviews ([ad068c5](https://github.com/cipherstash/workflows/commit/ad068c5a26ce6b893fd97295f5e6b2d33141a953)), closes [#70](https://github.com/cipherstash/workflows/issues/70)
* **review:** name the commit before the push in a Push decision ([413356a](https://github.com/cipherstash/workflows/commit/413356af9bb41ecb8e89ffb01e0fc7107f1de514)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **review:** review a draft on Requested reviewer only with review-drafts ([#98](https://github.com/cipherstash/workflows/issues/98)) ([2e291e0](https://github.com/cipherstash/workflows/commit/2e291e0a5726ef98116a391a5b938b20fd9392ae))
* **review:** review a push to a ready pull request ([c0094ac](https://github.com/cipherstash/workflows/commit/c0094aca7c72dd8679ea529172f13bbfa4ab86a3)), closes [#52](https://github.com/cipherstash/workflows/issues/52) [#50](https://github.com/cipherstash/workflows/issues/50)
* **review:** review an opening with the agent requested when Requested reviewer is off ([6e0b0b9](https://github.com/cipherstash/workflows/commit/6e0b0b909d1575ba0e437923948a209b0853924e)), closes [#84](https://github.com/cipherstash/workflows/issues/84)
* **review:** review drafts when opened with the review-drafts input ([b8f79d2](https://github.com/cipherstash/workflows/commit/b8f79d20770e03d4a8e701652ac93e121bfb6ed0))
* **review:** review drafts when opened with the review-drafts input ([dc26510](https://github.com/cipherstash/workflows/commit/dc26510ef5c0a4feca80be3ac9b07c22f51aa279)), closes [#83](https://github.com/cipherstash/workflows/issues/83)
* **review:** skip a Push review when the push changes nothing ([678858b](https://github.com/cipherstash/workflows/commit/678858b3601711c16f2f660e38d69283f3917947))
* **review:** split Ready into the Opened and Marked ready trigger events ([187a242](https://github.com/cipherstash/workflows/commit/187a24212b1a1d2ecfe549bd4cea8eca380a3954)), closes [#81](https://github.com/cipherstash/workflows/issues/81) [#80](https://github.com/cipherstash/workflows/issues/80)
* **review:** wait for pushes to settle before reviewing a push ([e0f1c5d](https://github.com/cipherstash/workflows/commit/e0f1c5d8596820b8610fc61035f37f5bf8bdc3ac))
* **review:** wait for pushes to settle before reviewing a push ([a6eb842](https://github.com/cipherstash/workflows/commit/a6eb842f30ed6245a15012a10dc84440628730ab)), closes [#53](https://github.com/cipherstash/workflows/issues/53) [#50](https://github.com/cipherstash/workflows/issues/50)


### Bug Fixes

* **claude-review:** make the output delimiter work outside Linux ([72b7a72](https://github.com/cipherstash/workflows/commit/72b7a72169b4036b329250ee0074dcb1765dc547))
* **claude-review:** make the output delimiter work outside Linux ([d6bb5f9](https://github.com/cipherstash/workflows/commit/d6bb5f9f6798304fc4f5227672c0ac5c1873c5e5))
* **examples:** skip bot comments in the caller's filter ([0d9ef4a](https://github.com/cipherstash/workflows/commit/0d9ef4a2b8c2164fa871bb1cf532141ea84b18d5)), closes [#69](https://github.com/cipherstash/workflows/issues/69)
* **examples:** skip the opening at the caller too, so one review holds at the v1.0.0 pin ([a60c6c9](https://github.com/cipherstash/workflows/commit/a60c6c94e5729030e1c2b1050cb5728bb4729926))
* **request-decision:** match every comment command the same way, and reject a line break ([f282ea4](https://github.com/cipherstash/workflows/commit/f282ea4d3c5d55900f815b013423bd8a3812e34f)), closes [#69](https://github.com/cipherstash/workflows/issues/69)
* review a pull request once when it opens with the review agent requested ([6a4d90c](https://github.com/cipherstash/workflows/commit/6a4d90cfa43b19ea64b1cf75e253c7e0ea5e09e4))
* review a pull request once when it opens with the review agent requested ([88d89ef](https://github.com/cipherstash/workflows/commit/88d89ef1e084b0c948fde45b9db09c24443b3c7a))
* **review:** address review feedback on owner authorization ([2b28701](https://github.com/cipherstash/workflows/commit/2b28701a50959a55e5a62ef6f152a12bb5b324c6))
* **review:** count a retarget during a review as after it ([2c65553](https://github.com/cipherstash/workflows/commit/2c65553371ec63411dcf57b7a91ffb4cbf5197fc)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **review:** count only the review agent's attestations in a Push review ([4f0396b](https://github.com/cipherstash/workflows/commit/4f0396b7db4cacb4f2da93413b1ccbb5813c8db8))
* **review:** keep the self-test and the real caller from cancelling each other's requests ([98e99e8](https://github.com/cipherstash/workflows/commit/98e99e8511be35591a4f4732db89faebd6c7bad4))
* **review:** queue Push requests apart from the other kinds ([e247d2d](https://github.com/cipherstash/workflows/commit/e247d2d995bfb6b40a0be043c461c82a39a3447d)), closes [#52](https://github.com/cipherstash/workflows/issues/52) [#50](https://github.com/cipherstash/workflows/issues/50)
* **review:** review a skipped push's commits with the next push ([2588065](https://github.com/cipherstash/workflows/commit/258806565dd12d32099344ec5348a60332e7d151))
* **review:** send a Push review when an edit moved to an identical block ([5d19f2b](https://github.com/cipherstash/workflows/commit/5d19f2b06ee24d4d370fdcfd104330f61775a2cc)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **review:** send a Push review when the base branch changed a file with no patch ([20c7057](https://github.com/cipherstash/workflows/commit/20c705776510365faf5749a5fe628cea31625097)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **review:** send a Push review when the base branch changed after the review ([ed4a5d2](https://github.com/cipherstash/workflows/commit/ed4a5d2d30fec07f703ec680c90437266ead7299)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **self-test:** check a diff-unchanged skip by what it implies, not the pull request's state ([2adc1ef](https://github.com/cipherstash/workflows/commit/2adc1efde8d17f178bd1f47f7ae4c3339974c816)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **self-test:** check that a settle skip matches the pull request ([d55afd2](https://github.com/cipherstash/workflows/commit/d55afd28477bef6fd3cf3a1ce1a7f121374b4fdb))
* **self-test:** fail a diff-unchanged skip of a push that changes files ([daba06f](https://github.com/cipherstash/workflows/commit/daba06f2b3984b88c46a8e435719bbfb11b27940)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **self-test:** pass a push's draft or closed skip only when the settle wait made it ([db67604](https://github.com/cipherstash/workflows/commit/db67604284468eb261af877369f65f9b6ed41f57)), closes [#53](https://github.com/cipherstash/workflows/issues/53)


### Documentation

* address review feedback on the comment-command docs ([0abb71e](https://github.com/cipherstash/workflows/commit/0abb71ed7bf1ddae8e288362f1acd086c656398a))
* **adr:** name reopen and draft toggle as ways to start a review ([e27102e](https://github.com/cipherstash/workflows/commit/e27102e52d398b867bcd9ce5ed81ca618a8c2dc0)), closes [#50](https://github.com/cipherstash/workflows/issues/50) [#51](https://github.com/cipherstash/workflows/issues/51)
* **adr:** only the review agent's attestations set where a Push review starts ([c075519](https://github.com/cipherstash/workflows/commit/c075519f568186f625649f3c8c8fe0043e7a2885))
* **adr:** record skipped pushes' unreviewed commits and the Push queue ([29a103b](https://github.com/cipherstash/workflows/commit/29a103b919c5a00e17d53cbea685c4b9d1496dde))
* **adr:** record the Push review limit and the unchanged-push skip ([e4d073b](https://github.com/cipherstash/workflows/commit/e4d073bd99f6d912b1c8a25fabf92160320689e7))
* **adr:** record the Push review limit and the unchanged-push skip ([ee42c5b](https://github.com/cipherstash/workflows/commit/ee42c5b86c17f917cc2ae4dad4408c6d44500244))
* **adr:** record why pushes to ready pull requests get reviewed ([7096dcc](https://github.com/cipherstash/workflows/commit/7096dccc84e820569d9df5b4d01d5d46ee998fe5)), closes [#51](https://github.com/cipherstash/workflows/issues/51) [#50](https://github.com/cipherstash/workflows/issues/50)
* **adr:** review a push with no attestation, and keep context in the unchanged-push comparison ([886ad1a](https://github.com/cipherstash/workflows/commit/886ad1afc95950c67ab5c313d115dcbe499bb5ed)), closes [#63](https://github.com/cipherstash/workflows/issues/63)
* **adr:** review a skipped push's commits with the next push ([6200db5](https://github.com/cipherstash/workflows/commit/6200db579538fefb7f435c748e2d19669b7bbf7b))
* **adr:** say why Push reviews of the review agent's pushes cannot loop ([c6881dd](https://github.com/cipherstash/workflows/commit/c6881dd9ee4a1ba6c2b5d07399822cffe909fc7e)), closes [#50](https://github.com/cipherstash/workflows/issues/50) [#51](https://github.com/cipherstash/workflows/issues/51)
* **claude-review:** say the comment command ignores case for ASCII letters only ([412a94c](https://github.com/cipherstash/workflows/commit/412a94c19e413e84e06e8a4476e81a3fa6f57154)), closes [#69](https://github.com/cipherstash/workflows/issues/69)
* **examples:** name the Requested reviewer request, and say which agent edits a caller needs ([fe9536a](https://github.com/cipherstash/workflows/commit/fe9536a8be29d0435f6ad3140ccbd6db2d258fa6))
* **examples:** start the review only for comments that begin with the agent, and fit the header to copies ([5ce7282](https://github.com/cipherstash/workflows/commit/5ce7282021570e3d9303cbec347332761cc2d450))
* **readme:** cut repeated comment-command matching rules ([afd0d5e](https://github.com/cipherstash/workflows/commit/afd0d5e4876fc3f5ec9e5d152958f8a40b4d4e13))
* **readme:** describe an opening with the agent requested in both cases ([9cb8b9b](https://github.com/cipherstash/workflows/commit/9cb8b9bc2cc4d814f78fab83fb6b5687a9f261f9)), closes [#84](https://github.com/cipherstash/workflows/issues/84)
* **readme:** describe the Opened and Marked ready trigger events ([ea0e7ac](https://github.com/cipherstash/workflows/commit/ea0e7ace229dba4ef910b913ce2b8803fb9d3040)), closes [#81](https://github.com/cipherstash/workflows/issues/81)
* **readme:** document the trigger-events input ([b69b3c5](https://github.com/cipherstash/workflows/commit/b69b3c53bb085da86e483d7f98ae794502e87ad8)), closes [#82](https://github.com/cipherstash/workflows/issues/82)
* **readme:** note that the ready kind became opened and marked-ready ([00bf3aa](https://github.com/cipherstash/workflows/commit/00bf3aa5ef282bdd86a84d6e7d94e5c4916be229)), closes [#81](https://github.com/cipherstash/workflows/issues/81)
* record trigger events in CONTEXT.md and ADR 0003 ([1bdc769](https://github.com/cipherstash/workflows/commit/1bdc769f7cc8b136930d8f1b7d672935d0d0c3c1)), closes [#80](https://github.com/cipherstash/workflows/issues/80)
* **review:** describe Push reviews and how to turn them on ([8173110](https://github.com/cipherstash/workflows/commit/81731103a44cce778a1118878e6d034d4e2b7e34)), closes [#52](https://github.com/cipherstash/workflows/issues/52)
* **review:** describe the settle wait, its skips and its cost ([2823257](https://github.com/cipherstash/workflows/commit/2823257e293f4a881f8c87e32396ac366741851b)), closes [#53](https://github.com/cipherstash/workflows/issues/53)
* **review:** rewrap the example caller's Push paragraph ([b8ab338](https://github.com/cipherstash/workflows/commit/b8ab33808c9752638b2d434bcfd630686ddd7f3d))
* **review:** say a Push fire can overlap a fire of another kind ([3e3ea3a](https://github.com/cipherstash/workflows/commit/3e3ea3ab7dc80aa977142be98f47c82c5942acbb)), closes [#52](https://github.com/cipherstash/workflows/issues/52)
* **review:** say a settled push's review covers the earlier pushes' commits ([f9683a6](https://github.com/cipherstash/workflows/commit/f9683a6b5abbd039d44fd47b737025e412431108))
* **review:** say PAGE_SIZE pages every listing, and point at the permissions test ([e88ab99](https://github.com/cipherstash/workflows/commit/e88ab9915177a23c0374b8f158651ee01782b542)), closes [#79](https://github.com/cipherstash/workflows/issues/79)
* **review:** say the double event at opening is not yet confirmed live ([ca8c7fd](https://github.com/cipherstash/workflows/commit/ca8c7fdaf8f12ef8a2385fccd58a6792018a26f7)), closes [#45](https://github.com/cipherstash/workflows/issues/45)
* **review:** say what a push with no commit id after it does, and name a superseded push ([73f7cbe](https://github.com/cipherstash/workflows/commit/73f7cbe272f74b6a9fe81dffcf16bc4cfa8dfcec))
* **review:** say which commits a burst's one review covers, and when no push is reviewed ([4639d30](https://github.com/cipherstash/workflows/commit/4639d30f136ac182392be4af272a5f58341fa75c)), closes [#53](https://github.com/cipherstash/workflows/issues/53)
