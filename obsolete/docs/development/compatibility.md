# Terminal compatibility and provider controls

## Scope and retained contracts

The terminal uses the existing Box-Agent provider clients, session loop, MCP catalog and CUA driver lifecycle. The package identity remains `Box-Agent`, version `1.0.7`. Hosted requests retain native `x-client-name: raccoon`, platform metadata, `X-RACCOON-*` correlation headers, organization selection and bearer-token handling. The three packaged system/analysis/code prompts and the fixed session capability prompts remain byte-for-byte unchanged from `da029d484c86eb83d5af1f55f372170c4fb7df1c`.

Compatibility means preserving these observable contracts. It does not claim that a server cannot distinguish clients from timing, tool availability, user-selected models or other behavior. Model/effort changes use fields already supported by the original provider adapters; no Claude/Codex product identity is substituted into HTTP metadata.

## Default login decision

The user's later instruction makes the existing local Office Raccoon login the first login method and the default for a newly generated configuration:

```yaml
api_base: https://xiaohuanxiong.com/api/web/llm/v2
provider: openai
auth_file: '%USERPROFILE%\.office-raccoon\agent\config\auth.json'
```

Windows expands `%USERPROFILE%`; other platforms use the native home directory and `.office-raccoon/agent/config/auth.json`. The credential resolver also expands explicit environment-variable credential paths. The default points directly to Office's existing file. It does not require a copied token or an API key. Existing user provider configurations are left intact.

First-run model selection reads the current model from the adjacent Office `config.yaml` only when it targets the same endpoint. Otherwise it selects an actual `defaultModel` from a validated native profile for that endpoint, ordered by its creation metadata and registry order. With no local model declaration it leaves the model empty, which retains the original gateway-selected default. No model name or OAuth endpoint is invented.

`auth_status` reports local presence, expiry and refresh capability; it sets `remote_verified: false`. A missing login explains how to sign in to Office or select another provider. Refresh reuses the original authorized `/api/web/auth/v1/refresh` exchange and atomic token-rotation logic. For a shared Office login, this is the same refreshable login state Office uses. Private deployments that delegate refresh to their host report that limitation.

Logout from a shared Office login detaches this CLI, persists an empty CLI-owned credential binding, and preserves the Office login file. It also removes this CLI's imported profile records that bind that shared source. The terminal host closes the current session after authentication changes so an old transport cannot continue using its previous credential file. An existing signed-out CLI configuration is not silently replaced by auto-login on the next launch.

`login(..., office_auth=...)` is the explicit import alternative. It copies supported token/refresh/identity fields into a CLI credential file without modifying the source. When the destination resolves to the source, it uses `terminal-auth.json`. Direct token entry belongs to the interactive CLI's hidden input; service return values never contain token contents.

## State ownership and configuration paths

Credential input paths are resolved at the authentication boundary. An explicit external credential file may be read and refreshed even when `BOX_AGENT_HOME` relocates this CLI. The general `state_path` containment rules still apply to owned memory, sessions, MCP configuration and other state.

The actual configuration priority is an explicit `--config`, then a neighboring `terminal-config.yaml` created for this CLI, then the original default configuration discovery. When `BOX_AGENT_HOME` is itself the Office agent directory, login/import/logout writes an independent terminal configuration instead of overwriting Office's `config.yaml`. `terminal_config_path` implements the shared discovery rule for the terminal host.

CLI-imported model metadata lives in `config/terminal-model-profiles.json`. Imports contain only OpenAI-compatible records from the selected Raccoon endpoint. They replace embedded API keys with the native hosted placeholder, bind the intended shared or copied credential file, and record source path/revision. Deterministic content-derived revision IDs preserve immutable existing records and avoid duplicate revisions on repeated imports. Other-provider credentials are not copied. The default Office registry can also be discovered read-only, so a valid first-run shared login immediately exposes its existing model and effort catalog.

For a shared Office credential binding, the current Office catalog takes precedence over its older terminal-imported snapshots in both the picker and implicit model matching. Creation metadata and registry order select the current revision within a source. Explicit revision pins still resolve their original snapshots. Copied credentials form a separate route, remain separately selectable, and keep their own imported capabilities and credential file. When the native registry and Office registry are the same file, it retains its native role: all valid providers and their original credential bindings remain selectable. Only an additional discovered Office source is filtered and rebound for shared login.

