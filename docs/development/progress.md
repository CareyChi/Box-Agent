# Development progress

## Work inventory

| Work | Development | Formal review |
| --- | --- | --- |
| Baselines, architecture and file ownership | Complete | Not started |
| Terminal UI, commands and noninteractive output | Complete; source and installed-process acceptance passed | Not started |
| Agent profiles, settings and permissions | Integrated; terminal acceptance passed | Not started |
| Context controls and durable session operations | Complete; managed-session and lifecycle acceptance passed | Not started |
| Office authentication, models and effort | Integrated; terminal acceptance passed | Not started |
| MCP and computer-use integration | Integrated; terminal acceptance passed | Not started |
| Scoped Skills and plugin package lifecycle | Complete; real CLI/PTY lifecycle acceptance passed | Not started |
| Integrated acceptance and package verification | Final development snapshot verified | Not started |
| First implementation push | Pending | Not started |
| First review report push | Pending | Not started |
| First repair push and subsequent review | Pending | Not started |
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

Runtime services were integrated from local commit `9273df9b6ec01e63ec6a49e25142bc79f3670df0`. Their focused development run passed 188 tests, covering the new services and the native compaction/session contracts they use. Terminal integration and final acceptance remain pending; formal review has not begun.

Compatibility services were integrated from local commit `66824ef`. Their focused development run passed 321 tests, including real stdio MCP fixture connections and native HTTP request comparisons. These results do not represent live account authentication or physical desktop operation.

The first integrated product checkpoint is `50f1fe9565186098c20644b27913d53d34addd77` (`box_agent` tree `0475da586ee286375627affab8b9b4e878584310`). Python 3.10 terminal/service/native compatibility acceptance passed **722 tests in 73.67 seconds**; the separate offline ACP harness passed **243 tests in 13.57 seconds**. Python 3.10 package compilation passed.

Its full native run produced **15,759 passed, 460 skipped and 36 failed in 465.88 seconds**. All 27 original environment failures recurred. Three additional checks concerned the new optional compaction port and were addressed in `d5dbe32`, with explicit default-omission and engine-forwarding contracts. Six presentation stderr/JSON checks failed in the full concurrent run but did not reproduce in the targeted two-module run (**45 passed, 4 skipped**); the final full run must recheck them with additional failure-output capture. They are not silently classified as resolved or ignored.

That checkpoint's wheel and source distribution built from a Git archive and the wheel installed into an independent Python 3.12.16 environment. All 78 runtime dependencies passed the package check. Repository-external import, help, Agent/settings/session commands and a real loopback hosted HTTP/SSE task passed; the installed package retained all five entry points and the fixed identity/prompt snapshots. The wheel SHA-256 is `355ef25ed2d4c30ca5437d59367a8cb6ce777cba06cafe5f010d2efcc3a063ed`. This checkpoint precedes D20's local workflow completion, so it is not represented as the final implementation result.

## Publishing

All remote changes use `CareyChi/Box-Agent`. Implementation and review checkpoints use `feature/claw-experience`; promotion to `main` follows final acceptance. Published commit identifiers and corresponding tested trees will be recorded as each checkpoint completes.

## Final development acceptance

The completed development snapshot is `0b63e2de7315b3d8af2ce13f9db768ff3a204ca0`, with `box_agent` tree `15d30670d32ae75008eb4182b9ba84f21ea526ad`. Subsequent acceptance-document commits do not alter this product tree.

- Standalone full native suite: **15,814 passed, 460 skipped, 27 failed in 450.98 seconds**. The failure-ID set is exactly the unmodified baseline's 27 environment failures, with no additions or removals. The six intermittent presentation JSON failures from the earlier concurrent run did not recur. Additional JSON-error diagnostics were enabled but did not change product behavior.
- Python 3.10 terminal, service and native compatibility suite: **873 passed in 108.61 seconds**. Package compilation also passed on Python 3.10.
- Separate offline ACP harness: **243 passed in 12.83 seconds**.
- The final Git-archive wheel and sdist built successfully; the wheel installed in a fresh non-editable environment. Six repository-external process probes passed, including the real hosted HTTP/SSE request. All 78 installed packages passed dependency checks.
- Seven real POSIX PTY flows cover queued input/cancellation, permission/draft handoff, workspace/resume, PR/issue drafts and plugin/Skill lifecycle. Windows/macOS native terminal verification is assigned to the cross-platform CI matrix after publication.

[acceptance.md](acceptance.md) records the exact commands, artifact hashes, preserved identity checks and live-validation boundary. Formal review has not started; publication of this completed development checkpoint precedes it.
