import asyncio
from types import SimpleNamespace

import pytest

from box_agent.tools.tool_rules import matching_tool_rule, parse_tool_rules, tool_is_hidden


def test_parse_multiple_values_and_preserve_specifier():
    rules = parse_tool_rules(["Bash(git log:*) Read(src/**), Edit(a,b.txt)", "Write, Bash(echo (ok))"])
    assert [(rule.text, rule.specifier) for rule in rules] == [
        ("Bash(git log:*)", "git log:*"), ("Read(src/**)", "src/**"),
        ("Edit(a,b.txt)", "a,b.txt"), ("Write", None), ("Bash(echo (ok))", "echo (ok)"),
    ]


@pytest.mark.parametrize("value", [
    "", " , ", "(echo:*)", "Bash(echo:*", "Bash)", "Bash()", "Bash(:*)", "Bash( :*)",
    "Bash(a)Bash(b)", "Grep(foo)", "WebFetch(example.com)", "WebFetch(domain:example.com/path)",
    "mcp__fixture__lookup(foo)",
])
def test_invalid_rules(value):
    with pytest.raises(ValueError):
        parse_tool_rules([value])


@pytest.mark.parametrize(("rule", "names"), [
    ("BaSh", ("bash", "bash_output", "bash_kill")),
    ("Read", ("read_file",)),
    ("Write", ("write_file",)),
    ("EDIT", ("edit_file", "append_file")),
    ("Grep", ("grep",)),
    ("Glob", ("glob",)),
    ("WebSearch", ("web_search",)),
    ("WebFetch", ("web_extract",)),
    ("Task", ("sub_agent",)),
    ("TodoWrite", ("todo_write",)),
    ("bash_output", ("bash_output",)),
    ("Custom", ("Custom",)),
])
def test_whole_tool_names(rule, names):
    parsed, = parse_tool_rules([rule])
    assert parsed.names == names
    assert all(tool_is_hidden(SimpleNamespace(name=name), (parsed,)) for name in names)
    assert not tool_is_hidden(SimpleNamespace(name="custom"), (parsed,))


def test_mcp_names_use_registered_server_and_remote_identity():
    alias = SimpleNamespace(name="mcp__a_b__lookup__0123456789ab", server_name="a.b", remote_name="lookup")
    first_party = SimpleNamespace(name="web_extract", server_name="web", remote_name="extract")
    for rule in ("mcp__a.b", "mcp__a.b__lookup", alias.name):
        assert tool_is_hidden(alias, parse_tool_rules([rule]))
    assert not tool_is_hidden(alias, parse_tool_rules(["mcp__a", "mcp__a.b__other"]))
    assert tool_is_hidden(first_party, parse_tool_rules(["mcp__web__extract"]))


@pytest.mark.parametrize(("rule", "command", "expected"), [
    ("Bash(git log:*)", "git log -n 3", True),
    ("Bash(git log:*)", "git log", True),
    ("Bash(git log:*)", "git logx", False),
    ("Bash(git log)", "git log", True),
    ("Bash(git log)", "git log -n 3", False),
])
def test_bash_matching(tmp_path, rule, command, expected):
    parsed, = parse_tool_rules([rule])
    assert parsed.matches("bash", {"command": command}, tmp_path) is expected
    assert not parsed.matches("bash_output", {"command": command}, tmp_path)


def test_path_glob_uses_workspace_and_normalized_paths(tmp_path):
    read, edit, native = parse_tool_rules(["Read(src/**/*.txt), Edit(src/*)", "write_file(src/*)"])
    path = {"path": str(tmp_path / "src" / "nested" / "test.txt")}
    assert read.matches("read_file", path, tmp_path)
    assert read.matches("read_file", {"path": "src/../src/nested/test.txt"}, tmp_path)
    assert not read.matches("read_file", {"path": "../src/nested/test.txt"}, tmp_path)
    assert edit.matches("edit_file", path, tmp_path)
    assert edit.matches("append_file", path, tmp_path)
    assert native.matches("write_file", path, tmp_path)


def test_web_fetch_uses_hostname_only(tmp_path):
    rule, = parse_tool_rules(["WebFetch(domain:Example.com)"])
    assert rule.matches("web_extract", {"url": "https://EXAMPLE.com:443/file"}, tmp_path)
    for url in ("https://sub.example.com", "https://example.com@other.example", "https://[invalid/"):
        assert not rule.matches("web_extract", {"url": url}, tmp_path)


def test_whole_tool_filter_leaves_specifier_denial_for_invocation(tmp_path):
    bash, output, kill, read = [SimpleNamespace(name=name) for name in (
        "bash", "bash_output", "bash_kill", "read_file",
    )]
    denied = parse_tool_rules(["Bash, Read(private/**)"])
    assert [tool for tool in (bash, output, kill, read) if not tool_is_hidden(tool, denied)] == [read]
    args = {"path": "private/data.txt"}
    assert matching_tool_rule(read, args, tmp_path, denied) == denied[1]


@pytest.mark.asyncio
async def test_rule_approval_stays_in_its_task_and_clears_on_cancellation(tmp_path):
    from box_agent.tools.base import ToolResult
    from box_agent.tools.engine.execution import (
        InvocationToolRules, invocation_tool_rules, invoke_tool_once,
    )
    from box_agent.tools.setup import _RuleAwareBashTool

    approved = asyncio.Event()
    command, risk = "rm fixture.txt", "fixture"
    request = {
        "scope": "safety", "requested_scope": "dangerous_command",
        "command": command, "risk": risk,
    }

    class ApprovalProbe(_RuleAwareBashTool):
        async def invoke(self, arguments):
            if not self._has_safety_approval(command, risk):
                return ToolResult(success=False, permission_request=request)
            approved.set()
            await asyncio.Future()

    tool = ApprovalProbe(workspace_dir=str(tmp_path))
    arguments = {"command": command}

    async def allowed_call():
        token = invocation_tool_rules.set(InvocationToolRules(tmp_path, parse_tool_rules(["Bash"]), ()))
        try:
            await invoke_tool_once(tool, arguments)
        finally:
            invocation_tool_rules.reset(token)
            assert not tool._has_safety_approval(command, risk)

    task = asyncio.create_task(allowed_call())
    try:
        await asyncio.wait_for(approved.wait(), timeout=2)
        assert (await invoke_tool_once(tool, arguments)).permission_request == request
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert (await invoke_tool_once(tool, arguments)).permission_request == request
