"""plugin/, Stenny's Claude plugin for Claude's directory (Cowork and Claude Code): what the directory's checks ask
for (claude.com/docs/plugins/pre-submission-checklist), and that it stays in step with Stenny and its extension."""

import asyncio
import json
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin"


def manifest() -> dict:
    return json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))


def test_the_manifest_names_stenny_at_stennys_version():
    m = manifest()
    # the plugin's permanent name: never change it once it's listed
    assert m["name"] == "stenny" and m["displayName"] == "Stenny"
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert m["version"] == version, "raise plugin.json's version with Stenny's (the directory needs a new one per release)"
    assert m["description"] and m["author"]["name"] and m["license"] == "MIT"
    assert (PLUGIN / m["icon"]).is_file()
    for key in ("homepage", "documentationUrl", "supportUrl", "privacyPolicyUrl"):
        assert m[key].startswith("https://")
    # the manifest and the listing's icon in .claude-plugin/, where the directory looks for it
    assert sorted(p.name for p in (PLUGIN / ".claude-plugin").iterdir()) == ["icon.png", "plugin.json"]
    assert m["icon"] == "./.claude-plugin/icon.png"


def test_the_server_is_the_shared_starter_run_by_node():
    """A file in the plugin started with plain arguments (no shell, no npx, no .mcpb): what the directory passes
    without holding it for a reviewer. The same starter goes into Stenny.mcpb (connector/build.sh)."""
    servers = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {"stenny": {"command": "node", "args": ["${CLAUDE_PLUGIN_ROOT}/server/index.js"]}}
    assert (PLUGIN / "server/index.js").is_file()
    build = (ROOT / "connector/build.sh").read_text(encoding="utf-8")
    assert "cp plugin/server/index.js" in build and "cp plugin/.claude-plugin/icon.png" in build


def test_readme_and_license():
    readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
    prose = re.sub(r"```.*?```", "", readme, flags=re.S)
    assert len(prose.split()) >= 40  # the directory's minimum; it's the listing's description
    assert (PLUGIN / "LICENSE").read_text(encoding="utf-8") == (ROOT / "LICENSE").read_text(encoding="utf-8")
    # every tool the connector has is named, and nothing it doesn't have (the README is what reviewers read)
    tools = set(re.findall(r'"name": "([a-z_]+)"', (ROOT / "connector/manifest.json").read_text(encoding="utf-8")))
    tools -= {"stenny", "study"}
    named = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", readme))
    assert named == tools


def test_extension_and_plugin_list_the_same_tools():
    from mcp import Client

    from stenny.mcp_server import build

    async def names():
        async with Client(build()) as client:
            return {t.name for t in (await client.list_tools()).tools}

    ext = json.loads((ROOT / "connector/manifest.json").read_text(encoding="utf-8"))
    assert {t["name"] for t in ext["tools"]} == asyncio.run(names())


def test_the_study_skill():
    text = (PLUGIN / "skills/study/SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert front and re.search(r"^description: \S", front.group(1), re.M)
    assert "$ARGUMENTS" in text


def test_files_the_directory_accepts():
    """No symlinks or system files, names that work on Windows and macOS, small text files: of what git has, which
    is what the directory gets."""
    bad_names = re.compile(r'[<>:"|?*\\]|[ .]$|^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$', re.I)
    listed = subprocess.run(["git", "ls-files", "--", "plugin"], cwd=ROOT, capture_output=True, text=True, check=True)
    files = [ROOT / line for line in listed.stdout.splitlines()]
    assert len(files) < 512
    for p in files:
        assert not p.is_symlink(), p
        assert p.name not in {".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX"}, p
        assert not bad_names.search(p.name), p
        if p.is_file():
            limit = 5 * 1024 * 1024 if p.suffix in {".png", ".jpg", ".svg"} else 256 * 1024
            assert p.stat().st_size < limit, p
