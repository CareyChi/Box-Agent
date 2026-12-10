# Development progress

## Work inventory

| Work | Development | Formal review |
| --- | --- | --- |
| Baselines, architecture and file ownership | Complete | Five complete rounds; current verdict REQUEST_CHANGES with two new P2 terminal findings |
| Terminal UI, commands and noninteractive output | Same-session queue/draft/attachment handoff integrated | T4-01 independently closed; T5-01 initial --attach and T5-02 active steering control remain open |
| Agent profiles, settings and permissions | Initial eager MCP snapshots enter the existing profile sync path | R4-01 independently closed by ten current CLI/stdio/native cases and wire/log audit |
| Context controls and durable session operations | D4-01 host-restore documentation corrected; native behavior unchanged | R1/R3 and RR1/RR2 original triggers remain closed; D4-01 independently closed |
| Office authentication, models and effort | Read-only shared Office view and native credential selections integrated | C02/C03/C2-01 independently closed, including legal catalog and native/shared credential routes |
| MCP and computer-use integration | Initial eager sync and its no-task no-op share the native/profile contract | C01/C04 and R2 remain closed; R4-01 closed with eager/deferred/restricted controls |
| Scoped Skills and plugin package lifecycle | Ordinary native cleanup errors finish close bookkeeping and preserve committed receipts | C4-01 independently closed by original unconditional disposer PTY, native writer and error controls |
| Integrated acceptance and package verification | Fourth repair product still matches the independent c7c323f package | Exact ba34dd6 gate passed all five jobs; same-product installation proof reused, two new findings block approval |
| First implementation push | Published as `fbfaf46272a5631c31f3b7951eceec862bd8e720` | Complete |
| First review report push | Published as `b459d4de64233df857a926fbb50535922d2cbf0f` | 16 confirmed issues; batch repairs started only after publication |
| First repair push and subsequent review | Published as `3f121958a6feef09597637920cdc01a54f894700` | Second complete review finished after its exact-head gate succeeded |
| Second review report push | Published as `8e4992c99332a43e2d6a8f1c8758e345745598dd` before repairs | Ten confirmed P2 findings; its five CI jobs succeeded |
| Second repair push and subsequent review | Published as `c4c9d0e0eb7d4231d5496b97ed083faf41029718` | Third complete review finished after its exact-head gate succeeded |
| Third review report push | Published as `6b210f03c5ee70a62841e3ac87d2409f44e81d2a` before repairs | Five P2 findings; overall CI failed on Linux 3.10 rg installation, while native and other three terminal jobs succeeded |
| Third repair batch | Source and CI frozen at `6dc95e1`; published at `6b4582c`, followed by same-tree `dd1ea05` and receipt `5d260c9` | Complete fourth review followed the receipt Head's successful exact-Head gate |
| Report CI recovery | Fixed official rg helper delivered; isolated install, 108 search checks and 12 preflight contract checks passed | CI3-01 closed on 5d260c9: Linux 3.10/3.12 and native jobs installed verified rg and completed their tests |
| Fourth complete review | All 69 original-base changed paths covered by three finished read-only partitions | Three P2 findings and one P3 finding published at `eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e` before repairs |
| Fourth repair batch | Published at `42286536056b97351cbfeb923476ec9e3fdc06c1`; product tree still matches the independent package | First Windows failure remains recorded; all four original fourth-round findings closed in the fifth review |
| CI4-01 acceptance correction | Published at `ba34dd6d535024a968d824299d929485325fd622`; product and build inputs unchanged | Its exact-Head native/ACP and four platform jobs passed; old Windows internal timeout cause still unknown |
| Fifth complete review | All 74 original-base paths covered by three finished read-only partitions | Two P2 findings, REQUEST_CHANGES; complete report prepared before any fifth-round repair |
| Final main promotion | Pending | Not started |

## Baseline verification

Source: `da029d484c86eb83d5af1f55f372170c4fb7df1c`. Environment: Linux, Python 3.12.16, locked dependencies installed with `uv sync --extra dev --frozen`.

```bash
python -m pytest tests/test_cli*.py tests/test_auth*.py \
  tests/test_reasoning_effort.py tests/test_model_profiles.py \
  tests/test_session_log.py tests/test_agent_session.py \
  tests/test_compaction*.py tests/test_prompt_cache_prefix.py \
  tests/test_stable_request_prefix.py tests/test_system_prompt_contract.py -q
```

Result: **633 passed in 22.58 seconds**. This is a focused compatibility baseline, not a whole-repository result or live-account test.

The full unmodified-source suite completed with **15,653 passed, 460 skipped and 27 failed**. The separate offline ACP harness passed **243 tests**. [baseline-validation.md](baseline-validation.md) records the commands, observed environment errors and all failure identities for regression comparison. The original wheel and source distribution also built successfully.

