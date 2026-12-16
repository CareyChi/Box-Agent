"""终端高级设置：按主配置实际使用的 YAML 路径逐项编辑，不载入任何外部工具。"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, get_args, get_origin
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ValidationError

from .config import Config, dump_terminal_config
from .regular_files import open_regular_file
from .settings_store import replace_settings_bytes
from .user_paths import box_agent_home, state_path


# 显式列出用户可配置项。宿主注入、桌面凭据及弃用的旧循环字段不自动成为编辑项。
_MODEL = {
    "provider": "接口协议", "model": "模型 ID", "api_base": "接口地址", "api_key": "API 密钥",
    "auth_file": "认证文件路径", "max_output_tokens": "最大输出 token",
    "max_request_body_bytes": "请求体上限（字节）", "timeout": "请求超时（秒）",
    "reasoning_effort_when_disabled": "关闭思考时的请求档位",
    "retry.enabled": "启用重试", "retry.max_retries": "重试次数",
    "retry.initial_delay": "首次重试间隔（秒）", "retry.max_delay": "最大重试间隔（秒）",
    "retry.exponential_base": "重试退避基数",
}
_GROUPS = (
    ("工具", "tools", {
        "enable_file_tools": "启用文件工具", "enable_bash": "启用 Bash",
        "enable_plan": "启用计划工具", "enable_sub_agent": "启用子代理",
        "enable_skills": "启用技能", "skills_dir": "技能目录",
        "bash_default_timeout_seconds": "Bash 默认超时（秒）", "bash_max_timeout_seconds": "Bash 最大超时（秒）",
    }),
    ("MCP", "tools", {
        "enable_mcp": "启用 MCP", "mcp_config_path": "MCP 配置路径",
        "mcp.deferred_loading_enabled": "延迟加载工具", "mcp.connect_timeout": "连接超时（秒）",
        "mcp.execute_timeout": "执行超时（秒）", "mcp.sse_read_timeout": "SSE 读取超时（秒）",
        "mcp.playwright_per_session_context": "Playwright 会话隔离",
        "mcp.playwright_max_session_clients": "Playwright 会话上限",
        "mcp.playwright_session_idle_timeout": "Playwright 空闲超时（秒）",
    }),
    ("工具预算", "tool_limits", {
        "general.max_tool_calls": "每轮工具调用上限",
        "general.max_delegated_tool_calls": "委派调用上限",
        "general.final_summary_after_calls": "触发最终总结的调用数",
        "general.wrapup_remaining_steps": "预留收尾步数",
        "web_search.batch_size": "网页搜索批量", "web_search.concurrency": "网页搜索并发",
        "web_search.total_calls": "网页搜索次数", "web_search.deep_research_total_calls": "深度搜索次数",
        "search_files.consecutive_empty_limit": "文件搜索连续无结果上限",
        "sub_agent.general_max_steps": "子代理最大步数",
        "sub_agent.general_max_tool_calls": "子代理工具调用上限",
        "sub_agent.no_progress_steps": "子代理无进展步数上限",
    }),
    ("任务与并发", "agent", {
        "max_steps": "最大步数", "tool_interface_version": "新会话工具接口版本",
        "workspace_dir": "运行时默认工作区", "max_parallel_tools": "工具最大并发",
        "parallel_tool_timeout_seconds": "并行工具超时（秒）", "provider_stale_seconds": "流停滞超时（秒）",
        "sub_agent_token_limit": "子代理输入上限",
        "sub_agent_batch_synthesis_timeout_seconds": "子代理汇总超时（秒）",
        "goal_autopilot_enabled": "启用目标自动推进", "goal_autopilot_max_turns": "自动推进最大轮数",
        "goal_autopilot_max_seconds": "自动推进最长时间（秒）",
        "goal_autopilot_no_progress_turns": "自动推进无进展轮数",
        "retry_on_suspected_truncation": "截断时重试", "max_truncation_continuations": "截断续写次数",
        "max_truncated_tool_call_retries": "工具截断重试次数",
        "truncated_tool_call_boost_cap": "工具截断补偿上限",
        "context_resource_dedup_enabled": "上下文资源去重",
        "image_context.keep_rounds": "图片保留轮数", "image_context.max_encoded_bytes": "图片编码字节上限",
        "system_prompt_path": "系统提示词路径", "analysis_prompt_path": "分析提示词路径",
        "code_prompt_path": "代码提示词路径",
    }),
    ("模型服务", "llm", {**_MODEL, "image_input": "图片输入", "context_window": "基础上下文窗口"}),
    ("轻量模型", "lite_llm", _MODEL),
    ("图像生成", "image_generation", {
        "endpoint": "服务地址", "api_key": "API 密钥", "model": "图像模型", "timeout": "超时（秒）",
        "auth_file": "认证文件路径", "max_dimension": "最长边（像素）",
    }),
    ("记忆", "agent", {
        "enable_memory": "启用记忆", "memory_dir": "记忆目录", "memory_backend_type": "记忆后端",
        "memory_tenant_id": "记忆租户 ID", "memory_user_id": "记忆用户 ID",
        "enable_memory_extraction": "自动提取记忆", "memory_extraction_cooldown": "提取冷却（秒）",
        "memory_extraction_step_interval": "提取间隔（步）", "memory_maintainer_enabled": "自动维护记忆",
        "memory_maintainer_interval_hours": "维护间隔（小时）", "memory_decay_days": "转入归档的天数",
        "memory_archive_days": "归档保留天数", "memory_dedup_jaccard": "去重相似度阈值",
        "memory_compaction_enabled": "记忆压缩", "memory_context_max_entries": "记忆条目上限",
        "memory_context_max_tokens": "记忆 token 上限",
        "memory_conflict_resolution_enabled": "自动处理记忆冲突",
        "memory_conflict_cluster_threshold": "冲突聚类阈值",
        "memory_conflict_max_clusters_per_run": "每次处理的冲突组上限",
        "memory_promotion_proposal_enabled": "记忆提升建议",
        "memory_promotion_hit_threshold": "触发提升建议的命中数",
        "memory_promotion_cooldown_days": "提升冷却天数",
    }),
    ("外部记忆", "agent.memory_external", {
        "base_url": "服务地址", "headers": "请求头（JSON）", "timeout_seconds": "请求超时（秒）",
        "max_retries": "最大重试次数", "context_max_chars": "上下文字符上限",
        "date_memory_load_days": "预载记忆天数", "save_queue_limit": "写入队列上限",
        "shutdown_timeout_seconds": "关闭超时（秒）",
        "recall": "召回操作（JSON）", "read": "读取操作（JSON）",
        "search": "搜索操作（JSON）", "save": "保存操作（JSON）",
    }),
    ("扩展", "", {"hooks": "Python Hook 列表（JSON）", "plugins": "插件设置（JSON）"}),
)


@dataclass(frozen=True)
class Option:
    key: str
    group: str
    label: str
    kind: type
    choices: tuple = ()
    nullable: bool = False
    private: bool = False

    def parse(self, text: str) -> Any:
        if self.nullable and text == "":
            return None
        if self.kind is str:
            if not text.strip() or any(not c.isprintable() for c in text):
                raise ValueError("请输入非空单行文本")
            return text
        if self.kind in (int, float):
            try:
                value = self.kind(text)
            except (ValueError, OverflowError):
                raise ValueError("请输入有效数值") from None
            allow_zero = self.key.endswith((
                "max_retries", "initial_delay", "max_delay", "max_dimension", "wrapup_remaining_steps",
                "total_calls", "playwright_session_idle_timeout", "sub_agent_batch_synthesis_timeout_seconds",
                "memory_extraction_cooldown", "date_memory_load_days", "max_truncation_continuations",
                "max_truncated_tool_call_retries", "jaccard", "cluster_threshold",
            ))
            if (isinstance(value, float) and not math.isfinite(value)) or value < 0 or not allow_zero and value == 0:
                raise ValueError("请输入非负数" if allow_zero else "请输入正数")
            if self.key.endswith(("jaccard", "cluster_threshold")) and value > 1:
                raise ValueError("阈值必须在 0 到 1 之间")
            return value
        try:
            value = json.loads(text)
            if not isinstance(value, self.kind):
                raise ValueError
            json.dumps(value, allow_nan=False)
            return value
        except (ValueError, RecursionError):
            raise ValueError("请输入有效 JSON 数组" if self.kind is list else "请输入有效 JSON 对象") from None


def _option(group: str, key: str, label: str) -> Option:
    annotation = Config
    for name in key.split("."):
        annotation = annotation.model_fields[name].annotation
    nullable = type(None) in get_args(annotation)
    if nullable:
        annotation = next(a for a in get_args(annotation) if a is not type(None))
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    choices = get_args(annotation) if get_origin(annotation) is Literal else ()
    kind = get_origin(annotation) or annotation
    if key == "hooks":
        kind = list
    elif isinstance(kind, type) and issubclass(kind, BaseModel):
        kind = dict
    if key.endswith(".provider"):
        choices = ("openai", "anthropic")
    if key == "agent.memory_backend_type":
        choices = tuple(c for c in choices if c != "desktop")
    if kind is bool:
        choices = (True, False)
    private = kind in (list, dict) or name in {
        "api_key", "auth_file", "memory_user_id", "memory_tenant_id",
    }
    return Option(key, group, label, kind, choices, nullable, private)


OPTIONS = {
    item.key: item
    for group, prefix, labels in _GROUPS
    for name, label in labels.items()
    for item in [_option(group, f"{prefix}.{name}" if prefix else name, label)]
}

_ENDPOINTS = {"llm.api_base", "lite_llm.api_base", "image_generation.endpoint", "agent.memory_external.base_url"}


def _parts(key: str, raw: dict) -> list[str]:
    parts = key.split(".")
    if parts[0] == "llm":
        return parts[1:]
    if parts[0] == "agent" and parts[1] not in raw.get("agent", {}) and parts[1] in raw:
        return parts[1:]
    return parts


def _load(content: bytes, path: Path) -> tuple[dict, Config]:
    try:
        data = yaml.safe_load(content.decode("utf-8"))
        return data, Config.from_yaml_mapping(data, path)
    except ValidationError as exc:
        kind = exc.errors(include_input=False, include_context=False, include_url=False)[0]["type"]
        raise ValueError(f"配置校验失败，请检查取值范围及关联项（{kind}）") from None
    except (ValueError, TypeError, AttributeError, OverflowError, yaml.YAMLError, RecursionError):
        raise ValueError("配置无效，请检查格式和必填项；未保存") from None


def clean_endpoint(text: str) -> str:
    try:
        url = urlsplit(text)
        _ = url.port
    except ValueError:
        raise ValueError("服务地址或端口无效") from None
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.query or url.fragment or any(c.isspace() or not c.isprintable() for c in text)):
        raise ValueError("请输入不含凭据和查询参数的 HTTP(S) 地址")
    return text


def _validate_extensions(key: str, value: Any) -> None:
    """只在用户确认修改时检查格式，不导入用户配置的模块。"""
    if key == "hooks":
        if not isinstance(value, list) or any(
            not isinstance(name, str) or "." not in name or not all(part.isidentifier() for part in name.split("."))
            for name in value
        ):
            raise ValueError("请输入包含完整模块及类名的列表，如 [\"example.MyHook\"]")
    if key == "plugins":
        from .plugins.cua.config import CuaConfig
        from .plugins.repl.config import ReplConfig

        try:
            if "cua" in value:
                CuaConfig.model_validate(value["cua"])
            if "repl" in value:
                ReplConfig.model_validate(value["repl"])
        except ValidationError:
            raise ValueError("内置插件配置无效，请检查 cua 或 repl 字段") from None


@dataclass(frozen=True)
class Configuration:
    path: Path
    original: bytes = field(repr=False)
    raw: dict = field(repr=False)
    config: Config = field(repr=False)

    @classmethod
    def read(cls, path: Path) -> "Configuration":
        if path.is_symlink():
            raise ValueError("不能通过符号链接修改配置")
        path = state_path("config/config.yaml", path)
        with open_regular_file(path) as handle:
            content = handle.read()
        return cls(path, content, *_load(content, path))

    def current(self, option: Option) -> Any:
        if option.private or option.key in _ENDPOINTS:
            # 不显示托管服务占位密钥、凭据路径、可能带令牌的 URL 或命令正文。
            value = self.raw
            for name in _parts(option.key, self.raw):
                value = value.get(name) if isinstance(value, dict) else None
            return "已设置（隐藏）" if value else "未设置"
        item = self.config
        for name in option.key.split("."):
            item = getattr(item, name)
        if isinstance(item, str):
            from .payload_privacy import redact_diagnostic_text

            if not item.isprintable() or redact_diagnostic_text(item) != item:
                return "已设置（隐藏）"
        return item

    def save(self, key: str, value: Any, *, replacement: dict | None = None) -> None:
        """局部更新，保留未编辑字段、原始凭据与未启用的可选块。"""
        option = OPTIONS[key]
        user_dir = box_agent_home().resolve() / "config"
        if (key.endswith((".api_key", ".auth_file")) or option.private) and self.path.resolve().parent != user_dir:
            raise ValueError("敏感设置只能在用户配置目录中写入")
        if key.startswith("lite_llm.") and not self.raw.get("lite_llm") and key != "lite_llm.api_base":
            raise ValueError("请先设置轻量模型的接口地址")
        if key in _ENDPOINTS:
            clean_endpoint(value)
            if replacement is None:
                raise ValueError("切换服务地址必须重新配置凭据")
            if replacement.keys() - {"api_key", "model"}:
                raise ValueError("不支持的服务配置")
            if replacement.get("api_key") and self.path.resolve().parent != user_dir:
                raise ValueError("密钥只能在用户配置目录中写入")
        if option.choices and value not in option.choices and not (option.nullable and value is None):
            raise ValueError("该选项不受支持")
        _validate_extensions(key, value)
        # 复制修改路径，避免改变 YAML 锚点引用的其他对象。
        data = dict(self.raw)
        node = data
        *parents, name = _parts(key, data)
        for parent in parents:
            original = node.get(parent)
            if original is not None and not isinstance(original, dict):
                raise ValueError("原配置项不是对象，未覆盖")
            if key.startswith("lite_llm.retry.") and parent == "retry" and original is None:
                original = data.get("retry")
            node[parent] = dict(original or {})
            node = node[parent]
        if key in _ENDPOINTS:
            # 不把旧站点的密钥、请求头或自定义请求模板带到新站点。
            if key == "agent.memory_external.base_url":
                for other in ("headers", "read", "save", "search", "recall"):
                    node.pop(other, None)
            else:
                node.pop("auth_file", None)
                node.pop("api_key", None)
                node.update(replacement)
        node[name] = value
        try:
            output = dump_terminal_config(data).encode("utf-8")
        except (ValueError, TypeError, RecursionError, yaml.YAMLError):
            raise ValueError("当前格式无法安全保存") from None
        _load(output, self.path)
        replace_settings_bytes(self.path, self.original, output)


def needs_key(key: str, endpoint: str) -> bool:
    from .auth import should_attach_auth_header

    return key != "agent.memory_external.base_url" and not should_attach_auth_header(clean_endpoint(endpoint))
