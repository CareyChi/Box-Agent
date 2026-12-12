import os
import struct

import pytest

from box_agent.logger import AgentLogger

from tests.test_desktop_memory_windows_files import ADMIN, SYSTEM, native_fixture


@pytest.mark.skipif(os.name != "nt", reason="requires real Windows DACL enforcement")
def test_agent_log_is_private_under_directory_with_inheritable_everyone_grant(tmp_path, monkeypatch):
    path, api, grant_world = native_fixture(tmp_path)
    log_dir = path.parent
    grant_world(log_dir, inheritable=True)
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))
    logger = AgentLogger()
    logger.log_dir = log_dir

    logger.start_new_run()
    log_path = logger.get_log_file_path()
    assert log_path is not None
    logger.log_response("synthetic diagnostic")
    assert b"synthetic diagnostic" in log_path.read_bytes()

    handle = api.open(str(log_path), False)
    try:
        owner, dacl = api.security(handle)
    finally:
        api.close(handle)
    assert owner == api.user_sid()
    assert dacl is not None
    principals = []
    offset = 8
    for _ in range(struct.unpack_from("<H", dacl, 4)[0]):
        kind, flags, length = struct.unpack_from("<BBH", dacl, offset)
        assert kind == 0 and flags == 0
        principals.append(dacl[offset + 8:offset + length])
        offset += length
    assert len(principals) == 3
    assert set(principals) == {owner, SYSTEM, ADMIN}


def test_agent_log_creation_failure_warns_once_without_traceback(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("BOX_AGENT_HOME", str(tmp_path))

    def fail_to_open(*args):
        raise PermissionError("synthetic failure\nsecond line")

    monkeypatch.setattr("box_agent.logger.open_private_log", fail_to_open)
    logger = AgentLogger()
    logger.start_new_run()

    assert logger.get_log_file_path() is None
    record, = caplog.records
    assert record.exc_info is None
    assert record.getMessage() == "Agent run log unavailable: PermissionError: synthetic failure second line"
    assert len(caplog.text.splitlines()) == 1
