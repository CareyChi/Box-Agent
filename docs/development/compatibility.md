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

## Model and effort behavior

`set_model(session, model, profile_revision=...)` changes the stable `SessionBoundLLM` reference only while the session is idle. Existing conversation messages, tool-call correlations and system content remain intact. A known model profile supplies its context/output limits; switching to a different model without a capability declaration reports `context_window: null` instead of inventing one. The summary client retains its previous model so compression after a smaller-window selection can use the previous binding. The context adapter reapplies the user's budget against the newly declared model limit.

A different provider profile creates a native client and registers transport cleanup with the managed session. An implicit switch by model name uses only a profile matching the current credentials. Choosing a different credential profile is explicit. Native model-profile metadata and imported Office metadata are exposed as non-secret option rows; credential values never enter the receipts or session metadata.

Raccoon effort choices come from the original validated `raccoonThinkingModels` catalog. The exact `off`/`level_1` through `level_5` values available for that model are presented; absent or invalid metadata produces no invented controls. Explicit selections reach the native top-level `raccoon_thinking_level` field through the existing client. Direct-provider effort choices are obtained by constructing the actual native request parameters and deduplicating identical effects. These are adapter-supported parameter choices, not a claim that an uncontacted remote provider accepted them. Remote validation failures remain visible. `default` restores the original thinking flag and clears explicit effort preferences.

## MCP and computer use

MCP add/remove/enable/disable operations update the user source and reconcile the live native catalog. Reconnect uses the original serialized connection lifecycle. Host-managed server definitions retain their ownership. Eager sessions reconcile their tools and restore native fallback tools; deferred sessions keep discovered schemas in the shared catalog for on-demand search instead of expanding every model request. Configured headers, environment credentials and URL credential/query components are excluded or redacted in status receipts.

Computer-use status distinguishes configuration, driver presence and the last actual readiness probe. `probe` checks the driver without starting a daemon. `enable`/`start` perform native readiness and, for the driver interface, establish the real MCP transport. macOS uses the original native app interface and OS permission checks; other platforms use the driver interface when an installed driver supports the platform. Missing drivers, unavailable endpoints, disabled host policy or missing OS permissions remain unavailable. Enabling does not download a driver or grant OS permissions. Disable revokes tools and closes only a daemon owned by this runtime; it does not stop an external host daemon.

## Development verification

Focused tests exercise first-run shared login, credential-path expansion, existing-provider preservation, explicit imports, Office-home path collisions, shared logout, native mocked refresh, catalog filtering, model binding/effort parameters, idle transitions, and transport cleanup. MCP tests launch a real local stdio fixture server, call its tool, then disable/enable/reconnect/remove it. The CUA integration fixture implements the driver's status/MCP contracts; it proves the control path without claiming access to a physical desktop.

The managed-session integration test opens a real `AgentSession` with a durable `SessionLog`, executes a tool, and continues three turns while switching declared models from 128,000/16,000 context/output tokens to 32,000/8,000 and back. The native input limits are 89,600, 19,200 and 89,600; a 40,000-token user budget yields effective limits of 40,000, 19,200 and 40,000 without losing the preference. Four streamed native HTTP requests retain `reasoning_effort: high`, the correct model/output cap, and the original paired tool call/result. Removing the user budget restores the current model's 89,600-token native input limit. This verifies the model-to-context integration without replacing the session or invoking a paid endpoint.

`test_terminal_compatibility.py` pins the original prompt/identity files with test-only SHA-256 snapshots. A mocked HTTP transport compares the original client and terminal-bound client for the full request body, conversation tool-call sequence, original client metadata, organization header, bearer header and session correlation. No paid model endpoint or user credential is used by these tests. Physical macOS/Windows desktop interaction and a real user-account refresh are not claimed as completed by a cloud fixture.

These are development tests. Formal review remains a separate phase after the completed implementation has been committed and pushed, followed by complete review records and batch fixes as required by the user.