## Development integration

Runtime services were integrated from local commit `9273df9b6ec01e63ec6a49e25142bc79f3670df0`. Their focused development run passed 188 tests, covering the new services and the native compaction/session contracts they use. This earlier checkpoint preceded terminal integration, final development acceptance and formal review; their subsequent results are recorded below.

Compatibility services were integrated from local commit `66824ef`. Their focused development run passed 321 tests, including real stdio MCP fixture connections and native HTTP request comparisons. These results do not represent live account authentication or physical desktop operation.

The first integrated product checkpoint is `50f1fe9565186098c20644b27913d53d34addd77` (`box_agent` tree `0475da586ee286375627affab8b9b4e878584310`). Python 3.10 terminal/service/native compatibility acceptance passed **722 tests in 73.67 seconds**; the separate offline ACP harness passed **243 tests in 13.57 seconds**. Python 3.10 package compilation passed.

Its full native run produced **15,759 passed, 460 skipped and 36 failed in 465.88 seconds**. All 27 original environment failures recurred. Three additional checks concerned the new optional compaction port and were addressed in `d5dbe32`, with explicit default-omission and engine-forwarding contracts. Six presentation stderr/JSON checks failed in the full concurrent run but did not reproduce in the targeted two-module run (**45 passed, 4 skipped**). They remained unresolved at that checkpoint and were checked again with additional failure-output capture in the final independent run recorded below.

That checkpoint's wheel and source distribution built from a Git archive and the wheel installed into an independent Python 3.12.16 environment. All 78 runtime dependencies passed the package check. Repository-external import, help, Agent/settings/session commands and a real loopback hosted HTTP/SSE task passed; the installed package retained all five entry points and the fixed identity/prompt snapshots. The wheel SHA-256 is `355ef25ed2d4c30ca5437d59367a8cb6ce777cba06cafe5f010d2efcc3a063ed`. This checkpoint precedes D20's local workflow completion, so it is not represented as the final implementation result.

## Publishing

All remote changes use `CareyChi/Box-Agent`. Implementation and review checkpoints use `feature/claw-experience`; promotion to `main` follows final acceptance. Published commit identifiers and corresponding tested trees will be recorded as each checkpoint completes.

The implementation was published as `fbfaf46272a5631c31f3b7951eceec862bd8e720`, equivalent to local documentation checkpoint `7c809765fcbbc37af3067ce0e2f4e0507871cdba`. Every uploaded blob and the full tree `b86cefba9f3ae421228ff995571e363a91a34086` matched the local objects; a public fetch confirmed the same tree.

All three first-round review partitions finished before any repair. [first-review.md](../review/first-review.md) contains all 16 confirmed findings (3 P1, 13 P2), the complete source coverage and actual CI evidence. The normal GitHub native suite passed 15,815 tests with 486 skips and no failures, followed by 243 ACP passes. The four terminal matrix jobs failed for the recorded dependency and platform-fixture issues; these are part of the same repair batch.

Before the review report ref update, the expected-SHA check detected an additional remote commit, `308f2636f6a45983780240937fdfc1e302e10825`, containing CI/fixture corrections. It was preserved and integrated locally as `cbb81ea`, with the product tree unchanged. The published report follows the preserved remote history; these corrections do not change the first review's frozen findings.

A subsequent lease check found `bdb6320b52015f795333fe2916c2bc8388b72c92`, containing input-handoff and PTY synchronization changes. This additional remote work was also preserved. Its product changes are outside the first review's frozen SHA and must be included in the next complete review.

