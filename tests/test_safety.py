"""Test cases for safety utilities."""

import asyncio
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest

from box_agent.tools.safety import (
    TRASH_DIR,
    backup_file,
    detect_dangerous_command,
    detect_invalid_runtime_executable_syntax,
    detect_scope_escape,
    extract_rm_targets,
    is_safe_scratch_cleanup,
    trusted_runtime_executable_references,
    validate_path_in_workspace,
)


# ── detect_dangerous_command ──────────────────────────────────────────


class TestDetectDangerousCommand:
    def test_rm_detected(self):
        assert detect_dangerous_command("rm file.txt", posix=True) is not None
        assert detect_dangerous_command("rm -rf /tmp/test", posix=True) is not None
        assert detect_dangerous_command("echo $(rm file.txt)", posix=True) is not None
        assert detect_dangerous_command("bash -c 'rm file.txt'", posix=True) is not None
        assert detect_dangerous_command(">audit.log rm file.txt", posix=True) is not None
        assert detect_dangerous_command("2>/dev/null rm file.txt", posix=True) is not None

    @pytest.mark.parametrize(
        "command",
        [
            '"$BOX_AGENT_PYTHON:-python3" script.py',
            "$BOX_AGENT_NODE:-node server.js",
        ],
    )
    def test_malformed_runtime_fallback_is_rejected(self, command):
        error = detect_invalid_runtime_executable_syntax(command)

        assert error is not None
        assert "BASH_INVALID_RUNTIME_EXECUTABLE" in error

    @pytest.mark.parametrize(
        "command",
        [
            '"$BOX_AGENT_PYTHON" script.py',
            '"${BOX_AGENT_PYTHON:-python3}" script.py',
            "python3 script.py",
        ],
    )
    def test_valid_runtime_invocations_are_accepted(self, command):
        assert detect_invalid_runtime_executable_syntax(command) is None

    def test_simple_scratch_descendant_cleanup_is_safe(self, tmp_path):
        scratch = tmp_path / "scratch"
        scratch.mkdir()

        assert is_safe_scratch_cleanup(
            'rm -rf "$BOX_AGENT_SCRATCH_DIR/preview_shots"', scratch, posix=True,
        )
        assert is_safe_scratch_cleanup(
            f"rmdir '{(scratch / 'empty-preview').as_posix()}'", scratch, posix=True,
        )

    @pytest.mark.parametrize(
        "command",
        [
            'rm -rf "$BOX_AGENT_SCRATCH_DIR"',
            "rm -rf preview_shots",
            'rm -rf "$BOX_AGENT_SCRATCH_DIR"/*',
            'rm -rf "$BOX_AGENT_SCRATCH_DIR/preview" && echo done',
        ],
    )
    def test_broad_or_ambiguous_scratch_cleanup_is_not_safe(self, tmp_path, command):
        scratch = tmp_path / "scratch"
        scratch.mkdir()

        assert not is_safe_scratch_cleanup(command, scratch, posix=True)

    def test_scratch_cleanup_rejects_symlink_path(self, tmp_path):
        scratch = tmp_path / "scratch"
        outside = tmp_path / "outside"
        scratch.mkdir()
        outside.mkdir()
        link = scratch / "link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (NotImplementedError, OSError) as error:
            pytest.skip(f"symlinks are unavailable in this environment: {error}")

        assert not is_safe_scratch_cleanup(
            'rm -rf "$BOX_AGENT_SCRATCH_DIR/link/child"', scratch, posix=True,
        )

    def test_rmdir_detected(self):
        assert detect_dangerous_command("rmdir empty_dir", posix=True) is not None

    def test_sudo_detected(self):
        assert detect_dangerous_command("sudo apt install foo", posix=True) is not None
        assert detect_dangerous_command("env MODE=test sudo apt install foo", posix=True) is not None
        assert detect_dangerous_command("sudo -u root apt install foo", posix=True) is not None
        assert detect_dangerous_command("sudo -v", posix=True) is not None
        assert detect_dangerous_command("sudo --reset-timestamp", posix=True) is not None

    def test_kill_detected(self):
        assert detect_dangerous_command("kill -9 1234", posix=True) is not None
        assert detect_dangerous_command("killall node", posix=True) is not None
        assert detect_dangerous_command("pkill python", posix=True) is not None

    def test_chmod_chown_detected(self):
        assert detect_dangerous_command("chmod 777 file", posix=True) is not None
        assert detect_dangerous_command("chown root file", posix=True) is not None

    def test_safe_commands(self):
        assert detect_dangerous_command("echo hello", posix=True) is None
        assert detect_dangerous_command("ls -la", posix=True) is None
        assert detect_dangerous_command("cat file.txt", posix=True) is None
        assert detect_dangerous_command("git status", posix=True) is None
        assert detect_dangerous_command("python main.py", posix=True) is None
        assert detect_dangerous_command("python render_pptx.py deck.pptx --format png", posix=True) is None

    @pytest.mark.parametrize(
        "command",
        [
            "python3 -c \"print('wide format report')\"",
            "python3 -c \"dd = 12; print(dd)\"",
            """python3 << 'EOF'\n# Build the wide format report.\ndd = 12\nprint(dd)\nEOF""",
            """python3 << 'EOF'\nfrom collections import defaultdict\nvalues = defaultdict(int)\nEOF""",
        ],
    )
    def test_embedded_python_dangerous_words_are_not_shell_commands(self, command):
        assert detect_dangerous_command(command, posix=True) is None

    def test_dd_detected(self):
        assert detect_dangerous_command("dd if=/dev/zero of=/dev/sda", posix=True) is not None
        assert (
            detect_dangerous_command("echo preparing && dd if=/dev/zero of=/dev/sda", posix=True)
            is not None
        )

    def test_mkfs_detected(self):
        assert detect_dangerous_command("mkfs.ext4 /dev/sda1", posix=True) is not None

    @pytest.mark.parametrize(
        "command",
        [
            "diskutil eraseDisk APFS Empty /dev/disk2",
            "diskutil eraseVolume APFS Empty /dev/disk2s1",
            "diskutil secureErase 0 /dev/disk2",
        ],
    )
    def test_diskutil_erase_detected(self, command):
        assert detect_dangerous_command(command, posix=True) is not None

    @pytest.mark.parametrize("command", [
        'OP=eraseDisk; bash -c "diskutil $OP APFS Scratch disk4"',
        'OP=eraseDisk; bash -c "diskutil ${OP} APFS Scratch disk4"',
        '''OP=eraseDisk; bash -c 'diskutil '"$OP"' APFS Scratch disk4' ''',
        '''OP=list; bash -c 'OP=eraseDisk; diskutil "$OP" APFS Scratch disk4' ''',
        'OP=eraseDisk; env -i OP=list bash -c "diskutil $OP APFS Scratch disk4"',
        'OP=eraseDisk; eval "diskutil $OP APFS Scratch disk4"',
    ])
    def test_nested_shell_parameter_expansion_preserves_dangerous_approval(self, command):
        # Static inspection only: never execute a disk operation in this test.
        assert detect_dangerous_command(command, posix=True) == "diskutil erase: erases disk"

    @pytest.mark.parametrize("command", [
        '''OP=eraseDisk; bash -c 'OP=list; diskutil "$OP"' ''',
        'OP=list; bash -c "OP=eraseDisk; diskutil $OP"',
        "OP=eraseDisk; diskutil '$OP'",
    ])
    def test_nested_shell_uses_the_variable_value_at_the_actual_expansion_stage(self, command):
        assert detect_dangerous_command(command, posix=True) is None

    @pytest.mark.parametrize(
        "command",
        [
            r'"C:\Windows\System32\rm.exe" cache.tmp',
            r'"C:\Windows\System32\format.com" C:',
        ],
    )
    def test_windows_executable_paths_are_detected(self, command):
        assert detect_dangerous_command(command, posix=False) is not None

    def test_depth_limited_nested_shell_danger_fails_closed(self):
        command = "bash -c \"bash -c \\\"bash -c 'rm cache.tmp'\\\"\""

        assert detect_dangerous_command(command, posix=True) is not None

    @pytest.mark.parametrize(
        "command",
        [
            "$(printf r)m cache.tmp",
            "r$(printf m) cache.tmp",
            "$(printf r)$(printf m) cache.tmp",
        ],
    )
    def test_dynamic_executable_construction_requires_approval(self, command):
        assert detect_dangerous_command(command, posix=True) is not None

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")
    @pytest.mark.parametrize(
        "command",
        [
            '"$HOME/.local/bin/douyin-open-cli" video list -h 2>&1',
            '"${HOME}/.local/bin/douyin-open-cli" video list -h 2>&1',
            '$HOME/.local/bin/douyin-open-cli video list -h',
            '${HOME}/.local/bin/douyin-open-cli video list -h',
            '"$HOME"/.local/bin/douyin-open-cli video list -h',
            '"${HOME}"/.local/bin/douyin-open-cli video list -h',
            '"$HOME/Library/Application Support/测试工具" --help',
            'command "$HOME/.local/bin/douyin-open-cli" --help',
            'env MODE=test "$HOME/.local/bin/douyin-open-cli" --help',
            '''bash -c '"$HOME/.local/bin/douyin-open-cli" --help' ''',
            'bash -c "\\\"$HOME/.local/bin/douyin-open-cli\\\" --help"',
            'bash -c "$HOME/.local/bin/douyin-open-cli --help"',
            'TOOL=/bin/echo && "$TOOL" hello && "$HOME/.local/bin/tool" --help',
        ],
    )
    def test_home_executable_path_does_not_require_safety_approval(self, monkeypatch, command):
        monkeypatch.setenv("HOME", "/home/test-user")

        assert detect_dangerous_command(command, posix=True) is None

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")
    def test_quoted_home_executable_path_allows_spaces_in_home(self):
        assert detect_dangerous_command(
            '"$HOME/.local/bin/tool" --help',
            environment={"HOME": "/home/测试 User"},
            posix=True,
        ) is None

    @pytest.mark.parametrize(
        ("command", "home_dir"),
        [
            ('bash -c "$HOME/bin/tool --help"', '/bin/echo ok; rm cache.tmp; #'),
            ('bash -c "\\\"$HOME/bin/tool\\\" --help"', '/tmp/user"; rm cache.tmp; #'),
        ],
    )
    def test_reparsed_home_value_cannot_hide_dangerous_commands(self, command, home_dir):
        # Inspection only: neither the injected program nor rm is executed.
        assert detect_dangerous_command(
            command, environment={"HOME": home_dir},
            posix=True,
        ) == "rm: removes files/directories"

    @pytest.mark.parametrize(
        "command",
        [
            '"$HOME" --help',
            '"${HOME}tool" --help',
            '"${HOME:-/bin}/echo" hello',
            '"${HOME%/*}/echo" hello',
            '"${!HOME}/echo" hello',
            '"$HOME/.local/bin/$TOOL" --help',
            '"$HOME/.local/bin/$(printf tool)" --help',
            '"$HOME/.local/bin/`printf tool`" --help',
            '"$HOME/.local/bin/"* --help',
            'HOME=/bin; "$HOME/echo" hello',
            'HOME=/bin "$HOME/echo" hello',
            'export HOME=/bin; "$HOME/echo" hello',
            'unset HOME; "$HOME/echo" hello',
            'read HOME; "$HOME/echo" hello',
            'printf -v HOME /bin; "$HOME/echo" hello',
            'NAME=HOME; printf -v "$NAME" /bin; "$HOME/echo" hello',
            'source env.sh; "$HOME/echo" hello',
            'eval "true"; "$HOME/echo" hello',
            'IFS=/; $HOME/bin/echo hello',
            'env -u HOME bash -c \'"$HOME/bin/tool"\'',
            'env --unset=HOME bash -c \'"$HOME/bin/tool"\'',
            'env -uHOME bash -c \'"$HOME/bin/tool"\'',
            'env -i bash -c \'"$HOME/bin/tool"\'',
            'env -u HOME sh -c \'$HOME/bin/tool\'',
            'for HOME in /bin; do "$HOME/echo" hi; done',
            'select HOME in /bin; do "$HOME/echo" hi; break; done',
            'for IFS in /; do $HOME/bin/echo hi; done',
            'printf -vHOME /bin; "$HOME/echo" hi',
            'printf -vIFS /; $HOME/bin/echo hi',
            'mapfile HOME <<< /bin; "$HOME/echo" hi',
            'readarray HOME <<< /bin; "$HOME/echo" hi',
            'getopts a HOME -a; "$HOME/echo" hi',
            'declare -n x=HOME; x=/bin; "$HOME/echo" hi',
            '"$HOME/../../bin/tool" --help',
            '"$HOME/ " --help',
            '"$HOME/bin/" --help',
        ],
    )
    def test_dynamic_or_reassigned_home_executable_still_requires_approval(self, monkeypatch, command):
        monkeypatch.setenv("HOME", "/home/test-user")
        assert detect_dangerous_command(command, posix=True) is not None

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")
    @pytest.mark.parametrize(
        "command",
        [
            'env -u OTHER_VAR bash -c \'"$HOME/.local/bin/tool" --help\'',
            'for item in a b; do "$HOME/.local/bin/tool" "$item"; done',
            'printf "%s\\n" ok && "$HOME/.local/bin/tool" --help',
        ],
    )
    def test_benign_env_and_loop_commands_with_home_executable_do_not_prompt(self, monkeypatch, command):
        monkeypatch.setenv("HOME", "/home/test-user")
        assert detect_dangerous_command(command, posix=True) is None

    @pytest.mark.parametrize(
        "environment",
        [{}, {"HOME": "relative"}, {"HOME": "/home/test user"}, {"HOME": "/home/*"}],
    )
    def test_unquoted_home_executable_requires_a_known_single_path(self, environment):
        assert detect_dangerous_command(
            '$HOME/.local/bin/tool --help', environment=environment,
            posix=True,
        ) is not None

    @pytest.mark.parametrize(
        ("command", "reason"),
        [
            pytest.param('"$HOME/bin/rm" cache.tmp', "rm: removes files/directories", marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")),
            pytest.param('"${HOME}/bin/chmod" 777 file', "chmod: changes file permissions", marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")),
            pytest.param('"$HOME/bin/sh" -c "rm cache.tmp"', "rm: removes files/directories", marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")),
            ('"$HOME/bin/env" rm cache.tmp', "rm: removes files/directories"),
            pytest.param('"$HOME/bin/echo" "$(rm cache.tmp)"', "rm: removes files/directories", marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")),
            pytest.param('"$HOME/bin/mv" cache.tmp /dev/null', "mv to /dev/null: destroys file", marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")),
            pytest.param('"$HOME/bin/echo" ok > /etc/example', "write to /etc: modifies system config", marks=pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat the POSIX HOME executable as an absolute path")),
        ],
    )
    def test_home_executable_paths_still_check_dangerous_operations(self, monkeypatch, command, reason):
        monkeypatch.setenv("HOME", "/home/test-user")

        assert detect_dangerous_command(command, posix=True) == reason

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows path handling does not treat POSIX executable paths as absolute paths")
    @pytest.mark.parametrize(
        "command",
        [
            (
                r'cd /private/tmp/browser-screenshot-task && '
                r'CH=~/Library/Caches/ms-playwright/chromium-1234/'
                r'chrome-mac-arm64/Google\ Chrome\ for\ Testing.app/'
                r'Contents/MacOS/Google\ Chrome\ for\ Testing && '
                r'"$CH" --headless=new --disable-gpu --hide-scrollbars '
                r'--force-device-scale-factor=2 --window-size=1200,700 --screenshot=shot.png '
                r'"file://$PWD/input.svg" 2>/dev/null; '
                r'''python3 -c "from PIL import Image;print(Image.open('shot.png').size)"'''
            ),
            'TOOL=/usr/bin/printf && "${TOOL}" hello',
            "TOOL='/opt/browser with spaces/browser' && \"$TOOL\" --version",
            'cd "/tmp/task with spaces" && TOOL="/opt/browser with spaces/browser" '
            '&& "$TOOL" --version',
            'cd "/tmp/截图任务" && TOOL="/Users/用户/浏览器 Chrome" && "$TOOL" --version',
        ],
    )
    def test_literal_executable_path_used_immediately_does_not_require_approval(self, command):
        assert detect_dangerous_command(command, posix=True) is None

    @pytest.mark.parametrize(
        "command",
        [
            'TOOL=/bin/rm && "$TOOL" file',
            'TOOL=/bin/sh && "$TOOL" -c "rm file"',
            'TOOL=/usr/bin/env && "$TOOL" rm file',
            'TOOL=/bin/echo && "$TOOL" ok && rm file',
            'TOOL=/bin/echo && "$TOOL" ok > /etc/unsafe',
            'TOOL=/bin/echo && "$TOOL" ok; OTHER=/bin/rm && "$OTHER" file',
        ],
    )
    def test_literal_executable_path_still_checks_dangerous_operations(self, command):
        assert detect_dangerous_command(command, posix=True) is not None

    @pytest.mark.parametrize(
        "command",
        [
            'TOOL=/bin/rm; true || TOOL=/bin/echo; "$TOOL" file',
            'TOOL=/bin/rm; (TOOL=/bin/echo); "$TOOL" file',
            'TOOL=/bin/echo && TOOL=/bin/rm && "$TOOL" file',
            'TOOL=$(printf /bin/echo) && "$TOOL" file',
            'TOOL="$HOME/tool" && "$TOOL" file',
            'TOOL=/bin/echo && "$TOOL"suffix file',
            'TOOL=/bin/echo && "$OTHER" file',
            'TOOL=relative && "$TOOL" file',
            'TOOL=/bin/echo; "$TOOL" file',
            'TOOL=/bin/echo && $TOOL file',
            'TOOL=/bin/echo && "$TOOL" ok; source env.sh',
            'TOOL=/bin/echo && "$TOOL" "$(rm file)"',
        ],
    )
    def test_ambiguous_dynamic_executable_still_requires_approval(self, command):
        assert detect_dangerous_command(command, posix=True) is not None

    def test_windows_dynamic_executable_still_requires_approval(self):
        assert detect_dangerous_command('TOOL=/bin/echo && "$TOOL" hello', posix=False) is not None

    @pytest.mark.parametrize(
        "name", ["BOX_AGENT_NODE", "HYPERFRAMES_BROWSER_PATH", "BOX_AGENT_DINGTALK_CLI"]
    )
    def test_reassigned_runtime_executable_reference_still_requires_approval(self, name):
        command = f'{name}=/bin/echo && "${name}" hello'

        assert detect_dangerous_command(command, posix=True) is not None

    def test_reassigned_custom_trusted_reference_still_requires_approval(self):
        command = 'TOOL=/bin/echo && "$TOOL" hello'

        assert detect_dangerous_command(
            command, trusted_executable_references={"$TOOL"},
            posix=True,
        ) is not None

    @pytest.mark.parametrize(
        ("name", "reference"),
        [
            ("BOX_AGENT_NODE", "${BOX_AGENT_NODE:-node}"),
            ("BOX_AGENT_NODE", "$BOX_AGENT_NODE"),
            ("BOX_AGENT_PYTHON", "${BOX_AGENT_PYTHON:-python3}"),
            ("BOX_AGENT_NPM", "${BOX_AGENT_NPM:-npm}"),
            ("BOX_AGENT_NPX", "${BOX_AGENT_NPX:-npx}"),
            ("BOX_AGENT_SOFFICE", "$BOX_AGENT_SOFFICE"),
        ],
    )
    def test_injected_runtime_executable_reference_is_trusted(
        self,
        tmp_path,
        name,
        reference,
    ):
        executable = tmp_path / name.lower()
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        trusted = trusted_runtime_executable_references({name: str(executable)})

        assert detect_dangerous_command(
            f"{reference} scripts/validate.js",
            trusted_executable_references=trusted,
            posix=True,
        ) is None

    @pytest.mark.parametrize(
        ("environment", "reference"),
        [
            ({}, "${BOX_AGENT_NODE:-node}"),
            ({"BOX_AGENT_NODE": "node"}, "${BOX_AGENT_NODE:-node}"),
            ({"BOX_AGENT_SOFFICE": "soffice"}, "$BOX_AGENT_SOFFICE"),
        ],
    )
    def test_unverified_runtime_executable_reference_requires_approval(
        self,
        environment,
        reference,
    ):
        trusted = trusted_runtime_executable_references(environment)

        assert detect_dangerous_command(
            f"{reference} scripts/validate.js",
            trusted_executable_references=trusted,
            posix=True,
        ) is not None

    def test_runtime_reference_with_untrusted_fallback_requires_approval(self, tmp_path):
        executable = tmp_path / "node"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        trusted = trusted_runtime_executable_references(
            {"BOX_AGENT_NODE": str(executable)}
        )

        assert detect_dangerous_command(
            "${BOX_AGENT_NODE:-rm} cache.tmp",
            trusted_executable_references=trusted,
            posix=True,
        ) is not None
        assert detect_dangerous_command(
            "$BOX_AGENT_UNKNOWN scripts/validate.js",
            trusted_executable_references=trusted,
            posix=True,
        ) is not None

    @pytest.mark.parametrize(
        "command",
        [
            "BOX_AGENT_NODE=rm; $BOX_AGENT_NODE cache.tmp",
            "BOX_AGENT_NODE=rm; ${BOX_AGENT_NODE:-node} cache.tmp",
            'BOX_AGENT_NODE=rm && "${BOX_AGENT_NODE:-node}" cache.tmp',
            'OTHER=ok BOX_AGENT_NODE=rm && "${BOX_AGENT_NODE:-node}" cache.tmp',
            'BOX_AGENT_NODE=rm; true || BOX_AGENT_NODE=echo; "${BOX_AGENT_NODE:-node}" cache.tmp',
            'BOX_AGENT_NODE[0]=rm; "${BOX_AGENT_NODE:-node}" cache.tmp',
            'BOX_AGENT_NODE+=rm; "${BOX_AGENT_NODE:-node}" cache.tmp',
            '((BOX_AGENT_NODE=123)); "${BOX_AGENT_NODE:-node}" cache.tmp',
            'OTHER=$((BOX_AGENT_NODE=123)); "${BOX_AGENT_NODE:-node}" cache.tmp',
            '((BOX_AGENT_NODE++)); "${BOX_AGENT_NODE:-node}" cache.tmp',
            '((BOX_AGENT_NODE<<=1)); "${BOX_AGENT_NODE:-node}" cache.tmp',
            'NAME=BOX_AGENT_NODE; printf -v "$NAME" rm; "${BOX_AGENT_NODE:-node}" cache.tmp',
            'NAME=BOX_AGENT_NODE; unset "$NAME"; "${BOX_AGENT_NODE:-node}" cache.tmp',
            'NAME=BOX_AGENT_NODE; read "$NAME"; "${BOX_AGENT_NODE:-node}" cache.tmp',
            "export BOX_AGENT_NODE=rm; ${BOX_AGENT_NODE:-node} cache.tmp",
            "BOX_AGENT_NODE=$(printf rm); ${BOX_AGENT_NODE} cache.tmp",
            "printf -v BOX_AGENT_NODE rm; $BOX_AGENT_NODE cache.tmp",
            "source runtime-env.sh; $BOX_AGENT_NODE cache.tmp",
        ],
    )
    def test_runtime_reference_reassignment_requires_approval(self, tmp_path, command):
        executable = tmp_path / "node"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        trusted = trusted_runtime_executable_references(
            {"BOX_AGENT_NODE": str(executable)}
        )

        assert detect_dangerous_command(
            command,
            trusted_executable_references=trusted,
            posix=True,
        ) is not None

    def test_unrelated_assignment_does_not_revoke_trusted_runtime_reference(self, tmp_path):
        executable = tmp_path / "node"
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o755)
        trusted = trusted_runtime_executable_references({"BOX_AGENT_NODE": str(executable)})

        assert detect_dangerous_command(
            'OTHER=ok && "${BOX_AGENT_NODE:-node}" script.js',
            trusted_executable_references=trusted,
            posix=True,
        ) is None
        for expression in ("2+3", "2==3", "2>=3", "2!=3", "2<=3"):
            assert detect_dangerous_command(
                f'OTHER=$(({expression})) && "${{BOX_AGENT_NODE:-node}}" script.js',
                trusted_executable_references=trusted,
                posix=True,
            ) is None

    @pytest.mark.parametrize(
        "command",
        [
            'cmd=rm; "$cmd" cache.tmp',
            "cmd=rm; ${cmd} cache.tmp",
            "ref=cmd; cmd=rm; ${!ref} cache.tmp",
            "payload='rm cache.tmp'; bash -c \"$payload\"",
        ],
    )
    def test_parameter_expansion_executable_requires_approval(self, command):
        assert detect_dangerous_command(command, posix=True) is not None

    @pytest.mark.parametrize(
        "command",
        [
            "bash --norc -c 'rm cache.tmp'",
            "bash --rcfile /dev/null -c 'rm cache.tmp'",
            "eval 'rm cache.tmp'",
            "printf 'cache.tmp\\n' | xargs rm",
            "timeout 5 rm cache.tmp",
            "nice -n 5 rm cache.tmp",
            "ionice -c 3 rm cache.tmp",
            "setsid rm cache.tmp",
            "chroot /tmp rm cache.tmp",
            "busybox rm cache.tmp",
            "/usr/bin/env MODE=test /bin/rm cache.tmp",
            "env -S 'rm cache.tmp'",
            "env --split-string='rm cache.tmp'",
            "/usr/bin/timeout 5 /bin/rm cache.tmp",
            "find . -name '*.tmp' -exec rm {} +",
        ],
    )
    def test_dispatched_dangerous_commands_require_approval(self, command):
        assert detect_dangerous_command(command, posix=True) is not None

    def test_trusted_dws_executable_reference_is_not_generic_danger(self):
        assert (
            detect_dangerous_command(
                "$BOX_AGENT_DINGTALK_CLI doc read --node doc_1",
                posix=True,
            )
            is None
        )

    def test_shell_groups_do_not_hide_dangerous_commands(self):
        assert detect_dangerous_command("(rm first.tmp)", posix=True) is not None
        assert detect_dangerous_command("{ rm second.tmp; }", posix=True) is not None

    def test_fake_heredoc_markers_do_not_hide_later_dangerous_commands(self):
        quoted = "python3 -c \"print('<<EOF')\"\nrm quoted.tmp"
        commented = "echo ok # <<EOF\nrm commented.tmp"
        multiline = 'python3 -c "x=1\nprint(x << 2)\n"\nrm live.tmp'

        assert detect_dangerous_command(quoted, posix=True) is not None
        assert detect_dangerous_command(commented, posix=True) is not None
        assert detect_dangerous_command(multiline, posix=True) is not None

    def test_shell_arithmetic_names_are_not_executables(self):
        assert detect_dangerous_command("echo $((dd + 1))", posix=True) is None
        assert detect_dangerous_command("(( dd = 1 ))", posix=True) is None
        assert detect_dangerous_command("echo $((value << 1))", posix=True) is None
        assert detect_dangerous_command("echo $(( $(rm cache.tmp) + 1 ))", posix=True) is not None

    def test_malformed_dangerous_command_fails_closed(self):
        assert detect_dangerous_command("rm 'unterminated", posix=True) is not None

    def test_shutdown_reboot_detected(self):
        assert detect_dangerous_command("shutdown -h now", posix=True) is not None
        assert detect_dangerous_command("reboot", posix=True) is not None

    def test_redirect_to_dev_null_allowed(self):
        assert detect_dangerous_command("cat file > /dev/null", posix=True) is None
        assert detect_dangerous_command("qlmanage -h >/dev/null 2>&1", posix=True) is None

    def test_only_real_redirects_to_etc_are_dangerous(self):
        assert detect_dangerous_command("echo value > /etc/example", posix=True) is not None
        assert detect_dangerous_command("echo '> /etc/example'", posix=True) is None
        assert (
            detect_dangerous_command("python3 -c \"print('> /etc/example')\"", posix=True)
            is None
        )

    def test_mv_to_dev_null(self):
        assert detect_dangerous_command("mv important.txt /dev/null", posix=True) is not None


# ── detect_scope_escape ───────────────────────────────────────────────


class TestDetectScopeEscape:
    def test_cd_absolute_path(self):
        assert detect_scope_escape("cd /etc", posix=True) is not None
        assert detect_scope_escape("cd /tmp/somewhere", posix=True) is not None

    def test_cd_home(self):
        assert detect_scope_escape("cd ~", posix=True) is not None

    def test_read_absolute_path(self):
        assert detect_scope_escape("cat /etc/passwd", posix=True) is not None
        assert detect_scope_escape("head /var/log/syslog", posix=True) is not None

    def test_redirect_to_absolute(self):
        assert detect_scope_escape("> /tmp/output.txt", posix=True) is not None

    def test_stderr_redirect_to_dev_null_allowed(self):
        """2>/dev/null should NOT trigger scope escape."""
        assert detect_scope_escape("node --version 2>/dev/null", posix=True) is None
        assert detect_scope_escape("cmd 2>/dev/null || echo fallback", posix=True) is None
        assert detect_scope_escape("cmd 2> /dev/null", posix=True) is None

    def test_dev_special_files_allowed(self):
        """/dev/stdin, /dev/stdout, /dev/stderr should NOT trigger scope escape."""
        assert detect_scope_escape("echo test > /dev/stderr", posix=True) is None

    def test_unbounded_dev_sources_blocked(self):
        """/dev/zero, /dev/random, /dev/urandom are unbounded sources — must be blocked."""
        assert detect_scope_escape("cat /dev/urandom | head -c 32", posix=True) is not None
        assert detect_scope_escape("cat /dev/zero | head -c 1024 > local.bin", posix=True) is not None

    def test_url_with_dev_null_redirect_allowed(self):
        """URLs + 2>/dev/null should NOT trigger scope escape."""
        assert detect_scope_escape("curl https://example.com/api 2>/dev/null", posix=True) is None
        assert detect_scope_escape("wget http://server.io/file.tar.gz 2>/dev/null", posix=True) is None
        assert detect_scope_escape("curl https://example.com 2>/dev/null || echo fail", posix=True) is None

    def test_redirect_to_real_absolute_path_still_blocked(self):
        """Redirects to real absolute paths should still be caught."""
        assert detect_scope_escape("> /tmp/output.txt", posix=True) is not None
        assert detect_scope_escape("echo data > /var/log/app.log", posix=True) is not None

    def test_mixed_dev_and_outside_path_blocked(self):
        """Commands mixing /dev/ allowlisted path with an outside path must be caught."""
        assert detect_scope_escape("cat /dev/null /etc/passwd", posix=True) is not None
        assert detect_scope_escape("echo x >/dev/null >/tmp/outside", posix=True) is not None

    def test_mixed_workspace_and_outside_path_blocked(self):
        """Workspace path + outside path in the same command must be caught."""
        assert detect_scope_escape("cat /ws/file /etc/passwd", workspace_dir="/ws", posix=True) is not None

    def test_all_paths_in_workspace_allowed(self):
        """Multiple paths all inside workspace should be allowed."""
        assert detect_scope_escape("cat /ws/a /ws/b", workspace_dir="/ws", posix=True) is None

    def test_safe_commands(self):
        assert detect_scope_escape("ls -la", posix=True) is None
        assert detect_scope_escape("cat local_file.txt", posix=True) is None
        assert detect_scope_escape("cd subdir", posix=True) is None
        assert detect_scope_escape("echo hello > output.txt", posix=True) is None

    def test_perl_substitution_with_html_close_tag_not_blocked(self):
        """`perl -0pi -e 's/<\\/h1>/<h1>…/' file.html` must not be flagged as
        "redirect to absolute path" because of the `>/` inside the regex body."""
        cmd = (
            r"""perl -0pi -e 's/<h1>old<\/h1>/<h1>new<\/h1>/; """
            r"""s/\.foo\{w:600px\}/.foo{w:540px}/g' output/page.html"""
        )
        assert detect_scope_escape(cmd, posix=True) is None

    def test_sed_substitution_with_absolute_path_in_body_not_blocked(self):
        """`sed 's|/old/path|/new/path|g' file` substitution body is stripped
        before scanning, so the workspace-relative target file is fine."""
        assert (
            detect_scope_escape("sed -i 's|/old/path|/new/path|g' file.txt", posix=True) is None
        )

    def test_long_backslash_run_in_sed_body_stays_linear(self):
        """A numeric flag fails the trailing lookahead; the body must not
        backtrack exponentially over long backslash runs."""
        import time

        cmd = "sed 's/" + "\\" * 34 + "a/b/2' /tmp/in.txt"
        started = time.perf_counter()
        detect_scope_escape(cmd, posix=True)
        assert time.perf_counter() - started < 0.5

    def test_path_with_s_directory_is_not_stripped_as_sed(self, tmp_path):
        """A `/s/` directory segment is part of the path, not a sed expression:
        an outside path containing it must still be caught, and the same path
        inside the workspace must stay allowed."""
        assert detect_scope_escape("cat /etc/s/a/b/c", posix=True) is not None
        workspace = tmp_path / "s" / "3187" / "scratchpad" / "ppt_ws"
        workspace.mkdir(parents=True)
        cmd = f'python3 build.py "{workspace}/deck" && cd {workspace}'
        assert detect_scope_escape(cmd, str(workspace), posix=True) is None

    @pytest.mark.parametrize("quote", ['"', "'"])
    def test_quoted_mixed_separator_path_keeps_workspace_boundary(self, tmp_path, quote):
        workspace = tmp_path / "workspace"
        outside = tmp_path / "workspace-sibling"
        workspace.mkdir()
        outside.mkdir()
        (tmp_path / "workspace sibling").mkdir()
        assert detect_scope_escape(
            f"cd {workspace} && python build.py {quote}{workspace}/output/deck{quote}",
            str(workspace),
            posix=True,
        ) is None
        assert detect_scope_escape(
            f"cd {workspace} && python build.py {quote}{outside}/output/deck{quote}",
            str(workspace),
            posix=True,
        ) is not None
        assert detect_scope_escape(
            f"cd {workspace} && python build.py {quote}{tmp_path}/workspace sibling{quote}",
            str(workspace),
            posix=True,
        ) is not None

    @pytest.mark.parametrize("substitution", ["$(cat /etc/passwd)", "`cat /etc/passwd`"])
    def test_quoted_command_substitution_cannot_hide_outside_path(self, tmp_path, substitution):
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        # 去掉 Windows 盘符，让命令走 POSIX 绝对路径扫描。
        root = workspace.as_posix().removeprefix(workspace.drive)
        cmd = f'cat /dev/null "{root}/{substitution}"'
        assert detect_scope_escape(cmd, str(workspace), posix=True) is not None

    def test_concurrent_repeated_scope_checks_keep_workspace_boundaries(self, tmp_path):
        workspace = tmp_path / "workspace"
        outside = tmp_path / "outside"
        workspace.mkdir()
        outside.mkdir()
        command = f'cd {workspace} && python build.py "{workspace}/output/deck"'
        workspaces = [str(workspace), str(outside)] * 2
        check = partial(detect_scope_escape, posix=True)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(check, [command] * len(workspaces), workspaces))
        assert [reason is None for reason in results] == [True, False, True, False]

    def test_real_redirect_after_perl_subst_still_blocked(self):
        """The strip removes the substitution body, but a real `> /abs/path`
        elsewhere in the command must still be caught."""
        cmd = r"perl -pe 's/a/b/g' file.txt > /tmp/out.txt"
        assert detect_scope_escape(cmd, posix=True) is not None

    def test_cp_with_only_relative_paths_not_blocked(self):
        """`cp slides/a.png output/rendered/` is all relative — the `.*/` form
        of the old regex falsely flagged it. The narrow form must let it pass."""
        assert detect_scope_escape("cp slides/slide-*.png output/rendered/", posix=True) is None
        assert detect_scope_escape("cp slides/slide-*.png output/rendered/ && ls output/rendered", posix=True) is None
        assert detect_scope_escape("mv a/b.txt c/d.txt", posix=True) is None
        assert detect_scope_escape("ln -s src/foo bar/baz", posix=True) is None

    def test_cp_with_absolute_source_still_blocked(self):
        """`cp /etc/passwd .` (absolute source) is still flagged."""
        assert detect_scope_escape("cp /etc/passwd local.txt", posix=True) is not None
        assert detect_scope_escape("mv /var/log/app.log archive/", posix=True) is not None

    def test_windows_drive_cd_blocked(self):
        """`cd C:\\Users\\...` on Windows must be caught (regression for
        Windows drive-letter blind spot — models used to bypass workspace
        controls by switching to Windows path style)."""
        assert detect_scope_escape(r"cd C:\Users\me", posix=False) is not None
        assert detect_scope_escape("cd D:/projects", posix=False) is not None

    def test_windows_drive_read_blocked(self):
        """`cat/type/Get-Content D:\\secrets\\key.txt` on Windows must be caught."""
        assert detect_scope_escape(r"cat D:\secrets\key.txt", posix=False) is not None
        assert detect_scope_escape(r"type C:\Windows\System32\config", posix=False) is not None
        assert detect_scope_escape(r"Get-Content D:\logs\app.log", posix=False) is not None
        assert detect_scope_escape(r"gc D:\logs\app.log", posix=False) is not None

    def test_windows_drive_write_blocked(self):
        """`cp/mv/copy D:\\... ...` and `>` to drive path must be caught."""
        assert detect_scope_escape(r"cp D:\src\a.txt B:\dst\b.txt", posix=False) is not None
        assert detect_scope_escape(r"echo x > D:\out.txt", posix=False) is not None
        assert detect_scope_escape(r"copy D:\a.txt D:\b.txt", posix=False) is not None

    def test_windows_drive_inside_workspace_allowed(self):
        """Drive path inside the workspace on Windows must pass — the whole
        point of Bug B's fix is not to over-block."""
        import platform
        if platform.system() != "Windows":
            pytest.skip("Windows-specific path semantics")
        assert detect_scope_escape(r"cat D:\ws\file.txt", workspace_dir=r"D:\ws", posix=False) is None
        assert detect_scope_escape(r"cd D:\ws\sub", workspace_dir=r"D:\ws", posix=False) is None

    @pytest.mark.parametrize(
        "command",
        [
            '"${HOME}/.local/bin/tool" --help',
            '${HOME}/.local/bin/tool --help',
            '"${HOME}"/.local/bin/tool --help',
            '"$HOME"/.local/bin/tool --help',
        ],
    )
    def test_braced_and_split_quoted_home_variants_detected_outside_workspace(self, tmp_path, command):
        home = tmp_path / "home"
        workspace = tmp_path / "workspace"
        home.mkdir()
        workspace.mkdir()

        assert detect_scope_escape(
            command, workspace_dir=str(workspace), environment={"HOME": str(home)},
            posix=True,
        ) is not None


# ── validate_path_in_workspace ────────────────────────────────────────


class TestValidatePathInWorkspace:
    def test_path_inside_workspace(self, tmp_path):
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        file_path = workspace / "test.txt"
        assert validate_path_in_workspace(file_path, workspace) is None

    def test_path_outside_workspace(self, tmp_path):
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        file_path = tmp_path / "outside.txt"
        error = validate_path_in_workspace(file_path, workspace)
        assert error is not None
        assert "outside the workspace" in error

    def test_path_traversal_blocked(self, tmp_path):
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        file_path = workspace / ".." / "outside.txt"
        error = validate_path_in_workspace(file_path, workspace)
        assert error is not None
        assert "outside the workspace" in error

    def test_workspace_root_allowed(self, tmp_path):
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        # Accessing workspace root itself is OK
        assert validate_path_in_workspace(workspace, workspace) is None

    def test_windows_deep_path_inside_workspace_allowed(self, tmp_path):
        """Regression for Bug A: `startswith(ws + "/")` never matched on
        Windows because the separator is `\\`, so workspace-internal files
        were all denied. `Path.relative_to` fixes it cross-platform."""
        workspace = tmp_path / "ws"
        (workspace / "sub").mkdir(parents=True)
        deep_file = workspace / "sub" / "nested.txt"
        assert validate_path_in_workspace(deep_file, workspace) is None

    def test_sibling_prefix_not_confused_with_workspace(self, tmp_path):
        """`/x/Downloads` must NOT match workspace root `/x/Download` — the
        old `startswith(root + "/")` fell for this on POSIX; the new
        `relative_to` check is component-wise and immune."""
        workspace = tmp_path / "Download"
        workspace.mkdir()
        sibling = tmp_path / "Downloads" / "file.txt"
        sibling.parent.mkdir()
        sibling.write_text("x")
        error = validate_path_in_workspace(sibling, workspace)
        assert error is not None
        assert "outside the workspace" in error


# ── backup_file ───────────────────────────────────────────────────────


class TestBackupFile:
    @pytest.fixture(autouse=True)
    def isolated_trash(self, tmp_path, monkeypatch):
        monkeypatch.setattr("box_agent.tools.safety.TRASH_DIR", tmp_path / "trash")

    def test_backup_existing_file(self, tmp_path):
        test_file = tmp_path / "test.txt"
        test_file.write_text("original content")

        backup_path = backup_file(test_file)
        assert backup_path is not None
        assert backup_path.exists()
        assert backup_path.read_text() == "original content"
        assert backup_path.is_relative_to(tmp_path / "trash")
        assert backup_path != test_file
        assert test_file.read_text() == "original content"

    def test_backup_nonexistent_file(self, tmp_path):
        test_file = tmp_path / "nonexistent.txt"
        result = backup_file(test_file)
        assert result is None

    def test_same_named_files_keep_distinct_backups_at_same_timestamp(self, tmp_path, monkeypatch):
        from datetime import datetime
        from types import SimpleNamespace

        monkeypatch.setattr("box_agent.tools.safety.datetime", SimpleNamespace(
            now=lambda: datetime(2026, 1, 1),
        ))
        backups = []
        for name in ("first", "second"):
            source = tmp_path / name / "report.txt"
            source.parent.mkdir()
            source.write_text(name)
            saved = backup_file(source)
            assert saved is not None and saved.is_relative_to(tmp_path / "trash")
            backups.append(saved)
        assert backups[0] != backups[1]
        assert [path.read_text() for path in backups] == ["first", "second"]

    def test_backup_directory_returns_none(self, tmp_path):
        test_dir = tmp_path / "somedir"
        test_dir.mkdir()
        result = backup_file(test_dir)
        assert result is None


# ── extract_rm_targets ────────────────────────────────────────────────


class TestExtractRmTargets:
    def test_simple_rm(self):
        targets = extract_rm_targets("rm file.txt", "/workspace", posix=True)
        assert len(targets) == 1
        assert targets[0].name == "file.txt"

    def test_rm_with_flags(self):
        targets = extract_rm_targets("rm -rf dir1 dir2", "/workspace", posix=True)
        assert len(targets) == 2

    def test_rm_absolute_path(self):
        targets = extract_rm_targets("rm /tmp/test.txt", posix=True)
        assert len(targets) == 1
        # On macOS /tmp resolves to /private/tmp
        assert targets[0].name == "test.txt"
        assert targets[0].is_absolute()

    def test_no_rm_command(self):
        targets = extract_rm_targets("echo hello", "/workspace", posix=True)
        assert len(targets) == 0

    def test_chained_rm(self):
        targets = extract_rm_targets("echo hello && rm file.txt", "/workspace", posix=True)
        assert len(targets) == 1

    def test_rmdir(self):
        targets = extract_rm_targets("rmdir empty_dir", "/workspace", posix=True)
        assert len(targets) == 1


# ── BashTool safety integration ───────────────────────────────────────


class TestBashToolSafety:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("is_windows", "bundled_bash", "expected_posix"),
        [(True, "bash.exe", True), (True, None, False), (False, None, True)],
        ids=["bundled-bash", "powershell", "unix-bash"],
    )
    async def test_command_guards_use_execution_shell(
        self, tmp_path, monkeypatch, is_windows, bundled_bash, expected_posix,
    ):
        from box_agent.tools import bash_tool

        tool = bash_tool.BashTool(workspace_dir=str(tmp_path), allow_full_access=False)
        monkeypatch.setattr(tool, "is_windows", is_windows)
        monkeypatch.setattr(tool, "_bundled_win_bash", bundled_bash)
        with (
            patch.object(bash_tool, "builtin_skill_command_write_error", return_value=None) as skill_guard,
            patch.object(bash_tool, "_detect_dingtalk_workspace_violation", return_value=None) as dingtalk_guard,
            patch.object(bash_tool, "detect_scope_escape", return_value="outside workspace") as scope_guard,
            patch.object(tool, "_create_subprocess") as spawn,
        ):
            result = await tool.execute(command="echo safe")

        assert not result.success
        for guard in (skill_guard, dingtalk_guard, scope_guard):
            guard.assert_called_once()
            assert guard.call_args.kwargs["posix"] is expected_posix
        spawn.assert_not_called()

    @pytest.mark.asyncio
    async def test_dangerous_command_blocked_non_interactive(self):
        from box_agent.tools.bash_tool import BashTool

        tool = BashTool(non_interactive=True)
        result = await tool.execute(command="rm test.txt")
        assert not result.success
        assert "requires approval" in result.error
        assert result.permission_request is not None
        assert result.permission_request["scope"] == "safety"
        assert result.permission_request["requested_scope"] == "dangerous_command"
        assert result.permission_request["persistent_supported"] is False
        assert result.permission_request["command"] == "rm test.txt"

    @pytest.mark.asyncio
    async def test_scope_escape_blocked(self):
        from box_agent.tools.bash_tool import BashTool

        tool = BashTool(workspace_dir="/tmp/test_workspace", allow_full_access=False)
        result = await tool.execute(command="cd /etc && ls")
        assert not result.success
        assert "blocked" in result.error.lower()

    @pytest.mark.asyncio
    async def test_safe_command_allowed(self):
        from box_agent.tools.bash_tool import BashTool

        tool = BashTool(allow_full_access=False, non_interactive=True)
        result = await tool.execute(command="echo hello")
        assert result.success
        assert "hello" in result.stdout


# ── File tools safety integration ─────────────────────────────────────


class TestFileToolsSafety:
    @pytest.mark.asyncio
    async def test_read_outside_workspace_blocked(self, tmp_path):
        from box_agent.tools.file_tools import ReadTool

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        tool = ReadTool(workspace_dir=str(workspace), allow_full_access=False)

        outside_file = tmp_path / "secret.txt"
        outside_file.write_text("secret")

        result = await tool.execute(path=str(outside_file))
        assert not result.success
        assert "outside the workspace" in result.error

    @pytest.mark.asyncio
    async def test_read_inside_workspace_allowed(self, tmp_path):
        from box_agent.tools.file_tools import ReadTool

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / "test.txt").write_text("hello")
        tool = ReadTool(workspace_dir=str(workspace), allow_full_access=False)

        result = await tool.execute(path=str(workspace / "test.txt"))
        assert result.success

    @pytest.mark.asyncio
    async def test_write_creates_backup(self, tmp_path):
        from box_agent.tools.file_tools import WriteTool

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        test_file = workspace / "test.txt"
        test_file.write_text("original")

        tool = WriteTool(workspace_dir=str(workspace))
        await tool.execute(path=str(test_file), content="new content")

        # File should be updated
        assert test_file.read_text() == "new content"

    @pytest.mark.asyncio
    async def test_edit_creates_backup(self, tmp_path):
        from box_agent.tools.file_tools import EditTool

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        test_file = workspace / "test.txt"
        test_file.write_text("hello world")

        tool = EditTool(workspace_dir=str(workspace))
        await tool.execute(path=str(test_file), old_str="hello", new_str="goodbye")

        assert test_file.read_text() == "goodbye world"

    @pytest.mark.asyncio
    async def test_write_outside_workspace_blocked(self, tmp_path):
        from box_agent.tools.file_tools import WriteTool

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        tool = WriteTool(workspace_dir=str(workspace), allow_full_access=False)

        outside_file = tmp_path / "outside.txt"
        result = await tool.execute(path=str(outside_file), content="hacked")
        assert not result.success
        assert "outside the workspace" in result.error

    @pytest.mark.asyncio
    async def test_edit_outside_workspace_blocked(self, tmp_path):
        from box_agent.tools.file_tools import EditTool

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        tool = EditTool(workspace_dir=str(workspace), allow_full_access=False)

        outside_file = tmp_path / "outside.txt"
        result = await tool.execute(path=str(outside_file), old_str="a", new_str="b")
        assert not result.success
        assert "outside the workspace" in result.error


class TestFrontierHarnessSafetyRegressions:
    """Regression coverage for shell patterns surfaced by FrontierHarness evals."""

    def test_for_loop_with_double_bracket_is_not_flagged_dynamic_executable(self):
        command = (
            "for spec in 'today 2025-08-12 2025-08-12'; do\n"
            "  set -- $spec; period=$1; lo=$2; hi=$3\n"
            "  if [[ \"$d\" > \"$lo\" || \"$d\" == \"$lo\" ]] && [[ \"$d\" < \"$hi\" || \"$d\" == \"$hi\" ]]; then\n"
            "    echo \"$period\"\n"
            "  fi\n"
            "done"
        )
        assert detect_dangerous_command(command, posix=True) is None
        assert detect_dangerous_command("[[ a == b; rm -rf /", posix=True) is not None

    def test_awk_tilde_regex_operator_not_flagged_as_home_dir(self, tmp_path):
        from box_agent.tools.permissions import extract_absolute_paths

        cmd = "awk -F',' '$3 !~ /^[0-9]+$/ {print \"bad\"}' summary.csv"
        assert detect_scope_escape(cmd, workspace_dir=str(tmp_path), posix=True) is None
        assert detect_scope_escape("awk '{print $1}' /etc/passwd", workspace_dir=str(tmp_path), posix=True) is not None
        assert "/etc/passwd" in extract_absolute_paths("awk 'BEGIN{system(\"cat /etc/passwd\")}'", posix=True)
        assert detect_scope_escape("ls ~/Downloads", workspace_dir=str(tmp_path), posix=True) is not None

    def test_awk_tilde_program_preserves_home_operand(self, tmp_path):
        workspace = tmp_path / "workspace"
        home = tmp_path / "home"
        workspace.mkdir()
        home.mkdir()
        program = "awk '$1 ~ /active/ {print \"match\"}'"
        assert detect_scope_escape(
            f"{program} records.csv", str(workspace), environment={"HOME": str(home)},
            posix=True,
        ) is None
        assert detect_scope_escape(
            f"{program} ~/records.csv", str(workspace), environment={"HOME": str(home)},
            posix=True,
        ) is not None

    @pytest.mark.parametrize("delimiter", ["'EOF'", r"\EOF", 'E"OF"'])
    def test_heredoc_body_regex_and_comments_do_not_trigger_scope_escape(self, tmp_path, delimiter):
        safe_cmd = (
            f"cat > solver.js <<{delimiter}\n// comment\nconst re = /^DTSTART:/;\nEOF\nnode solver.js"
        )
        unsafe_cmd = f"cat > /etc/evil <<{delimiter}\n// comment\nEOF"
        assert detect_scope_escape(safe_cmd, workspace_dir=str(tmp_path), posix=True) is None
        assert detect_scope_escape(unsafe_cmd, workspace_dir=str(tmp_path), posix=True) is not None

    def test_loop_command_substitution_assignment_is_allowed_for_safe_commands(self, tmp_path):
        safe_cmd = 'for n in 0 1; do p=$(python3 main.py.c $n); c=$(./cmain $n); if [ "$p" != "$c" ]; then echo MISMATCH; fi; done'
        assert detect_dangerous_command(safe_cmd, posix=True) is None
        assert detect_dangerous_command("for n in 0 1; do x=$(rm -rf /); done", posix=True) is not None

        node = tmp_path / "node"
        node.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        node.chmod(0o755)
        trusted = trusted_runtime_executable_references({"BOX_AGENT_NODE": str(node)})
        assert detect_dangerous_command(
            'for n in 0 1; do BOX_AGENT_NODE=rm; ${BOX_AGENT_NODE:-node} x; done',
            trusted_executable_references=trusted,
            posix=True,
        ) is not None

    def test_openssl_subject_dn_not_flagged_as_scope_escape(self, tmp_path):
        from box_agent.tools.permissions import extract_absolute_paths

        safe_cmd = 'openssl req -x509 -new -key server.key -sha256 -days 365 -subj "/O=DevOps Team/CN=dev-internal.company.local" -out server.crt'
        unsafe_redirect = 'openssl req -x509 -new -key server.key -subj "/O=DevOps Team/CN=dev-internal.company.local" > /etc/evil.crt'
        unsafe_out = 'openssl req -x509 -new -key server.key -subj "/O=DevOps Team/CN=dev-internal.company.local" -out /etc/evil.crt'
        assert detect_scope_escape(safe_cmd, workspace_dir=str(tmp_path), posix=True) is None
        assert detect_scope_escape(unsafe_redirect, workspace_dir=str(tmp_path), posix=True) is not None
        assert "/etc/evil.crt" in extract_absolute_paths(unsafe_out, posix=True)


@pytest.mark.parametrize("leading", ["", "/dev/null "])
@pytest.mark.parametrize("suffix", [" sibling/secret.txt", "-sibling/secret.txt"])
def test_scope_checks_complete_mixed_quote_operands(tmp_path, leading, suffix):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command = f'cat {leading}"{workspace.as_posix()}"' + repr(suffix)
    assert detect_scope_escape(command, str(workspace), posix=True) is not None


@pytest.mark.parametrize("leading", ["", "/dev/null "])
def test_scope_keeps_safe_joined_quoted_operand(tmp_path, leading):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command = f'cat {leading}"{workspace.as_posix()}/"' + "'folder/file with spaces.txt'"
    assert detect_scope_escape(command, str(workspace), posix=True) is None


@pytest.mark.parametrize(
    ("following", "unsafe"),
    [
        ("python_file", True),
        ("sed_file", True),
        ("option_path", True),
        ("awk_program", False),
    ],
)
def test_scope_joined_operand_preserves_secondary_language_and_option_checks(tmp_path, following, unsafe):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    trailers = {
        "python_file": f"""python -c 'open("{workspace.as_posix()} sibling/secret.txt").read()'""",
        "sed_file": "sed -n 'r /outside/secret.txt' records.csv",
        "option_path": "compiler -I/outside/include",
        "awk_program": """awk '$1 ~ /literal/body/ {print "match"}' records.csv""",
    }
    command = f'cat /dev/null "{workspace.as_posix()}/"' + "'folder/file with spaces.txt'"
    result = detect_scope_escape(f"{command}; {trailers[following]}", str(workspace), posix=True)
    assert (result is not None) is unsafe


def test_scope_checks_variable_expansion_with_adjacent_literal_suffix(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command = 'cat "$ROOT"' + "' sibling/secret.txt'"
    assert detect_scope_escape(
        command, str(workspace), environment={"ROOT": workspace.as_posix()}, posix=True,
    ) is not None


def test_scope_checks_complete_mixed_quote_redirection(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command = f'printf x > "{workspace.as_posix()}"' + "' sibling/output.txt'"
    assert detect_scope_escape(command, str(workspace), posix=True) is not None


def test_safe_operand_does_not_erase_an_inline_path_with_the_same_prefix(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    root = workspace.as_posix()
    command = f'cat /dev/null {root}; python -c \'open("{root} sibling/secret.txt").read()\''
    assert detect_scope_escape(command, str(workspace), posix=True) is not None


def test_shell_program_text_is_not_treated_as_one_filesystem_operand(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert detect_scope_escape(
        f'bash -c \'/bin/echo "{workspace.as_posix()}/note.txt"\'',
        str(workspace), posix=True,
    ) is None


@pytest.mark.skipif(sys.platform == "win32", reason="Actual POSIX Bash; Windows path checks run above")
async def test_legacy_bash_blocks_split_quoted_sibling_and_reads_workspace_file(tmp_path):
    from box_agent.tools.bash_tool import BashTool

    workspace = tmp_path / "workspace"
    sibling = tmp_path / "workspace sibling"
    workspace.mkdir()
    sibling.mkdir()
    (sibling / "secret.txt").write_text("outside-fixture", encoding="utf-8")
    (workspace / "allowed.txt").write_text("inside-fixture", encoding="utf-8")
    tool = BashTool(workspace_dir=str(workspace), allow_full_access=False, non_interactive=True)
    denied = await tool.execute(
        command=f'cat /dev/null "{workspace.as_posix()}"' + "' sibling/secret.txt'",
    )
    assert not denied.success
    assert "outside-fixture" not in (denied.stdout or "")
    allowed = await tool.execute(command=f'cat "{workspace.as_posix()}/allowed.txt"')
    assert allowed.success, allowed.error
    assert "inside-fixture" in allowed.stdout


def test_backup_preserves_regular_source_metadata(tmp_path):
    import os
    import stat

    source = tmp_path / "original.txt"
    source.write_bytes(b"unchanged backup bytes\n")
    source.chmod(0o640)
    os.utime(source, ns=(1_700_000_000_000_000_000, 1_700_000_000_123_456_789))
    original = source.stat()
    copied = backup_file(source)
    assert copied is not None
    assert copied.read_bytes() == source.read_bytes()
    assert copied.stat().st_mtime_ns == original.st_mtime_ns
    assert stat.S_IMODE(copied.stat().st_mode) == stat.S_IMODE(original.st_mode)