In a shared native/Office directory, a Raccoon profile with a native API key also exposes a read-only `office-shared:<source revision>` view for the Office login. The original revision keeps its native key; the shared view uses the existing Office auth file and hosted placeholder. These are different authentication routes: the native client deliberately bypasses auth-file bearer injection for a non-placeholder key. No source profile is rewritten. The current shared view supersedes stale shared imports, while an explicit old import or independent credential copy remains selectable. The picker marks the actual bound revision once, including a current pinned snapshot that is older than the latest catalog entry.

## Model and effort behavior

`set_model(session, model, profile_revision=...)` changes the stable `SessionBoundLLM` reference only while the session is idle. Existing conversation messages, tool-call correlations and system content remain intact. A known model profile supplies its context/output limits; switching to a different model without a capability declaration reports `context_window: null` instead of inventing one. The summary client retains its previous model so compression after a smaller-window selection can use the previous binding. The context adapter reapplies the user's budget against the newly declared model limit.

A different provider profile creates a native client and registers transport cleanup with the managed session. An implicit switch by model name uses only a profile matching the current credentials. Choosing a different credential profile is explicit. Native model-profile metadata and imported Office metadata are exposed as non-secret option rows; credential values never enter the receipts or session metadata.

`set_model(..., before_bind=callback)` validates the candidate model and native effort choices, then calls the optional synchronous callback with the final receipt before changing the live binding, configuration, budget, or effort. The receipt includes `supported_efforts`, the effective context limit, actual revision and `effort_reset`. The terminal uses this boundary to persist the final settings once; a persistence exception leaves the current model and durable session facts unchanged. The default call remains compatible and does not require a callback.

Compound changes use `await prepare_model_selection(session, model=None, profile_revision=None, effort=None, effort_explicit=False, previous_selection=None)`. The returned `PreparedModelSelection` provides a non-secret `receipt`, a synchronous `commit(before_bind=None)`, and async `aclose()`. Preparation validates the complete native candidate without changing the session; commit uses that candidate without re-reading the catalog. `aclose()` releases only an uncommitted transport created by this selection. Borrowed current transports stay open, and a committed new transport is released by the native session owner. Callers close the prepared object in `finally` after validation or commit.

A revision supplied without a model selects its declared `defaultModel`. Supplying both requires the model to be declared by that revision; unknown revisions fail before a request. Supplying neither preserves the active model, transport and pinned revision while preparing effort. The receipt includes `route_changed`. Startup can pass its inherited `{model, profile_revision}` as `previous_selection`, so an unbound YAML client does not disguise the user's actual change. Unsupported inherited effort resets only when that selection changes; explicit unsupported effort and invalid inherited effort on an unchanged selection are rejected. The synchronous `set_model` and its original callback remain available.

Raccoon effort choices come from the original validated `raccoonThinkingModels` catalog. The exact `off`/`level_1` through `level_5` values available for that model are presented; absent or invalid metadata produces no invented controls. Explicit selections reach the native top-level `raccoon_thinking_level` field through the existing client. Direct-provider effort choices are obtained by constructing the actual native request parameters and deduplicating identical effects. These are adapter-supported parameter choices, not a claim that an uncontacted remote provider accepted them. Remote validation failures remain visible. `default` restores the original thinking flag and clears explicit effort preferences.

## MCP and computer use

MCP add/remove/enable/disable operations update the user source and reconcile the live native catalog. Reconnect uses the original serialized connection lifecycle. Host-managed server definitions retain their ownership. Eager sessions reconcile their tools and restore native fallback tools; deferred sessions keep discovered schemas in the shared catalog for on-demand search instead of expanding every model request. Configured headers, environment credentials and URL credential/query components are excluded or redacted in status receipts.

Terminal MCP and CUA configuration changes use the existing cross-process writer lock around a fresh read, mutation and atomic write. CUA's user MCP disable record uses the same lock as MCP commands. The lock is released before connection, readiness or reconciliation awaits; independent terminals retain each other's changes. The in-process lock still serializes this terminal's native connection lifecycle.

