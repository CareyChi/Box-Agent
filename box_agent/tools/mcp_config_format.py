"""MCP configuration values shared by file management and connection owners."""

from __future__ import annotations

from copy import deepcopy
import math
import os
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit


ALLOWED_SERVER_FIELDS = frozenset({
    "command", "args", "env", "url", "type", "transport", "headers", "connect_timeout",
    "execute_timeout", "sse_read_timeout", "disabled", "alwaysLoad",
})
_VARIABLE = re.compile(r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def validate_server_name(name: str) -> str:
    if not isinstance(name, str) or not name or name != name.strip() or any(char.isspace() for char in name):
        raise ValueError("MCP server name must not be empty or contain whitespace")
    return name


def validate_server_config(settings: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(settings, dict):
        raise ValueError("server_config must be a JSON object")
    unknown = set(settings) - ALLOWED_SERVER_FIELDS
    if unknown:
        raise ValueError(f"Unsupported MCP fields: {', '.join(sorted(unknown))}")
    if bool(settings.get("command")) == bool(settings.get("url")):
        raise ValueError("Configure one executable command or one HTTP URL")
    if settings.get("command") and not isinstance(settings["command"], str):
        raise ValueError("MCP command must be a string")
    if settings.get("url"):
        url = settings["url"]
        if not isinstance(url, str) or (not _VARIABLE.fullmatch(url) and urlsplit(url).scheme not in {"http", "https"}):
            raise ValueError("MCP URL must use http or https")
    if "args" in settings and (not isinstance(settings["args"], list) or not all(isinstance(arg, str) for arg in settings["args"])):
        raise ValueError("MCP args must be a list of strings")
    for field in ("env", "headers"):
        if field in settings and (not isinstance(settings[field], dict) or not all(isinstance(key, str) and isinstance(value, str)
                for key, value in settings[field].items())):
            raise ValueError(f"MCP {field} must contain string keys and values")
    for field in ("disabled", "alwaysLoad"):
        if field in settings and not isinstance(settings[field], bool):
            raise ValueError(f"MCP {field} must be a boolean")
    for field in ("connect_timeout", "execute_timeout", "sse_read_timeout"):
        if field in settings and (type(settings[field]) not in (int, float) or not math.isfinite(settings[field]) or settings[field] <= 0):
            raise ValueError(f"MCP {field} must be positive")
    for field in ("type", "transport"):
        if field in settings and (not isinstance(settings[field], str)
                or settings[field] not in {"stdio", "http", "sse", "streamable_http"}):
            raise ValueError(f"Unsupported MCP {field}")
    return deepcopy(settings)


def expand_mcp_config(config: dict[str, Any]) -> dict[str, Any]:
    missing: set[str] = set()

    def expand(value):
        if isinstance(value, str):
            def variable(match):
                name = match[1]
                if name not in os.environ:
                    missing.add(name)
                    return match[0]
                return os.environ[name]
            return _VARIABLE.sub(variable, value)
        if isinstance(value, dict):
            return {key: expand(item) for key, item in value.items()}
        if isinstance(value, list):
            return [expand(item) for item in value]
        return value

    result = expand(config)
    if missing:
        raise ValueError("MCP_ENV_MISSING: " + ", ".join(sorted(missing)))
    return result


def redact_mcp_config(config: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(config)
    for field in ("env", "headers"):
        if isinstance(result.get(field), dict):
            result[field] = {key: (value if isinstance(value, str) and _VARIABLE.fullmatch(value)
                                  else "[redacted]" + "".join(match[0] for match in _VARIABLE.finditer(str(value))))
                             for key, value in result[field].items()}
    if isinstance(result.get("url"), str):
        url = urlsplit(result["url"])
        if url.scheme:
            result["url"] = urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path,
                                       "[redacted]" if url.query else "", ""))
    result.pop("credentialRef", None)
    return result


def redact_mcp_diagnostic(message: object, config: dict[str, Any]) -> str:
    values = [value for field in ("env", "headers") for value in (config.get(field) or {}).values()
              if isinstance(value, str) and value]

    def strings(value):
        if isinstance(value, str):
            for match in _VARIABLE.finditer(value):
                secret = os.environ.get(match[1])
                if secret:
                    values.append(secret)
        elif isinstance(value, dict):
            for child in value.values():
                strings(child)
        elif isinstance(value, list):
            for child in value:
                strings(child)

    strings(config)
    result = str(message)
    for value in sorted(set(values), key=len, reverse=True):
        result = result.replace(value, "[redacted]")
    def clean_url(match):
        url = urlsplit(match[0])
        return urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, "", ""))
    return re.sub(r"https?://[^\s'\"<>]+", clean_url, result)
