"""为 /context 拆分请求快照；只展示资源名，不输出提示词、配置或连接凭据。"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from . import context_control, terminal_models
from .kernel.context_engine import _local_message_tokens
from .memory import _MEMORY_BLOCK_RE, is_memory_history_message
from .project_context import _PROJECT_INSTRUCTION_BLOCK
from .terminal_utilities import strip_terminal_controls
from .tools.local_tool_exposure import DISCOVERABLE_LOCAL_NAMES
from .tools.mcp_tool_search import TOOL_SEARCH_NAME, _visible_server_instruction_keys


def _label(value: str) -> str:
    return " ".join(strip_terminal_controls(value).split())


def context_model(session: Any) -> tuple[str, str]:
    """和模型选择器使用同一份已校验归属的目录。"""
    model = session.config.llm.model
    if terminal_models.uses_model_catalog(session):
        for row in terminal_models.cached_model_catalog(terminal_models._client(session)) or ():
            if row["model_name"] == model or (not model and row.get("is_default")):
                return _label(row["description"] or row["model_name"]), _label(row["model_name"])
    name = _label(model or "Gateway default")
    return name, name


def _split(result: dict[str, int], parent: str, counts: Counter[str], total: int) -> None:
    """从已按服务商统计校准的父类中按比例划出子类，保留总数与显示精度。"""
    if not total:
        return
    original = result[parent]
    for key, tokens in counts.items():
        amount = min(result[parent], round(original * tokens / total))
        result[parent] -= amount
        result[key] = result.get(key, 0) + amount


def _tool_description_counts(message, count_text, mcp_names: set[str]) -> Counter[str]:
    """拆出实际交付的 schema；搜索条件、诊断和返回信封仍属于消息。"""
    counts: Counter[str] = Counter()
    if not isinstance(message.content, str):
        return counts
    try:
        payload = json.loads(message.content)
    except (ValueError, RecursionError):
        return counts
    if not isinstance(payload, dict):
        return counts
    # 启动注入与压缩后恢复的描述为单个对象；搜索回执可同时包含本地与 MCP 工具。
    bootstrap = message.role == "user"
    items = [payload] if bootstrap else payload.get("activated")
    if not isinstance(items, list):
        return counts
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]
                or not isinstance(item.get("input_schema"), dict)
                or not isinstance(item.get("tool_ref"), str) or not item["tool_ref"]):
            continue
        if item.get("source") == "local":
            key = "tool_definitions"
        elif item["name"] in mcp_names and (bootstrap or (
                isinstance(item.get("server_name"), str) and item["server_name"])):
            key = "mcp_tools"
        elif bootstrap and item["name"] in DISCOVERABLE_LOCAL_NAMES and "server_name" not in item:
            key = "tool_definitions"
        else:
            continue
        # 不把同一回执的 mcp_server_instructions、查询、命中数量等重复算作工具声明。
        fields = ("name", "description", "tool_ref", "input_schema", "callable_function", "invocation", "call_example")
        descriptor = {field: item[field] for field in fields if field in item}
        counts[key] += count_text(json.dumps(descriptor, ensure_ascii=False, separators=(",", ":")))
    return counts


def _history_counts(messages, count_text, mcp_names: set[str]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for message in messages:
        if is_memory_history_message(message):
            key = "memory_files"
        elif message.source == "runtime" and message.name == "agent_profile":
            key = "custom_agents"
        elif ((message.source == "runtime" and
               (message.runtime_kind == "skill_catalog" or message.name == "invoked_skills"))
              or (message.role == "tool" and message.name == "get_skill")):
            key = "skills"
        elif ((message.role == "user" and message.source == "runtime" and message.name == "tool_descriptions")
              or (message.role == "tool" and message.name == TOOL_SEARCH_NAME)):
            counts.update(_tool_description_counts(message, count_text, mcp_names))
            continue
        else:
            continue
        counts[key] += _local_message_tokens(message, count_text)
    for _, instructions in _visible_server_instruction_keys(messages):
        counts["mcp_instructions"] += count_text(instructions)
    return counts


def context_report(session: Any, profiles) -> tuple[dict[str, int], dict[str, list[str]], bool]:
    """类别与清单取自同一会话；未注入的按需资源不占用 token。"""
    exposure = getattr(session.agent, "mcp_tool_exposure", None)
    mcp_names: set[str] = set()
    if exposure is not None:
        mcp_names.update(entry.model_name for entry in exposure._catalog.snapshot()
                         if not entry.name_conflict and exposure._entry_is_allowed(entry)
                         and exposure.is_model_tool_allowed(entry.tool))
    memory_names: list[str] = []
    instructions = getattr(session, "project_instructions", None)
    if instructions is not None:
        memory_names.extend(source.path.name for source in instructions.snapshot.sources if source.active)

    def details(_session, projected, definitions, count_text, result):
        tool_tokens: Counter[str] = Counter()
        for tool in definitions:
            mcp = getattr(tool, "server_name", None) or getattr(tool, "_server_name", None)
            if mcp:
                mcp_names.add(tool.name)
            schema = json.dumps(tool.to_openai_schema(), ensure_ascii=False, default=str)
            tool_tokens["mcp_tools" if mcp else "system"] += count_text(schema)
        _split(result, "tool_definitions", Counter(mcp_tools=tool_tokens["mcp_tools"]), sum(tool_tokens.values()))

        system = [m for m in projected if m.role == "system"]
        history = [m for m in projected if m.role != "system"]
        system_counts: Counter[str] = Counter()
        for message in system:
            if not isinstance(message.content, str):
                continue
            for match in _PROJECT_INSTRUCTION_BLOCK.finditer(message.content):
                system_counts["memory_files"] += count_text(match[0])
            for match in _MEMORY_BLOCK_RE.finditer(message.content):
                system_counts["memory_files"] += count_text(match[0])
                if "[Core Memory]" in match[0]:
                    memory_names.append("MEMORY.md")
                if "[Memory Search Routing]" in match[0]:
                    memory_names.append("memory_summary.md")
        history_counts = _history_counts(history, count_text, mcp_names)
        for parent, counts, messages in (("system_prompt", system_counts, system),
                                        ("messages", history_counts, history)):
            if counts:
                _split(result, parent, counts, sum(_local_message_tokens(m, count_text) for m in messages))

    breakdown = context_control.context_breakdown(session, details=details)
    allowed = getattr(getattr(session, "agent_profile", None), "skills", None)
    skills = session.skill_loader.list_skills() if session.skill_loader is not None else ()
    inventory = {
        "MCP tools": sorted(_label(n) for n in mcp_names),
        "agents": [_label(p.name) for p in profiles],
        "memory files": [_label(n) for n in memory_names],
        "skills": [_label(n) for n in skills if allowed is None or n in allowed],
    }
    return breakdown, inventory, bool(mcp_names and getattr(exposure, "_deferred_mcp", False))