Live tool updates use the Agent profile's complete tool registry before applying its restrictions. Reconnect replaces the hidden and visible instances together. Disabling or removing a server revokes its tools before another Agent can restore them. Native app tools follow the same projection: disable removes their active bindings and enable restores the session-owned tools when allowed. Original discovery and delivered-description requirements remain in effect for both native tool-interface versions.

Computer-use status distinguishes configuration, driver presence and the last actual readiness probe. `probe` checks the driver without starting a daemon. `enable`/`start` perform native readiness and, for the driver interface, establish the real MCP transport. macOS uses the original native app interface and OS permission checks; other platforms use the driver interface when an installed driver supports the platform. Missing drivers, unavailable endpoints, disabled host policy or missing OS permissions remain unavailable. Enabling does not download a driver or grant OS permissions. Disable revokes tools and closes only a daemon owned by this runtime; it does not stop an external host daemon.

An explicit `enabled: false` in the host's `BOX_AGENT_CUA_RUNTIME_CONFIG` takes precedence over terminal enable/start/probe commands. These commands report `host_allowed: false`, preserve the host-disabled runtime and stored preferences, and do not contact or start the driver. The macOS fixture implements the native permission-check command and covers both granted and denied results.

## Continuous integration gate

The `terminal-experience` workflow retains Linux Python 3.10/3.12, macOS and Windows terminal checks with an installed, verified `rg`. Fixed upstream prompt/identity files retain LF checkout attributes; their expected hashes are unchanged. Office discovery fixtures isolate both `HOME` and `USERPROFILE`.

The native job is displayed as `teamwork/local-ci`. It checks out the exact push commit or pull-request head and executes the unchanged `general_review/ci/preflight.sh`: locked dependency synchronization, Python compilation, the native and offline ACP suites, and source/wheel builds. Pushes containing `docs/review/**` or CI-gate changes trigger this workflow, including report-only checkpoints on the feature branch. `PYTEST_ADDOPTS=-ra` preserves skip reasons in both terminal and native logs. The workflow declaration is not evidence of a completed run; an exact-head result is required before merge.

## Development verification

Focused tests exercise first-run shared login, credential-path expansion, existing-provider preservation, explicit imports, Office-home path collisions, shared logout, native mocked refresh, catalog filtering, model binding/effort parameters, idle transitions, and transport cleanup. MCP tests launch a real local stdio fixture server, call its tool, then disable/enable/reconnect/remove it. The CUA integration fixture implements the driver's status/MCP contracts; it proves the control path without claiming access to a physical desktop.

Repair regressions exercise two independent Python processes writing the same MCP file, including a concurrent CUA disable. Managed sessions execute real stdio tools through terminal lifecycle commands while switching between restricted and built-in Agents. Native app fixtures use the original `NativeCuaTool`, discovery and adapter path with a fake driver to prove that disabled tools cannot execute and enabled tools return with current bindings. The v2 checks acknowledge issued search descriptions before testing callable targets, matching the native delivery contract.

The managed-session integration test opens a real `AgentSession` with a durable `SessionLog`, executes a tool, and continues three turns while switching declared models from 128,000/16,000 context/output tokens to 32,000/8,000 and back. The native input limits are 89,600, 19,200 and 89,600; a 40,000-token user budget yields effective limits of 40,000, 19,200 and 40,000 without losing the preference. Four streamed native HTTP requests retain `reasoning_effort: high`, the correct model/output cap, and the original paired tool call/result. Removing the user budget restores the current model's 89,600-token native input limit. This verifies the model-to-context integration without replacing the session or invoking a paid endpoint.

`test_terminal_compatibility.py` pins the original prompt/identity files with test-only SHA-256 snapshots. A mocked HTTP transport compares the original client and terminal-bound client for the full request body, conversation tool-call sequence, original client metadata, organization header, bearer header and session correlation. No paid model endpoint or user credential is used by these tests. Physical macOS/Windows desktop interaction and a real user-account refresh are not claimed as completed by a cloud fixture.

Development and repair tests are separate from formal review. The first complete review was recorded and pushed before the corresponding batch repairs; subsequent complete review records and repair checkpoints follow the same ordering.