The complete first review was published as [`b459d4de64233df857a926fbb50535922d2cbf0f`](https://github.com/CareyChi/Box-Agent/commit/b459d4de64233df857a926fbb50535922d2cbf0f), equivalent to local `f925852349d39c4c6e38a0220b4e42ae969e028e` and full tree `2694cba4df7859ff7de7a594c91d689c850ab00b`. All 16 findings remain in the original report unchanged. Repairs began after this publication.

The complete first repair batch and its record were published as [`3f121958a6feef09597637920cdc01a54f894700`](https://github.com/CareyChi/Box-Agent/commit/3f121958a6feef09597637920cdc01a54f894700), equivalent to local `f24613fd518b4f28827a19c292ca72914c9940b6` and full tree `0fbd111878e9da07107d2b3f19044ab5cc2dacdf`. Its product tree remains `264102ba1dce20467b764ce2b4ce3dcc93c86fe7`, matching the frozen build/install source. The second review uses this published Head and the entire original-base diff.

The complete second report was published as [`8e4992c99332a43e2d6a8f1c8758e345745598dd`](https://github.com/CareyChi/Box-Agent/commit/8e4992c99332a43e2d6a8f1c8758e345745598dd), equivalent to local `47329b6b0262669437fdbbce71253402868083ca`, full tree `26a5a091a112fd624ee39edbe8c9633acbb4b156`. Second-round repairs started only after that publication. [Run 48500569700](https://github.com/CareyChi/Box-Agent/actions/runs/48500569700) passed its real full preflight and all four terminal matrix jobs; those results belong to the report's unchanged first-repair product tree.

The complete second repair batch and its record were published as [`c4c9d0e0eb7d4231d5496b97ed083faf41029718`](https://github.com/CareyChi/Box-Agent/commit/c4c9d0e0eb7d4231d5496b97ed083faf41029718), equivalent to local `81a6573d50ee64dadcceac8b4e9be1f59f6eacc4`, full tree `84deff51c4bba245e2354542bcb0367714fc2d7c`. Product tree `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f` still matches the frozen `2f78449` build/install source. [Run 48504874980](https://github.com/CareyChi/Box-Agent/actions/runs/48504874980) completed the actual preflight and all four terminal matrix jobs successfully before the third complete review started.

The complete third report was published as [`6b210f03c5ee70a62841e3ac87d2409f44e81d2a`](https://github.com/CareyChi/Box-Agent/commit/6b210f03c5ee70a62841e3ac87d2409f44e81d2a), equivalent to local `79b626fc2a07e184f8ee078c6d53c93399792543`, full tree `24e7330a0cad71b106a438373d3f7f1388cffab0`. The report retains the second repair's product tree. Its [run 48510130644](https://github.com/CareyChi/Box-Agent/actions/runs/48510130644) finished with an overall failure: Linux 3.10 failed during rg installation before tests, while native and the other three terminal jobs succeeded. These are that report Head's actual results, separate from the preceding source Head. Third-round repairs started only after the report publication.

The third repair and its documentation were published as [`6b4582c942a5068c98e5894447e813b44acba845`](https://github.com/CareyChi/Box-Agent/commit/6b4582c942a5068c98e5894447e813b44acba845). Completion of an earlier asynchronous publication was followed by the empty commit [`dd1ea05fca0903624942ae9168d6d64d6cc55cab`](https://github.com/CareyChi/Box-Agent/commit/dd1ea05fca0903624942ae9168d6d64d6cc55cab). Both have full tree `e9135e0d27eb4917cc1610fabb4bbca6a73e2a31`, equal to local `2f5a42796c60f6239b085b0cf30a7dd77601fb9f`, and product tree `7ffa15a562b053d20b68ed7374ae84dd97e84c80`. No product edits were duplicated or history overwritten. The empty commit did not trigger the path-filtered workflow; its parent's run is not a gate for the empty Head.

The [publication receipt](../review/third-repair-publication.md) was then published as [`5d260c9b9d453919ebd0e7fc88e55882aae5fc37`](https://github.com/CareyChi/Box-Agent/commit/5d260c9b9d453919ebd0e7fc88e55882aae5fc37), equivalent to local `102e6bac1853b440d34df503ff3a377e3c5c4b8f`, full tree `a29a8f531ab2cfeb5fa964157cbee86d39ed9005`, with the product tree unchanged. Its own [run 48514668050](https://github.com/CareyChi/Box-Agent/actions/runs/48514668050) passed the real complete preflight and all four terminal jobs before the fourth review began. These later results supplement the historical receipt; they do not rewrite the earlier failed report run or reuse a parent commit's check.

The complete fourth report was published as [`eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e`](https://github.com/CareyChi/Box-Agent/commit/eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e), with parent `5d260c9b9d453919ebd0e7fc88e55882aae5fc37`, corresponding local commit `755bfd1292395eba8f9b1a154aa010271186427e` and full tree `fe282585330e6b73cb7d1bf98593dee520053b92`. The root session verified the remote ref before assigning the fourth repair batch. The report preserves its three P2 and one P3 findings; its publication does not make its parent Head's CI a check for new repairs.

That report Head's own [run 48521703400](https://github.com/CareyChi/Box-Agent/actions/runs/48521703400) subsequently completed all five jobs successfully: native passed 15,963 with 486 skips in 810.13 seconds, followed by 243 ACP passes in 11.99 seconds. Its four terminal jobs also succeeded. This is the fourth report checkpoint with the preceding product tree, not the `c7c323f` repair source's future gate.

The fourth repair batch was published as [`42286536056b97351cbfeb923476ec9e3fdc06c1`](https://github.com/CareyChi/Box-Agent/commit/42286536056b97351cbfeb923476ec9e3fdc06c1), with parent `eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e`, corresponding local commit `1a9ae2eeada05530e03599c234d4b785e07d93ae` and full tree `326822dc2e397da73d65868fae7554526f2bef8c`. The product tree is `538286ae5dd7750863265a8ee699372f387cad86`, equal to the frozen build/install source. Its own [run 48525246970](https://github.com/CareyChi/Box-Agent/actions/runs/48525246970) completed with an overall failure: native/ACP, Linux and macOS succeeded; one Windows configuration-isolation test timed out in doctor. This failed gate prevented the fifth complete review from starting.

The CI4-01 correction was subsequently published at [`ba34dd6d535024a968d824299d929485325fd622`](https://github.com/CareyChi/Box-Agent/commit/ba34dd6d535024a968d824299d929485325fd622), full tree `c750eb0b0ed15d887540c6668e161474c0c9cee3`, unchanged product tree `538286ae5dd7750863265a8ee699372f387cad86`. Its own [run 48529265667](https://github.com/CareyChi/Box-Agent/actions/runs/48529265667) completed all five jobs successfully before the fifth review began. The fifth complete report is now prepared for publication; no fifth-round repair or final main promotion has occurred.

## Final development acceptance

The completed development snapshot is `0b63e2de7315b3d8af2ce13f9db768ff3a204ca0`, with `box_agent` tree `15d30670d32ae75008eb4182b9ba84f21ea526ad`. Subsequent acceptance-document commits do not alter this product tree.

- Standalone full native suite: **15,814 passed, 460 skipped, 27 failed in 450.98 seconds**. The failure-ID set is exactly the unmodified baseline's 27 environment failures, with no additions or removals. The six intermittent presentation JSON failures from the earlier concurrent run did not recur. Additional JSON-error diagnostics were enabled but did not change product behavior.
- Python 3.10 terminal, service and native compatibility suite: **873 passed in 108.61 seconds**. Package compilation also passed on Python 3.10.
- Separate offline ACP harness: **243 passed in 12.83 seconds**.
- The final Git-archive wheel and sdist built successfully; the wheel installed in a fresh non-editable environment. Six repository-external process probes passed, including the real hosted HTTP/SSE request. All 78 installed packages passed dependency checks.
- Seven real POSIX PTY flows cover queued input/cancellation, permission/draft handoff, workspace/resume, PR/issue drafts and plugin/Skill lifecycle. Windows/macOS native terminal verification is assigned to the cross-platform CI matrix after publication.

[acceptance.md](acceptance.md) records the exact commands, artifact hashes, preserved identity checks and live-validation boundary. These checks established the implementation freeze before the first publication and formal review; subsequent review results are recorded above.

## First repair batch

The completed repair source is frozen at `f2cb7d3d680c7fa4aab12d7be1078c21bf3a7ce0`, with full tree `2971913c58149fc3ae90c1c67a6e39329c67b091` and `box_agent` tree `264102ba1dce20467b764ce2b4ce3dcc93c86fe7`. It contains runtime commits `1eaf915` and `908976b`, model commit `829b9ff`, MCP/CUA commit `a489877`, workflow commit `f0ef5ad`, and terminal `47dc319` integrated as `f2cb7d3`. The terminal's final null-reset changes passed the eight-module 227-test regression and seven affected real-process cases; the preceding complete nine-module run is recorded separately. The final Python 3.10 CI selection passed **944 tests in 210.61 seconds**, including all 30 real-process cases, with no failures or skips. Package compilation passed, and the separate offline ACP harness passed **243 tests in 12.46 seconds**, also with no failures or skips.

The frozen repair wheel and sdist built from Git archive, and the wheel passed a fresh non-editable Python 3.12.16 installation with 78 compatible packages. All 16 repository-external process checks exited successfully, including explicit configuration isolation and delete/purge followed by a fresh task using the same ID. The two task runs made two local HTTP/SSE requests; all management commands made none. Fixed identity files, entry points, bundled Skills and installed modules matched their recorded sources.

[first-review-fixes.md](../review/first-review-fixes.md) records each finding's actual repair, direct evidence and remaining boundary. [acceptance.md](acceptance.md) separates the repair-lane results from [incoming run 48491128510](https://github.com/CareyChi/Box-Agent/actions/runs/48491128510): that five-job success belongs to `bdb6320`, before this repair batch, and is not the new repair Head's CI.

The workflow ran the unchanged four-stage `general_review/ci/preflight.sh` as the real `teamwork/local-ci` job for `3f12195`. [Run 48495661068](https://github.com/CareyChi/Box-Agent/actions/runs/48495661068) passed dependency synchronization, compilation, the native and ACP suites, and wheel/sdist builds; all four terminal matrix jobs also succeeded. The second complete review began only after that gate succeeded. Final promotion to `main` still waits for the final report Head's actual successful checks.

## Second complete review

[second-review.md](../review/second-review.md) consolidates all three completed read-only partitions over the full original-base diff. The verdict is **REQUEST_CHANGES: 10 confirmed P2 findings**: six terminal, two runtime and two compatibility/extension findings. Original R1–R3 are closed. Original T1/T4 reproductions now pass, but interactive setup and composite Agent activation reopen their related contracts; C02's colocated non-placeholder credential combination is explicitly reopened. The report does not mark all 16 first-round findings closed.

Review-time checks passed 162 runtime cases, 141 terminal module cases, 16 selected real-process cases and 96 compatibility cases; independent boundary probes established the ten findings despite successful preflight. Five fixed identity/prompt files, native request serializers, wheel product bytes and lock package versions remain unchanged as documented. All source review worktrees were clean at completion, with no second-round repair performed before the report publication.

## Second repair batch

All ten repairs are integrated into frozen source `2f78449b1136b3289c9ffebbfcc63e0ba40173eb`, full tree `70cfec4ded78a71addf5762263bc26d6f138b236`, product tree `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f`. Shared runtime interfaces `19cca602`, model preparation/shared Office views `f6875a6`, plugin persistence `89ceedf`, runtime compaction `519f0a6` and terminal `dbb7629` were integrated sequentially. No simultaneous editing of shared interfaces occurred.

The terminal's complete nine-module run passed 280 checks in 239.47 seconds, including 49 real HTTP/PTY cases. Runtime checks passed 128 focused cases, one added continuous-20-turn case and 276 related native contract cases. Model/authentication compatibility passed 164 cases; plugin/runtime checks passed 141. These overlapping sets remain separate from the frozen source's integrated acceptance.

[second-review-fixes.md](../review/second-review-fixes.md) records the ten implemented repairs, the legal Office catalog before/after comparison, and the precise plugin history/disposal proof. The original reports remain unchanged. Python 3.10 compilation and the complete terminal/service/native compatibility selection passed **997 tests in 306.27 seconds**, with no failures or skips. The separate offline ACP harness passed **243 tests in 12.53 seconds**, also with no failures or skips. A new Git-archive wheel/sdist build, fresh non-editable installation and all 16 repository-external probes passed; all 1,342 package files and path sets match the Git source, snapshot, both archives and installation.

The published repair Head `c4c9d0e` passed the real unchanged four-stage preflight: **15,939 native tests passed, 486 skipped, 0 failed in 868.32 seconds**, then **243 ACP tests passed in 12.19 seconds**, with locked installation, compilation and wheel/sdist builds successful. Linux 3.10/3.12 each passed 997 terminal tests; macOS passed 995 with 2 inapplicable unavailable-sandbox cases skipped; Windows passed 970 with 24 POSIX PTY and 3 shebang fixture skips. These are exact-head remote results, separate from local installation and reviewer probes.

## Third complete review

[third-review.md](../review/third-review.md) consolidates all three finished read-only partitions across the full original-base diff: **64 unique paths**, assigned as 19 runtime, 15 terminal and 30 compatibility/delivery paths. The verdict is **REQUEST_CHANGES: five new P2 findings**. Runtime has no new findings; terminal reports T3-01–T3-03, and extensions reports C3-01/C3-02. No product repair was performed during the review.

The previous findings' original triggers are independently closed. The new failures involve headless startup committing an Agent before rejecting its model selection, a failed Hook save still changing live behavior, configured-Hook reload removing enabled plugin Hooks, Skill uninstall removing its copy before a failed registry save, and plugin cleanup errors losing the reopen receipt after a successful commit. In particular, C2-02's failed-save path remains fixed; C3-02 occurs after registry commit and disposal and requires different handling.

Reviewer executions passed 196 runtime/identity cases, 83 native compaction/persistence cases, 280 CLI cases including 49 process tests, and 109 compatibility cases. Seven independent/replayed terminal probes and the runtime/extension probes established the closures and the five new findings. Two additional PTY cases deliberately assert the plugin cleanup failure; their passing probe status is not a product acceptance result. The runtime report also retains two initial probe-assertion mistakes and their corrected reruns, without changing the frozen product or overwriting original logs.

All review source trees remained clean and fixed. The complete report was published before any third repair batch began. Final main promotion remains pending and requires the last report Head's actual successful checks.

## Third repair batch

The terminal lane owns T3-01–T3-03 startup and Hook command changes; the extension lane owns C3-01/C3-02 Skill and post-commit plugin lifecycle changes. Their product files are exclusive, and any service receipt shared with the CLI is coordinated before integration. [third-review-fixes.md](../review/third-review-fixes.md) tracks all five boundaries and their required observable outcomes.

Extension commit `5a93672eb05673a01a24370666ff2ef4f22b0d12` was integrated as `6d539ba7c1534152670bdabe448daff5af2f32a3`, with a complete focused regression of **152 passed in 20.33 seconds**. Skill rollback/retry/reinstall and committed plugin update/uninstall cleanup receipts have native and real-process evidence. The latter cases reopen the same ID, retain each old instance's single disposal and continue actual Tool/Hook requests.

Terminal commit `a2a46d0e3071086ccc72fb4275092ceacf61a290` was integrated as `80e2e1a7c4cea241b74662958d7b3807e383ad9b`. Its complete nine-module run passed **293 tests with no failures or skips in 278.23 seconds**, including 56 real HTTP/PTY cases; 25 forkpty deprecation warnings were reported. Four startup rejection cases preserve the prior effective messages and metadata, while started-task failures and explicit default saves retain their intended records. Hook save rejection leaves live behavior unchanged; successful reload/add/remove use native same-ID reassembly, preserve plugin contributions and dispose each old instance once.

The combined product tree is `7ffa15a562b053d20b68ed7374ae84dd97e84c80`. The two author suites are separate focused results and are not added together as a single integrated or full-repository run.

Report-head CI3-01 is tracked separately: job `149025968548` stopped with apt exit 100 because ripgrep could not be located; no Python tests ran in that job. The observed Ubuntu 26.04 update log listed only the Microsoft feed, without establishing a platform-wide cause. The third source-review report and its five-finding count remain unchanged.

CI commit `ea48d83c04a77378235d017553e9f0364f44ba54` supplies a shared official ripgrep 15.1.0 installer with a fixed SHA-256 digest to the three Linux workflow installation points. Isolated download, verification, installation and execution passed without changing the shared environment. Python 3.10.22 using that executable passed 108 ripgrep cases in 8.66 seconds and 12 preflight contract cases in 1.30 seconds. Other workflow fields, platform installers and original preflight/test scripts remain unchanged. Subsequent exact-Head run 48514668050 verified the installer in both Linux terminal jobs and the native preflight, and completed their tests successfully.

All product and CI changes are frozen at `6dc95e1f29de48157ad7d58e3377fc9cea73455a`, full tree `49094b95054d52f0b7f406947e14501f7f53a1bf`, with product tree `7ffa15a562b053d20b68ed7374ae84dd97e84c80`. Python 3.10 compilation succeeded, followed by targeted integrated acceptance of **197 passed with no failures or skips in 70.10 seconds**. A new Git-archive wheel/sdist build, fresh non-editable installation and all 16 repository-external probes passed. All 1,342 package paths and bytes match the Git source, snapshot, both archives and installed package.

The old report run has now finished: native passed 15,939 cases with 486 skips, followed by 243 ACP passes and successful builds; the other three terminal jobs also succeeded. Its Linux 3.10 installation failure leaves the overall run failed. Those results belong to `6b210f0`, not this repair's source. This local batch did not repeat the full native/ACP suites. The published `5d260c9` subsequently completed the unchanged full preflight before the fourth formal review began.

## Fourth complete review

[fourth-review.md](../review/fourth-review.md) consolidates the three completed read-only partitions over the entire original-base diff: **69 unique paths**, assigned as 19 runtime, 15 terminal and 35 compatibility/delivery paths. The set contains 23 product, 19 test, 19 documentation, two README and six delivery/configuration paths; it exactly matches the base-to-Head Git diff. Reviewed Head is `5d260c9b9d453919ebd0e7fc88e55882aae5fc37`, with full tree `a29a8f531ab2cfeb5fa964157cbee86d39ed9005` and product tree `7ffa15a562b053d20b68ed7374ae84dd97e84c80`. No fourth-round product or documentation repair was performed during review.

The verdict is **REQUEST_CHANGES: three P2 findings and one P3 documentation finding**. R4-01 loses initially loaded eager MCP tools after an unrestricted Agent switch; T4-01 drops accepted queued work and pending attachments during a successful same-ID Hook reopen; C4-01 loses the post-commit reopen receipt when a native plugin disposer raises, leaving the current CLI unable to accept more tasks. D4-01 documents the existing ACP partial-restore default incorrectly; it requires a later documentation correction, not a change to native ACP behavior.

Prior findings' original triggers are independently closed, including T3-01–T3-03 and C3-01/C3-02. Their neighboring contracts are kept separate: dynamic MCP management remains correct, plugin Hooks survive reload, and old-directory cleanup errors still return committed receipts. The new findings concern initial MCP registration, frontend pending-state transfer and an earlier native close failure respectively. Explicit native close retry does not repeat disposal; normal CLI exit and resume restore usability after C4-01. Initializer rejection for missing plugin configuration has an offline disable/resume recovery and is not an additional finding.

The exact Head's full gate passed **15,963 native tests with 486 skips and no failures in 928.13 seconds**, then **243 ACP tests in 12.32 seconds**, with locked install, compilation and builds successful. Linux 3.10/3.12 each passed 1,021 terminal tests; macOS passed 1,018 with three inapplicable sandbox cases skipped; Windows passed 990 with 28 POSIX PTY and three shebang cases skipped. The fourth review independently checked all five original logs and all 1,342 current product files against the existing installation manifest, including both archive hashes. This was a verification of the same-product installation evidence, not another build, installation or execution of the 16 installed-package probes.

Review-time runs passed **196 runtime/identity cases in 15.23 seconds**, **83 native persistence/compaction cases in 5.03 seconds**, **293 terminal cases in 389.40 seconds** (56 real HTTP/PTY cases) and **120 compatibility cases in 42.71 seconds**. Ten replay/composition probe processes exited successfully. Separate real-process/native probes establish the new failures and recovery boundaries; their successful assertion status does not close the findings. The two C4 PTY cases were extended with restart recovery and rerun as the same two cases, not counted as four. Initial MCP path and attachment-budget probe errors remain in their original logs; correcting those probe prerequisites did not change frozen product code.

The complete fourth report was published before the fourth repair batch began. Fixed native identity, serializers, entry points and existing session history remain protected; live Office credentials, paid API use, physical desktop control, native executable builds and user-host restart remain outside the evidence gathered here.

## Fourth repair batch

[fourth-review-fixes.md](../review/fourth-review-fixes.md) tracks all four findings. The terminal owner implemented the same-session pending-input handoff and initial MCP snapshot synchronization; the extension owner implemented the ordinary native cleanup error handoff after registry commit. Their source files and guides are exclusive. Current runtime documentation now distinguishes strict constructor/Python restoration from the native ACP and enhanced-terminal partial-restore choices, using the existing zero-provider-request host probe and unchanged assembly code.

Extension commit `792eebd6b071f8ef328d00f318c3a0f55af5362d` was integrated by the root session as `7dc97c6`. Its 40 service and five real-process cases passed on Python 3.12.16, followed by the same 45 cases on Python 3.10.22. An independent replay of the original disposer trigger proves that update/uninstall now return the committed receipt and complete two subsequent tasks in the same process. Native close bookkeeping finishes without repeating disposal, while the host retains writer ownership until normal release. These author results remain separate from the unified acceptance below.

Terminal commit `bf3c175a650115cce792d7c231d2fe3db2fb9d3c` was integrated as `c7c323f78303d7da4b3f83602cc7ab174f135eaa`. Its three disjoint Python 3.12.16 selections passed 61, 33 and 17 cases, or 111 distinct cases; five of those were separately repeated successfully on Python 3.10.22. Real Hook flows preserve FIFO accepted tasks, draft and pending attachments; retry validates current file existence. Real CLI/HTTP/stdio MCP v1/v2 eager, deferred and restricted-to-unrestricted flows preserve valid tools through Agent switches and the following turn. Initial fixture errors and final reruns remain in the evidence manifest, with old review probes unchanged.

The unified source is frozen at `c7c323f78303d7da4b3f83602cc7ab174f135eaa`, full tree `c8bddba5da72257989ddd7454b747b268b436737`, product tree `538286ae5dd7750863265a8ee699372f387cad86`. Python 3.10.22 compilation succeeded, followed by nine-module integrated acceptance of **162 passed with no failures or skips in 111.50 seconds**. A new Git-archive wheel/sdist build and fresh non-editable Python 3.12.16 installation passed; all 78 dependencies are compatible and all 16 repository-external CLI probes exited successfully. Two loopback HTTP/SSE tasks completed, while management commands made zero requests. All 1,342 product files, including 1,009 Skill files and 466 Python files, match the Git source, archive, both packages and installation byte for byte.

The wheel SHA-256 is `6005db7950c0b5b6c35ceb8265a7fa465ac4be87a80b0c2fbc6e44e5792a5084`; the sdist SHA-256 is `9b1a268401c6050a03afcd8062fceb3798653595eaefcf20304543e119723bff`. Fixed identities, five entry points, version 1.0.7, native request body/headers, Office defaults and fresh history after purge remain verified. [acceptance.md](acceptance.md) records artifact sizes and separate canonical/file manifest hashes. The installed probes do not repeat every new source PTY scenario.

The complete batch was published before the CI4-01 correction described below. Its first accurate-Head full native/ACP preflight succeeded, but the terminal matrix did not pass completely. The fifth complete read-only review and final main promotion remain pending; real Office accounts, paid API use, physical desktop operation and user-host restart remain unverified.

## CI4-01: configuration-test npm isolation

[fourth-repair-ci.md](../review/fourth-repair-ci.md) records the complete first gate: **15,999 native passed / 486 skipped / 0 failed in 736.53 seconds**, followed by **243 ACP passed in 8.48 seconds** and successful builds. Linux 3.10/3.12 each passed 1,057 cases, macOS passed 1,054 with three skips, and Windows passed 1,011 with 45 skips and one failure in 326.38 seconds. The single Windows failure was the original `test_real_config_setup_and_doctor_keep_the_selected_file_isolated[False]` doctor subprocess exceeding its unchanged 25-second outer timeout.

Complete targeted read-only diagnosis reproduced the same timeout on Linux using a delayed loopback registry: optional native browser diagnostics can wait 30 seconds inside the 25-second wrapper. The original Windows log has no internal stack or phase timings, so the Windows incident is not definitively attributed to npm, DNS or runner resources. Both original parameter cases passed with local `NPM_CONFIG_OFFLINE=true`, real npx and the original assertions/time limit; the delayed registry saw zero GETs and the local model received one correct request each.

Author commit `b47faa9cd9ccbc7438e097357d1fac6af56a2d1e` was integrated as `3924778bef40101b58fb9e4438ad338587330f1d`, full tree `c43296fcaa20101a8961cbe0033ce03d9c3cc2df`. The only test change copies its subprocess environment and sets `NPM_CONFIG_OFFLINE=true`; production doctor, both timeouts, the shared fixture, workflow and global npm configuration remain unchanged. The same two pytest cases passed on Python 3.12.16 in 17.08 seconds and Python 3.10.22 in 17.39 seconds. These are two unique cases, not four. Actual modified-test probes with delayed registry also passed in 7.539/8.446 seconds, with zero registry GETs, one correct local model request each and no offline key added to the original fixture env.

Root verified the unchanged product tree `538286ae5dd7750863265a8ee699372f387cad86` and build inputs against the `c7c323f` package source. The existing 1,342-file/16-process installation evidence is reused; the local correction did not rebuild, reinstall or repeat the 162-case run. This is a CI acceptance correction, not a fifth-round finding. The subsequently published ba34dd6 Head passed its own complete gate, including Windows, before the fifth review started. The old Windows failure and its uncertain internal cause remain recorded.

## Fifth complete review

[fifth-review.md](../review/fifth-review.md) covers the original `da029d4` base through exact published Head `ba34dd6d535024a968d824299d929485325fd622`: **74 unique paths**, with 19 runtime, 17 terminal and 38 compatibility/delivery paths. All three final reports, findings and evidence manifests were complete before this aggregate was finalized. Runtime and compatibility each approve their partition with no new finding; terminal confirms **two P2 findings**, so the complete verdict is **REQUEST_CHANGES**.

T5-01 is the initial interactive `--attach` list never reaching the pending controller: the first actual request/native adoption omits the selected file, while slash-attach and headless controls work. T5-02 is an OSError from a missing steering reference during an active turn: the UI returns to idle while the native run still executes, `/stop` reports no active run, and the next ordinary input is rejected and lost. Releasing the provider gate lets the original tool complete; it was not cancelled. Defect-probe exit 0 means the failure assertions reproduced, not that the product passed.

R4-01, T4-01, C4-01 and D4-01 are independently closed for their original triggers. Fresh evidence is recorded separately: runtime **10 passed in 44.82 seconds** plus a read-only audit of the same HTTP/stdio/native records; terminal **9 passed in 14.82 seconds** and the original three Hook queue/one attachment probes; compatibility original disposer **2 passed in 21.23 seconds**, error controls **5 passed in 2.14 seconds**, plus a native close/writer probe. Exploratory terminal scripts with wrong waiting premises remain recorded as failures. Historical focused runs and the existing 16 installed probes were not relabeled as fresh runs.

The exact reviewed Head's full CI passed **15,999 native tests with 486 skips in 900.23 seconds**, followed by **243 ACP tests in 12.19 seconds**, and built both distributions. Linux 3.10/3.12 each passed **1,057** tests in **316.88/308.11 seconds**; Windows passed **1,012 with 45 skips in 273.51 seconds**; macOS passed **1,054 with three skips in 378.71 seconds**. The compatibility reviewer verified all five original logs and current product/build-input equality, all 1,342 package manifest entries and existing archive hashes; no new local build/install or 16-probe execution was claimed.

The complete report must be published before either new finding is repaired. Its future publication SHA/CI, fifth repair results and final main promotion remain unclaimed. Real Office accounts, paid providers, production MCP, physical desktop control, native executable packaging and user-host restart/live tasks remain outside the completed evidence.
