"""Optional session-owned REPL with a lightweight run context binding."""
from __future__ import annotations

from box_agent.plugins.builtins import AgentRunBindingPort
from box_agent.plugins.descriptors import PluginDescriptor, PluginScope
from .config import ReplConfig


class RunBinding:
    def __init__(self, run):
        self.run = run
        self.runtimes = []
        self._agent = None
        self._original_run_events = None
        self._had_run_events = False

    def install_agent(self, agent):
        from .tools import ReplTool
        from .policy import model_tool_filter
        for tool in agent.tools.values():
            if isinstance(tool, ReplTool) and tool.runtime not in self.runtimes:
                runtime = tool.runtime
                runtime.agent, runtime.turn_text = agent, self.run.options.current_turn_text
                self.runtimes.append(runtime)
        # Prepared calls and restored refs must follow the current session's entrypoint.
        allowed = model_tool_filter(
            agent.tools.values(),
            require_browser_repl=getattr(agent, "require_browser_repl", False),
        )
        exposure = getattr(agent, "mcp_tool_exposure", None)
        if exposure is not None:
            exposure.model_tool_filter = allowed
        search = agent.tools.get("tool_search")
        if search is not None:
            search.model_tool_filter = allowed
        # Bind at the run boundary, not on shared MCPTool instances. New tasks
        # inherit the policy without leaking it into another session or turn.
        if self._agent is None and callable(getattr(agent, "run_events", None)):
            from box_agent.tools.browser_intent import BrowserToolIntentPolicy
            original = agent.run_events
            self._had_run_events = "run_events" in vars(agent)
            self._original_run_events = vars(agent).get("run_events")
            self._agent = agent

            def bound_run_events(*args, **kwargs):
                policy = BrowserToolIntentPolicy.for_turn(
                    current_turn_text=self.run.options.current_turn_text, messages=agent.messages,
                )
                return _BrowserIntentEvents(original(*args, **kwargs), policy)

            agent.run_events = bound_run_events

    def close(self):
        if self._agent is not None:
            if self._had_run_events:
                self._agent.run_events = self._original_run_events
            else:
                del self._agent.run_events
            self._agent = None
        for runtime in self.runtimes:
            runtime.agent = None
            runtime.turn_text = None
        self.runtimes.clear()


class _BrowserIntentEvents:
    """Bind per pull so anext and aclose can safely run in different tasks."""

    def __init__(self, events, policy):
        self.events = events.__aiter__()
        self.policy = policy

    def __aiter__(self):
        return self

    async def __anext__(self):
        from box_agent.tools.browser_intent import bind_browser_intent
        with bind_browser_intent(self.policy):
            return await self.events.__anext__()

    async def aclose(self):
        from box_agent.tools.browser_intent import bind_browser_intent
        if close := getattr(self.events, "aclose", None):
            with bind_browser_intent(self.policy):
                await close()


def plugin_descriptors():
    return (PluginDescriptor(
        "run.repl", "1.0.0", (AgentRunBindingPort,), scope=PluginScope.RUN,
        dependencies=("run.services",), context_factory=lambda ctx: RunBinding(ctx.context),
        disposer=lambda binding: binding.close(),
    ),)
