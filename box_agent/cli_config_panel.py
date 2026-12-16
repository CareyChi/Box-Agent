"""Config 分页中的二级选择器。单行编辑不经聊天命令解析或历史记录。"""

from __future__ import annotations

from pathlib import Path

from .cli_panels import setting_value
from .session_log import run_session_io
from .settings_store import SettingsConflictError


async def confirm_save(terminal, title: str) -> bool:
    return await terminal.choose(title, [("cancel", "取消"), ("save", "确认保存")], "cancel") == "save"


async def status_line_panel(terminal, workspace: Path) -> None:
    from .cli_statusline import load_status_line_config, save_status_line

    previous = await run_session_io(load_status_line_config, workspace)
    choices = [("command", "替换命令（隐藏输入）" if previous else "添加命令（隐藏输入）")]
    padding = previous.padding if previous else 0
    if previous:
        choices.extend([("padding", f"左侧缩进  {padding}"), ("remove", "删除状态行")])
    choice = await terminal.choose("自定义状态行 · 仅用户级", choices)
    if choice is None:
        return
    command = None
    if choice == "command":
        command = await terminal.prompt_panel_text("仅输入你信任的状态行命令", secret=True)
        if command is None:
            return
        if not command.strip():
            raise ValueError("状态行命令不能为空")
    elif choice == "padding" and previous:
        text = await terminal.prompt_panel_text("左侧缩进（非负整数）", initial=str(padding))
        if text is None:
            return
        if not text.isdecimal() or len(text) > 9:
            raise ValueError("状态行缩进必须为非负整数")
        padding = int(text)
        command = previous.command
    elif choice != "remove":
        return
    title = "删除状态行？" if command is None else "新会话将自动运行此本机命令并传入会话信息，确认信任？"
    if await confirm_save(terminal, title):
        await run_session_io(save_status_line, workspace, command, padding, previous=previous)


async def _edit_option(terminal, config, option) -> None:
    from .terminal_config_settings import _ENDPOINTS, needs_key

    key, label = option.key, f"{option.group} · {option.label}"
    current = config.current(option)
    replacement = None
    if option.choices:
        values = {str(item): item for item in option.choices}
        if option.nullable:
            values["None"] = None
        options = [(name, setting_value(value)) for name, value in values.items()]
        selected = await terminal.choose(label, options, str(current))
        if selected is None:
            return
        value = values[selected]
    else:
        hidden = option.private or current == "已设置（隐藏）"
        initial = "" if hidden or current is None or key in _ENDPOINTS else str(current)
        hint = " · 留空恢复默认" if option.nullable else ""
        # 服务地址只允许输入无凭据的 URL，不回填旧地址。
        secret = option.private or hidden and key not in _ENDPOINTS
        if secret:
            hint += " · 隐藏输入"
        text = await terminal.prompt_panel_text(label + hint, initial=initial, secret=secret)
        if text is None:
            return
        value = option.parse(text)
    if key in _ENDPOINTS:
        replacement = {}
        if needs_key(key, value):
            api_key = await terminal.prompt_panel_text("新服务的 API 密钥 · 隐藏输入", secret=True)
            if api_key is None:
                return
            if not api_key.strip() or not api_key.isprintable():
                raise ValueError("需要有效的 API 密钥")
            replacement["api_key"] = api_key.strip()
            if key.endswith(".api_base"):
                model = await terminal.prompt_panel_text("新服务的模型 ID")
                if model is None:
                    return
                replacement["model"] = option.parse(model.strip())
        label += " · 将移除旧凭据及关联请求模板"
    if key in {"hooks", "plugins", "tools.enable_mcp", "tools.mcp_config_path", "tools.skills_dir"}:
        label += " · 可能加载本机代码，请确认可信"
    if await confirm_save(terminal, f"保存{label}？重启后生效"):
        await run_session_io(config.save, key, value, replacement=replacement)


async def advanced_settings(terminal, path: Path) -> None:
    """只解析当前启动使用的 YAML。写入失败留在面板；不实例化服务或工具。"""
    from .terminal_config_settings import Configuration, OPTIONS

    groups = {key: option.group for key, option in OPTIONS.items()}
    key = None
    while True:
        try:
            config = await run_session_io(Configuration.read, path)
            rows = [
                (item.key, f"{item.label}  {setting_value(config.current(item))}  · {item.key}")
                for item in OPTIONS.values()
            ]
        except (ValueError, OSError):
            await terminal.choose("无法安全读取当前 YAML，请检查文件格式和路径", [("ok", "返回")])
            return
        key = await terminal.choose(
            "高级设置 · 重启后生效", rows, key, numbered=False, groups=groups,
            description=("输入名称或配置键搜索 · Enter 编辑 · Esc 返回",),
        )
        if key is None:
            return
        try:
            await _edit_option(terminal, config, OPTIONS[key])
        except SettingsConflictError:
            await terminal.choose("配置已在其他位置修改，未覆盖", [("ok", "重新加载")])
        except OSError:
            await terminal.choose("写入失败，请检查文件权限", [("ok", "返回")])
        except ValueError as exc:
            await terminal.choose(f"未保存：{exc}", [("ok", "返回")])
