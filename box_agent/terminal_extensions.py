"""Explicit terminal installations backed by native Skills and PluginDescriptor."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import replace
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import TYPE_CHECKING, Any, Iterator
from urllib.parse import urlsplit
from uuid import uuid4

from .cli_settings import write_json
from .plugins.builtins import SessionInitializerPort
from .plugins.descriptors import PluginDescriptor, PluginScope
from .plugins.host import PluginCleanupError, _is_valid_semver, _PLUGIN_ID_RE
from .plugins.runtime import PluginRuntime
from .session_log import _acquire_writer_lock, _release_writer_lock, SessionLogInUseError
from .tools.skill_loader import RESERVED_BUILTIN_SKILL_NAMES, SkillLoader, _SourceEntry
from .user_paths import state_path

if TYPE_CHECKING:
    from .agent_session import AgentSession


_MANIFEST = "box-plugin.json"
_SKILL_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]*")
_COPY_IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".venv")


class _SkillSources:
    async def prepare(self) -> None:
        """Source binding is installed before native session preparation starts."""


def _copy_package(source: Path, target: Path) -> None:
    if target.resolve().is_relative_to(source.resolve()):
        raise ValueError("The extension source cannot contain its installation directory")
    for directory, children, files in os.walk(source):
        ignored = _COPY_IGNORE(directory, children + files)
        children[:] = [name for name in children if name not in ignored]
        for name in children + [name for name in files if name not in ignored]:
            if (Path(directory) / name).is_symlink():
                raise ValueError("Extension packages must contain files, not symbolic links")
    shutil.copytree(source, target, ignore=_COPY_IGNORE)


async def _cleanup_committed_directory(path: Path) -> list[dict[str, str]]:
    try:
        await asyncio.to_thread(shutil.rmtree, path)
    except OSError as error:
        return [{"path": str(path), "error": str(error)}]
    return []


def _ordinary_plugin_cleanup(error: BaseException) -> bool:
    if isinstance(error, PluginCleanupError):
        return all(_ordinary_plugin_cleanup(item) for item in error.errors)
    return isinstance(error, Exception)


def _manifest(package: Path) -> dict[str, Any]:
    value = json.loads((package / _MANIFEST).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("manifestVersion") != 1:
        raise ValueError("box-plugin.json requires manifestVersion: 1")
    name, version, entrypoint = (value.get(key) for key in ("name", "version", "entrypoint"))
    if not isinstance(name, str) or not _PLUGIN_ID_RE.fullmatch(name):
        raise ValueError("Plugin name must be a native Box plugin ID")
    if not isinstance(version, str) or not _is_valid_semver(version):
        raise ValueError("Plugin version must be a semantic version")
    if not isinstance(entrypoint, str) or entrypoint.count(":") != 1:
        raise ValueError("Plugin entrypoint must be a relative Python file and factory: plugin.py:descriptors")
    filename, factory = entrypoint.split(":")
    path = (package / filename).resolve()
    if (Path(filename).is_absolute() or not path.is_relative_to(package.resolve())
            or path.suffix != ".py" or not path.is_file() or not factory.isidentifier()):
        raise ValueError("Plugin entrypoint must identify a Python factory inside the installed package")
    return {"manifestVersion": 1, "name": name, "version": version, "entrypoint": entrypoint,
            **({"description": value["description"]} if isinstance(value.get("description"), str) else {})}


def _descriptors(record: dict[str, Any]) -> tuple[PluginDescriptor, ...]:
    package, manifest = Path(record["path"]), record["manifest"]
    filename, factory_name = manifest["entrypoint"].split(":")
    module_name = "_box_terminal_plugin_" + record["installation_id"]
    module = sys.modules.get(module_name)
    if module is None:
        entrypoint = package / filename
        spec = importlib.util.spec_from_file_location(
            module_name, entrypoint, submodule_search_locations=[str(entrypoint.parent)],
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            _forget_module(record)
            raise
    factory = getattr(module, factory_name)
    result = factory()
    descriptors = (result,) if isinstance(result, PluginDescriptor) else tuple(result)
    if not descriptors or any(not isinstance(item, PluginDescriptor) for item in descriptors):
        raise ValueError("Plugin factory must return native PluginDescriptor objects")
    for descriptor in descriptors:
        if (descriptor.plugin_id != record["name"]
                and not descriptor.plugin_id.startswith(record["name"] + ".")):
            raise ValueError("Plugin descriptor IDs must belong to the manifest name namespace")
        if descriptor.version != record["version"]:
            raise ValueError("Plugin descriptor versions must match the manifest version")
    return descriptors


def _forget_module(record: dict[str, Any]) -> None:
    prefix = "_box_terminal_plugin_" + record["installation_id"]
    for name in tuple(sys.modules):
        if name == prefix or name.startswith(prefix + "."):
            sys.modules.pop(name)


async def _git(*arguments: str) -> str:
    process = await asyncio.create_subprocess_exec(
        "git", *arguments, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
    except BaseException:
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise
    if process.returncode:
        raise ValueError("Git operation failed: " + stderr.decode(errors="replace").strip()[-2000:])
    return stdout.decode().strip()


def _source(value: str | Path, ref: str | None) -> dict[str, Any]:
    text = str(value)
    explicit_git = text.startswith("git+")
    if explicit_git:
        text = text[4:]
    local = Path(text).expanduser()
    if not explicit_git and local.is_dir():
        if ref:
            raise ValueError("--ref applies to Git sources; prefix a local repository with git+")
        return {"kind": "local", "location": str(local.resolve()), "ref": None}
    parsed = urlsplit(text)
    if parsed.scheme in ("http", "https", "ssh") and (parsed.password or parsed.query or
            parsed.scheme in ("http", "https") and parsed.username):
        raise ValueError("Use Git credential helpers or SSH authentication, not credentials in the source URL")
    if not explicit_git and not (parsed.scheme in ("https", "http", "ssh", "git", "file") or text.startswith("git@")):
        raise ValueError("Source must be a local package directory or Git URL")
    if ref is not None and (not ref or ref.startswith("-")):
        raise ValueError("Git ref must be a branch, tag, or commit ID")
    return {"kind": "git", "location": str(local.resolve()) if local.is_dir() else text, "ref": ref}


class ExtensionRegistry:
    """Own approved installation records; never discover project Python packages."""

    def __init__(self, workspace: str | Path):
        self.workspace = Path(workspace).expanduser().resolve()
        self.path = state_path("config/terminal-extensions.json")
        self.packages = state_path("plugins/terminal-packages")

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "plugins": [], "skills": []}
        value = json.loads(self.path.read_text(encoding="utf-8"))
        if (not isinstance(value, dict) or value.get("version") != 1
                or not isinstance(value.get("plugins"), list) or not isinstance(value.get("skills"), list)):
            raise ValueError("Unsupported terminal extension registry")
        return value

    @contextmanager
    def _mutation(self) -> Iterator[dict[str, Any]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            lock = _acquire_writer_lock(self.path.with_suffix(".lock"))
        except SessionLogInUseError as error:
            raise RuntimeError("Another extension command is updating this Box profile") from error
        try:
            yield self._read()
        finally:
            _release_writer_lock(lock)

    def _workspace(self, scope: str) -> str | None:
        if scope not in ("user", "project"):
            raise ValueError("scope must be user or project")
        return str(self.workspace) if scope == "project" else None

    def _visible(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [row for row in rows if row["scope"] == "user" or row["workspace"] == str(self.workspace)]

    def _find(self, rows: list[dict[str, Any]], name: str, scope: str) -> dict[str, Any]:
        workspace = self._workspace(scope)
        for row in rows:
            if row["name"] == name and row["scope"] == scope and row["workspace"] == workspace:
                return row
        raise ValueError(f"No terminal-managed {scope} installation named {name!r}")

    def _effective(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        selected = {}
        for row in sorted(self._visible(rows), key=lambda item: item["scope"] == "project"):
            selected[row["name"]] = row
        return [row for row in selected.values() if row["enabled"]]

    def _owned_package(self, record: dict[str, Any]) -> Path:
        installation_id = record["installation_id"]
        if not isinstance(installation_id, str) or re.fullmatch(r"[0-9a-f]{32}", installation_id) is None:
            raise ValueError("Invalid managed plugin installation ID")
        path = self.packages / installation_id
        if path.is_symlink() or Path(record["path"]) != path:
            raise ValueError("Plugin installation no longer belongs to this Box profile")
        return path

    def _plugin_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        active = {row["installation_id"] for row in self._effective(rows)}
        return [{key: value for key, value in row.items() if key != "installation_id"}
                | {"effective": row["installation_id"] in active}
                for row in self._visible(rows)]

    def list_plugins(self) -> list[dict[str, Any]]:
        return self._plugin_rows(self._read()["plugins"])

    def show_plugin(self, name: str, scope: str = "user") -> dict[str, Any]:
        return self._find(self.list_plugins(), name, scope)

    def _load(self, rows: list[dict[str, Any]]) -> tuple[PluginDescriptor, ...]:
        for row in self._effective(rows):
            self._owned_package(row)
        descriptors = tuple(descriptor for row in self._effective(rows) for descriptor in _descriptors(row))
        PluginRuntime(plugins=descriptors).host.resolve_dependencies()
        return descriptors

    def load_enabled_descriptors(self) -> tuple[PluginDescriptor, ...]:
        return self._load(self._read()["plugins"])

    def create_runtime(self) -> PluginRuntime:
        """Prepare project sources before the native resume validation boundary."""
        async def bind(context):
            from .agent_service import AgentService
            from .skill_runtime import SkillRuntime
            from .tools.setup import initialize_base_tools

            resources = context.dependencies["session.resources"]
            host = resources.context.host

            async def prepare_loader(loader):
                if loader is not None:
                    self._add_skill_sources(loader)
                    await loader.areload()
                    resources.state.setdefault("skill_runtime", SkillRuntime(
                        loader, session_log=host.session_log, allow_partial_restore=True,
                    ))

            if host.tools is not None or host.base_tools is not None:
                loader = host.skill_loader or resources.state.get("skill_loader")
                if loader is None:
                    loader = AgentService.resolve_skill_loader(host.tools or host.base_tools or [])
                await prepare_loader(loader)
            else:
                factory = host.base_tools_factory or initialize_base_tools

                async def prepare_tools(*args, **kwargs):
                    result = await factory(*args, **kwargs)
                    if result[3] is not None:
                        await result[3]
                    await prepare_loader(result[1])
                    return result

                resources.context.host = replace(host, base_tools_factory=prepare_tools)
            return _SkillSources()

        descriptor = PluginDescriptor(
            "box.terminal.skills", "1.0.0", (SessionInitializerPort,),
            dependencies=("session.resources",), scope=PluginScope.SESSION,
            context_factory=bind,
        )
        return PluginRuntime(plugins=(descriptor, *self.load_enabled_descriptors()))

    async def _stage_plugin(self, source: dict[str, Any], scope: str) -> dict[str, Any]:
        installation_id = uuid4().hex
        target = self.packages / installation_id
        self.packages.mkdir(parents=True, exist_ok=True)
        try:
            if source["kind"] == "git":
                await _git("clone", "--quiet", "--no-hardlinks", "--", source["location"], str(target))
                ref = source["ref"]
                if ref:
                    try:
                        revision = await _git("-C", str(target), "rev-parse", "--verify", ref + "^{commit}")
                    except ValueError:
                        revision = await _git("-C", str(target), "rev-parse", "--verify", "refs/remotes/origin/" + ref + "^{commit}")
                    await _git("-C", str(target), "checkout", "--quiet", "--detach", revision)
                revision = await _git("-C", str(target), "rev-parse", "HEAD")
                # The installed snapshot never runs Git on startup.
                await asyncio.to_thread(shutil.rmtree, target / ".git")
                for item in target.rglob("*"):
                    if item.is_symlink():
                        raise ValueError("Extension packages must contain files, not symbolic links")
            else:
                await asyncio.to_thread(_copy_package, Path(source["location"]), target)
                revision = installation_id
            manifest = await asyncio.to_thread(_manifest, target)
            return {"name": manifest["name"], "version": manifest["version"], "manifest": manifest,
                    "scope": scope, "workspace": self._workspace(scope), "enabled": True,
                    "source": source, "revision": revision, "path": str(target), "installation_id": installation_id}
        except BaseException:
            await asyncio.to_thread(shutil.rmtree, target, ignore_errors=True)
            raise

    def _session_runtime(self, session: AgentSession | None) -> PluginRuntime | None:
        if session is None:
            return None
        if session.turn_active or session.run_handle.is_active or session._active_run_task is not None:
            raise RuntimeError("Finish the current turn before changing plugins")
        runtime = session.plugin_session.runtime if session.plugin_session is not None else None
        if runtime is not None and (len(runtime._sessions) > 1 or runtime._opening):
            raise RuntimeError("Close the other sessions sharing this plugin runtime before changing plugins")
        return runtime

    async def _close_session(self, session: AgentSession | None) -> tuple[bool, list[dict[str, str]]]:
        runtime = self._session_runtime(session)
        if session is None:
            return False, []
        cleanup_errors = []
        closers = [("session_close", session.aclose)]
        if runtime is not None:
            closers.append(("runtime_close", runtime.aclose))
        for stage, close in closers:
            try:
                await close()
            except PluginCleanupError as error:
                if not _ordinary_plugin_cleanup(error):
                    raise
                cleanup_errors.append({"stage": stage, "error": str(error)})
                # Native Host marks ordinary failures disposed before raising.
                await close()
        return session._closed, cleanup_errors

    async def manage_plugin(
        self, action: str, *, name: str = "", source: str | Path | None = None,
        scope: str = "user", ref: str | None = None, session: AgentSession | None = None,
    ) -> dict[str, Any]:
        self._workspace(scope)
        if action not in ("install", "enable", "disable", "update", "uninstall"):
            raise ValueError("Plugin action must be install, enable, disable, update, or uninstall")
        with self._mutation() as data:
            previous = None if action == "install" else self._find(data["plugins"], name, scope)
            if previous is not None:
                self._owned_package(previous)
            staged = None
            try:
                if action in ("install", "update"):
                    if action == "install":
                        if source is None:
                            raise ValueError("Plugin install requires a source")
                        location = _source(source, ref)
                    else:
                        location = {**previous["source"]}
                        if ref is not None:
                            location = _source("git+" + location["location"] if location["kind"] == "git"
                                               else location["location"], ref)
                    staged = await self._stage_plugin(location, scope)
                    if previous is not None:
                        if staged["name"] != previous["name"]:
                            raise ValueError("Plugin update cannot change the installed name")
                        staged["enabled"] = previous["enabled"]
                    elif any(row["name"] == staged["name"] and row["scope"] == scope
                             and row["workspace"] == staged["workspace"] for row in data["plugins"]):
                        raise ValueError("Plugin is already installed in this scope; use update")
                    _descriptors(staged)
                    changed = staged
                else:
                    changed = {**previous, "enabled": action == "enable"}
                candidate = [row for row in data["plugins"] if row is not previous]
                if action != "uninstall":
                    candidate.append(changed)
                self._load(candidate)
                self._session_runtime(session)
                data["plugins"] = candidate
                await asyncio.to_thread(write_json, self.path, data)
            except BaseException:
                if staged is not None:
                    _forget_module(staged)
                    await asyncio.to_thread(shutil.rmtree, Path(staged["path"]), ignore_errors=True)
                raise
            session_closed, cleanup_errors = await self._close_session(session)
            if previous is not None and action in ("update", "uninstall"):
                _forget_module(previous)
                cleanup_errors.extend(await _cleanup_committed_directory(Path(previous["path"])))
            row = self._plugin_rows(candidate if action != "uninstall" else [changed])
            plugin = next(item for item in row if item["name"] == changed["name"] and item["scope"] == scope)
            return {"action": action, "plugin": plugin, "restart_required": session is not None,
                    "session_closed": session_closed, "effective": "reopen_session" if session is not None else "next_session",
                    "committed": True, "cleanup_errors": cleanup_errors}

    def _skill_root(self, scope: str) -> Path:
        self._workspace(scope)
        return self.workspace / ".box-agent" / "skills" if scope == "project" else state_path("skills")

    def _add_skill_sources(self, loader: SkillLoader) -> None:
        paths = [self._skill_root("project"), self._skill_root("user")]
        with loader._reload_lock:
            entries = [entry for entry in loader._sources if entry.directory.resolve() not in {path.resolve() for path in paths}]
            position = next((index for index, entry in enumerate(entries) if entry.source not in ("plugin", "expert")), len(entries))
            entries[position:position] = [_SourceEntry(directory=path, source="user") for path in paths]
            loader._sources = entries
            loader._force_reload = True

    async def bind_skills(self, session: AgentSession) -> dict[str, Any]:
        loader = session.skill_loader or getattr(session.agent.skill_runtime, "loader", None)
        if loader is None:
            return {"available": False, "count": 0, "reason": "Skills are disabled in the current session configuration"}
        self._add_skill_sources(loader)
        await loader.areload()
        return {"available": True, "count": len(loader.loaded_skills)}

    async def _skill_loader(self, session: AgentSession | None) -> SkillLoader | None:
        if session is not None:
            await self.bind_skills(session)
            return session.skill_loader or getattr(session.agent.skill_runtime, "loader", None)
        from .config import AgentConfig, Config, LLMConfig, ToolsConfig
        from .skill_paths import resolve_builtin_skills_dir

        loader = SkillLoader(sources=[(self._skill_root("project"), "user"),
                                      (self._skill_root("user"), "user"),
                                      (resolve_builtin_skills_dir(Config(llm=LLMConfig(), agent=AgentConfig(), tools=ToolsConfig())), "builtin")])
        await loader.areload()
        return loader

    async def manage_skill(
        self, action: str, *, name: str = "", source: str | Path | None = None,
        scope: str = "user", session: AgentSession | None = None,
    ) -> dict[str, Any]:
        self._workspace(scope)
        if action in ("list", "show", "reload"):
            loader = await self._skill_loader(session)
            installed = self._visible(self._read()["skills"])
            rows = []
            for skill in loader.list_skills_metadata(include_disabled=True) if loader is not None else []:
                record = next((row for row in installed if str(Path(row["path"]) / "SKILL.md") == skill["path"]), None)
                rows.append({**skill, "managed_scope": record["scope"] if record else None, "uninstallable": record is not None})
            if action == "list":
                return {"skills": rows, "installed": installed}
            if action == "show":
                record = next((item for item in installed if item["name"] == name and item["scope"] == scope), None)
                if record is not None:
                    path = Path(record["path"]) / "SKILL.md"
                    skill = loader.get_skill(name, include_disabled=True) if loader is not None else None
                    if skill is None or skill.skill_path != path:
                        skill = await asyncio.to_thread(SkillLoader(sources=[]).load_skill, path, "user")
                    active = loader.get_skill(name) if loader is not None else None
                    available = active is not None and active.skill_path == path and not active.broken
                    return {"skill": {**skill.to_metadata_dict(), "managed_scope": scope, "uninstallable": True,
                                      "available": available},
                            "content": skill.content}
                row = next((item for item in rows if item["name"] == name), None)
                if row is None:
                    raise ValueError(f"Skill {name!r} is unavailable in this session")
                active = loader.get_skill(name)
                return {"skill": {**row, "available": active is not None and not active.broken},
                        "content": loader.get_skill(name, include_disabled=True).content}
            return {"action": action, "name": name, "scope": scope, "restart_required": False,
                    "runtime": {"available": loader is not None, "count": len(rows)}}
        if action not in ("install", "uninstall"):
            raise ValueError("Skill action must be list, show, install, uninstall, or reload")
        if session is not None and (session.turn_active or session.run_handle.is_active):
            raise RuntimeError("Finish the current turn before changing Skills")
        cleanup_errors = []
        with self._mutation() as data:
            if action == "install":
                if source is None:
                    raise ValueError("Skill install requires a local directory or SKILL.md")
                path = Path(source).expanduser().resolve()
                if path.is_file():
                    if path.name != "SKILL.md":
                        raise ValueError("Skill source file must be SKILL.md")
                    path = path.parent
                skill = await asyncio.to_thread(SkillLoader(sources=[]).load_skill, path / "SKILL.md", "user")
                if skill is None or skill.broken:
                    raise ValueError("Invalid Skill: " + (skill.broken_reason if skill else "missing SKILL.md"))
                name = skill.name
                if not _SKILL_NAME.fullmatch(name) or name in RESERVED_BUILTIN_SKILL_NAMES:
                    raise ValueError("Skill name is invalid or reserved by a bundled Skill")
                target = self._skill_root(scope) / name
                if target.exists():
                    raise ValueError("Skill already exists in this scope; existing files are preserved")
                if any(row["name"] == name and row["scope"] == scope
                       and row["workspace"] == self._workspace(scope) for row in data["skills"]):
                    raise ValueError("Skill is already registered in this scope; uninstall it before reinstalling")
                target.parent.mkdir(parents=True, exist_ok=True)
                record = {"name": name, "scope": scope, "workspace": self._workspace(scope),
                          "path": str(target), "source": str(path)}
                try:
                    await asyncio.to_thread(_copy_package, path, target)
                    data["skills"].append(record)
                    await asyncio.to_thread(write_json, self.path, data)
                except BaseException:
                    await asyncio.to_thread(shutil.rmtree, target, ignore_errors=True)
                    raise
            else:
                record = self._find(data["skills"], name, scope)
                target = Path(record["path"])
                if target != self._skill_root(scope) / name or target.is_symlink():
                    raise ValueError("Skill installation no longer belongs to this scope")
                retired = target.parent.parent / "terminal-skill-removals" / uuid4().hex
                retired.parent.mkdir(parents=True, exist_ok=True)
                try:
                    await asyncio.to_thread(target.rename, retired)
                except FileNotFoundError:
                    if target.exists():
                        raise
                    retired = None
                try:
                    data["skills"] = [row for row in data["skills"] if not (
                        row["name"] == name and row["scope"] == scope
                        and row["workspace"] == record["workspace"]
                    )]
                    await asyncio.to_thread(write_json, self.path, data)
                except BaseException:
                    if retired is not None:
                        await asyncio.to_thread(retired.rename, target)
                    raise
                if retired is not None:
                    cleanup_errors = await _cleanup_committed_directory(retired)
        runtime = await self.bind_skills(session) if session is not None else {"available": False, "reason": "Reloads on next session"}
        if action == "uninstall" and session is not None:
            from .skill_dependencies import SkillDependencyError

            skills = session.agent.skill_runtime
            names = tuple(dict.fromkeys([*(row["name"] for row in skills.log_records()), *skills.selected_names]))
            validation = await skills.avalidate_references(names, allow_stale=False)
            removed_path = str(target / "SKILL.md")
            removed = {row["name"] for row in skills.log_records() if row.get("path") == removed_path}
            removed.update(key for key, value in validation.references.items() if isinstance(value, SkillDependencyError))
            for removed_name in sorted(removed):
                await asyncio.to_thread(session.agent.deactivate_skill_instructions, removed_name)
        return {"action": action, "name": name, "scope": scope, "path": str(target),
                "restart_required": False, "runtime": runtime,
                "committed": True, "cleanup_errors": cleanup_errors}


__all__ = ["ExtensionRegistry"]
