import hashlib
import os
import tempfile
from pathlib import Path

from box_agent.hooks import USER_HOOKS_DIR
from box_agent.artifact_metadata import metadata_path, write_metadata
from box_agent.tools.jupyter_tool import RUNTIME_PACKAGES_DIR, SANDBOX_BASE_DIR
from box_agent.tools.runtime import DEFAULT_NODE_RUNTIME_ROOT
from box_agent.tools.safety import backup_file
from box_agent.tools.skill_loader import SKILL_SETTINGS_PATH


def test_home_and_import_time_paths_stay_in_system_temp():
    system_temp = Path(tempfile.gettempdir()).resolve()
    paths = (
        Path.home(),
        Path(os.path.expanduser("~")),
        USER_HOOKS_DIR,
        SANDBOX_BASE_DIR,
        RUNTIME_PACKAGES_DIR,
        SKILL_SETTINGS_PATH,
        DEFAULT_NODE_RUNTIME_ROOT,
    )

    for path in paths:
        assert Path(path).resolve().is_relative_to(system_temp)


def test_metadata_without_workspace_stays_in_pytest_basetemp(tmp_path, tmp_path_factory, monkeypatch):
    monkeypatch.delenv("BOX_AGENT_WORKSPACE_DIR", raising=False)
    output = tmp_path / "report.txt"
    output.write_text("report")

    write_metadata(output, {"type": "artifact", "description": "report"})

    name = hashlib.sha256(str(output.resolve()).encode("utf-8")).hexdigest() + ".json"
    expected = tmp_path_factory.getbasetemp() / ".box-agent" / "artifact-metadata" / "files" / name
    assert metadata_path(output) == expected
    assert expected.is_file()


def test_backup_stays_in_pytest_basetemp(tmp_path, tmp_path_factory):
    source = tmp_path / "report.txt"
    source.write_text("report")

    backup = backup_file(source)

    assert backup is not None
    assert backup.is_relative_to(tmp_path_factory.getbasetemp())
    assert backup.read_text() == "report"
