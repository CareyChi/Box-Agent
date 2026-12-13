"""启动时的 effort 回落：当前模型不支持用户设置里的档位时只提示一行（U16）。"""

from __future__ import annotations

import json

import yaml

from box_agent import cli
from tests.test_cli_startup_attach import start_terminal


def test_startup_falls_back_to_the_model_default_when_the_saved_effort_is_unavailable(
        start_terminal, tmp_path):
    workspace, run = start_terminal
    home = tmp_path / "state"
    config = home / "config.yaml"
    payload = yaml.safe_load(config.read_text(encoding="utf-8"))
    # qwen 系列只声明 fast/low/medium 三档：用户设置里的 high 不再可用
    payload["model"] = "qwen3-max"
    config.write_text(yaml.safe_dump(payload), encoding="utf-8")
    settings = home / "config" / "cli-settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"effort": "high"}), encoding="utf-8")

    _, _, output = run([], [])

    assert "Effort 'high' is unavailable for the current model; using provider default." in output
    # 用户设置不改写：档位仍留在用户设置里
    assert json.loads(settings.read_text(encoding="utf-8"))["effort"] == "high"


def test_startup_fallback_keeps_the_saved_user_default_out_of_the_session_metadata(
        start_terminal, tmp_path):
    from box_agent.session_control import SessionService

    workspace, run = start_terminal
    home = tmp_path / "state"
    config = home / "config.yaml"
    payload = yaml.safe_load(config.read_text(encoding="utf-8"))
    payload["model"] = "qwen3-max"
    config.write_text(yaml.safe_dump(payload), encoding="utf-8")
    settings = home / "config" / "cli-settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"effort": "high"}), encoding="utf-8")

    run([], [])

    service = SessionService(home / "sessions")
    session_id = service.latest()
    log = service.open(session_id, cwd=workspace)
    try:
        metadata = service.metadata(log)
    finally:
        log.close()
    # 回落不向会话元数据写 effort：会话层不覆盖用户设置里保存的默认。
    assert "effort" not in metadata


def test_startup_effort_helper_falls_back_and_reports(monkeypatch, capsys):
    import box_agent.terminal_models as terminal_models

    # 当前模型不支持该档位：提示一行并回落，不调用 set_effort。
    monkeypatch.setattr(terminal_models, "effort_options", lambda session: [{"id": "low"}])
    applied = []
    monkeypatch.setattr(terminal_models, "set_effort", lambda session, effort: applied.append(effort))
    assert cli._apply_startup_effort(object(), "high") is False
    assert applied == []
    assert "Effort 'high' is unavailable for the current model; using provider default." in capsys.readouterr().out

    monkeypatch.setattr(terminal_models, "effort_options", lambda session: [{"id": "high"}])
    assert cli._apply_startup_effort(object(), "high") is True
    assert applied == ["high"]
    assert capsys.readouterr().out == ""

    # "default" 是服务商默认档位，不是可选档位：直接应用，不提示不可用。
    applied.clear()
    monkeypatch.setattr(terminal_models, "effort_options", lambda session: [{"id": "low"}])
    assert cli._apply_startup_effort(object(), "default") is True
    assert applied == ["default"]
    assert capsys.readouterr().out == ""
