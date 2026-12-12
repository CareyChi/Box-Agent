import hashlib

from box_agent.artifact_metadata import metadata_path, write_metadata
from box_agent.tools.safety import backup_file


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
