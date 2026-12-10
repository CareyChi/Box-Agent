# Terminal extension architecture

## Runtime boundary

The terminal is a host of `AgentSession` and `AgentService`. It consumes native run events, uses `SessionLog` for durable conversation state and calls capability-specific services. Provider clients, fixed prompt templates and `client_info.py` retain their native behavior.

The implementation stays in Python and uses the existing `prompt-toolkit` dependency. It does not start another agent implementation as a backend. Reference repositories set the functional and interaction standard; existing Box-Agent implementations must satisfy that standard or be improved. Their client identities are not injected into Box-Agent requests.

## Service boundaries

| Module | Responsibility |
| --- | --- |
| `cli.py` | Existing entry points, option parsing, setup and session host lifecycle |
| `cli_input.py` | Input editing, completions, history and keyboard interaction |
| `cli_commands.py` | Slash command dispatch and interactive selection |
| `cli_output.py` / `cli_renderer.py` | Human rendering and machine output contracts |
| `agent_profiles.py` | Built-in and custom agent policy, inheritance and effective profile selection |
| `cli_settings.py` | User/project/session/CLI settings precedence and persistence |
| `context_control.py` | Context usage, native compaction and automatic compaction policy |
| `session_control.py` | Session discovery, open, fork, rewind, rename, export and owned-session lifecycle |
| `terminal_auth.py` | Native Office credentials import, refresh, status and logout |
| `terminal_models.py` | Model catalog, real runtime model/effort switching |
| `terminal_mcp.py` | MCP configuration/lifecycle and native computer-use readiness |
| `terminal_extensions.py` | Explicit Skill installation scopes and native Python plugin package lifecycle |

## Protected behavior

- Original client metadata and gateway request construction remain in their existing modules.
- Original fixed prompt text, environment context and original profile initialization are preserved.
- Custom agent guidance is additive and describes working methods, without a replacement provider/client identity.
- `SessionLog` remains the only durable conversation source; metadata accompanies it and does not create a second message database.
- CLI changes do not add a parallel ACP execution loop or duplicate provider policy.
- Existing explicit selections are preserved. The new terminal defaults to the hybrid working strategy, while the original strategy remains selectable and the SDK/ACP contract remains compatible.

## Configuration and switching

Explicit invocation options override restored session choices, which override project settings and then user settings. Built-in defaults apply last. Agent defaults apply as defaults and do not erase explicit invocation choices.

Full permissions must originate in an explicit user choice or a user-level saved default. Repository configuration is not authority to elevate tool access silently. Operating-system permissions and provider account permissions still determine available operations.

First-run provider defaults use `https://xiaohuanxiong.com/api/web/llm/v2`, `openai`, and the locally signed-in Office authentication file. Windows expands `%USERPROFILE%\.office-raccoon\agent\config\auth.json`; other platforms resolve the corresponding home directory. A missing Office login is presented as an authentication state, not replaced with an unrelated provider default. Explicit existing provider configurations take precedence.

Switches occur at a turn boundary. Cancellation must complete before replacing a running session. New models use their native context-window, reasoning and gateway constraints. Incompatible settings return a concrete error instead of displaying a successful switch that has no effect.

## Efficiency

Preserve stable request prefixes and existing deferred tool discovery. Reuse native context-resource deduplication and tool-result storage. Compaction uses existing tool-pair and persistence semantics. Explicit user resource references remain available after compaction; shortening a display does not silently discard the underlying result.

The optional native `required_history_projector` defaults to `None`. The terminal context adapter supplies current Agent/execution policies through this port; normal summaries and deterministic fallback both include them before final budget fitting, plan construction and durable commit. Kernel code does not encode terminal profiles. The SDK/ACP default path omits the port and retains its native behavior. The early-compaction threshold selects when to try compression; the real model/user input budget still determines whether a request fits.

Engineering checks compare observable request contents and task outcomes. They do not add runtime manifest/hash gates to bundled resources.
