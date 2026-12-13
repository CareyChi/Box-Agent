"""Complete shell operands reach the existing path permission gate."""

import os
from pathlib import Path

import pytest

from box_agent.runtime import invoke_tool_with_permissions
from box_agent.tools.bash_tool import BashTool
from box_agent.tools.permissions import extract_absolute_paths, extract_relative_shell_paths
from tests.test_invocation_permission_receipts import ChoiceNegotiator, files


@pytest.mark.parametrize("command,path,write", [
    ("""cat /dev/null "/work/project"' sibling/secret.txt'""", "/work/project sibling/secret.txt", False),
    ("""cat /dev/null /work/"project sibling"/secret.txt""", "/work/project sibling/secret.txt", False),
    ("""prefix=/work/project; cat "$prefix"' sibling/secret.txt'""", "/work/project sibling/secret.txt", False),
    ("""cat /dev/null > "/work/project"' sibling/output.txt'""", "/work/project sibling/output.txt", True),
    ("""cat < "/work/project"' sibling/input.txt'""", "/work/project sibling/input.txt", False),
])
def test_complete_shell_words_keep_path_and_operation(tmp_path, command, path, write):
    paths = extract_relative_shell_paths(command, tmp_path, environment={}, posix=True)
    assert paths[path] is write
    assert "/dev/null" not in paths


def test_distinct_shell_invocations_keep_independent_read_write_roles(tmp_path):
    paths = extract_relative_shell_paths(
        'cat "/work/project sibling/input.txt"; printf done > "/work/project sibling/output.txt"',
        tmp_path, environment={}, posix=True,
    )
    assert paths["/work/project sibling/input.txt"] is False
    assert paths["/work/project sibling/output.txt"] is True


@pytest.mark.parametrize("command", [
    """sed -n '/^pattern\\/text/p' ordinary.txt""",
    """awk '/\\/literal\\/text/ {print $0}' ordinary.txt""",
    """python -c "print('/literal/body/text')" """,
    """python3 -u -B -c "print('/literal/body/text')" """,
    """curl 'https://example.invalid/some/path'""",
    """openssl req -new -subj '/C=XX/CN=fixture.example'""",
    """bash -c '/bin/echo /literal/body/text'""",
    """eval '/bin/echo /literal/body/text'""",
])
def test_language_url_and_shell_program_text_do_not_become_file_operands(tmp_path, command):
    assert extract_relative_shell_paths(command, tmp_path, environment={}, posix=True) == {}


@pytest.mark.parametrize("command", [
    """python -c "print('/literal/body/text')" /work/argument.txt""",
    """python script.py -c /work/argument.txt""",
    """python -m package -c /work/argument.txt""",
])
def test_python_source_recognition_keeps_real_shell_arguments(tmp_path, command):
    assert extract_relative_shell_paths(command, tmp_path, environment={}, posix=True) == {
        "/work/argument.txt": False,
    }


def test_shell_program_real_inner_operand_and_python_inline_fallback_remain_visible(tmp_path):
    paths = extract_relative_shell_paths("bash -c 'cat /work/secret.txt'", tmp_path,
                                         environment={}, posix=True)
    assert paths == {"/work/secret.txt": False}
    assert "/work/secret.txt" in extract_absolute_paths(
        """python -c "open('/work/secret.txt').read()" """, environment={}, posix=True,
    )


@pytest.mark.asyncio
@pytest.mark.skipif(os.name == "nt", reason="This subprocess case uses POSIX adjacent-quote syntax.")
@pytest.mark.parametrize("approve", [False, True])
async def test_real_bash_checks_complete_quoted_sibling_before_execution(files, approve):
    sibling = Path(str(files.workspace) + " sibling")
    sibling.mkdir()
    target = sibling / "secret.txt"
    target.write_text("complete-word-read-evidence", encoding="utf-8")
    command = 'cat /dev/null "' + str(files.workspace) + '"' + "' sibling/secret.txt'"
    tool = BashTool(workspace_dir=str(files.workspace), allow_full_access=False,
                    permission_engine=files.engine, non_interactive=True)
    negotiator = ChoiceNegotiator(files.store, "prompt" if approve else "reject")
    receipts = []
    result, _ = await invoke_tool_with_permissions(tool, {"command": command},
        permission_negotiator=negotiator, on_invoke=lambda: receipts.append(True))
    assert result.success is approve
    assert len(negotiator.requests) == 1
    assert negotiator.requests[0]["path"] == str(target)
    assert negotiator.requests[0]["operation"] == "read"
    assert ("complete-word-read-evidence" in result.content) is approve
    assert receipts == ([True] if approve else [])
    assert not files.store.has_filesystem_dir_grant(target)
