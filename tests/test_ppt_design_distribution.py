"""Check the built-in files against the release and its npm lock."""

from hashlib import sha256
import json
import os
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
DESIGN = REPO / "box_agent/skills/presentation-design"
DSL = DESIGN / "skills/sn-ppt-dsl"


def test_bundled_files_match_the_release_except_for_declared_changes():
    source = json.loads((DESIGN / "source.json").read_bytes())
    manifest = (REPO / "tests/fixtures/ppt_design_0_6_8_release.json").read_bytes()
    assert sha256(manifest).hexdigest() == source["release_manifest_sha256"]
    release = json.loads(manifest)
    assert release["version"] == source.get("upstream_version", source["version"])
    aliases = source["skill_names"]
    assert len(set(aliases.values())) == len(aliases)
    omitted = set(source["omitted_upstream_files"])
    assert omitted <= release["files"].keys()

    expected = set()
    changed = set()
    for name, digest in release["files"].items():
        path = Path(name)
        if path.parts[0] != "modules" or {"node_modules", "licenses"}.intersection(path.parts) or name in omitted:
            continue
        relative = Path("skills", aliases[path.parts[1]], *path.parts[2:])
        expected.add(relative)
        data = (DESIGN / relative).read_bytes()
        if sha256(data).hexdigest() != digest and b"\0" not in data:
            # Private module names are mapped on integration. Git can check text out as CRLF.
            data = data.replace(b"\r\n", b"\n")
            for upstream, builtin in aliases.items():
                data = data.replace(builtin.encode(), upstream.encode())
        if sha256(data).hexdigest() != digest:
            changed.add(relative.as_posix())
    assert changed == set(source["integration_overrides"])

    bundled = set()
    for root, directories, files in os.walk(DESIGN / "skills"):
        directories[:] = [d for d in directories if d not in {"node_modules", "__pycache__", "tests", ".pytest_cache"}]
        bundled.update((Path(root) / f).relative_to(DESIGN) for f in files if f != ".DS_Store")
    assert bundled == expected


def test_renderer_dependencies_are_locked():
    manifest = json.loads((DSL / "package.json").read_bytes())
    packages = json.loads((DSL / "package-lock.json").read_bytes())["packages"]
    assert manifest["dependencies"] == packages[""]["dependencies"]
    for name in manifest["dependencies"]:
        assert f"node_modules/{name}" in packages
