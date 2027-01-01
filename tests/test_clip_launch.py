"""Windows CLI launches keep outside text off .cmd and .bat command lines."""

import os
from pathlib import Path

import pytest

from hailports.clip import hops, launch
from hailports.clip.lookups import CrmProvider, direct_sf_prefix, note_sf_wrapper
import hailports.clip.lookups as lookups

SCREEN = (
    "Casey North 9:14 AM\n"
    "Hi @Ada / @Bea the asset is created already in crm "
    "/lightning/r/Asset/02i000000000001AAA/view"
)


INSTALLER_CMD = """@echo off
setlocal enableextensions

set SF_BINPATH=%~dp0\\sf.cmd
if exist "%LOCALAPPDATA%\\sf\\client\\bin\\sf.cmd" (
 "%LOCALAPPDATA%\\sf\\client\\bin\\sf.cmd" %*
) else (
 "%~dp0\\..\\client\\bin\\node.exe" --no-deprecation "%~dp0\\..\\client\\bin\\run" %*
)
"""

TARBALL_CMD = """@echo off
setlocal enableextensions

if not "%SF_REDIRECTED%"=="1" if exist "%LOCALAPPDATA%\\sf\\client\\bin\\sf.cmd" (
 set SF_REDIRECTED=1
 "%LOCALAPPDATA%\\sf\\client\\bin\\sf.cmd" %*
 goto:EOF
)

if not defined SF_BINPATH set SF_BINPATH="%~dp0sf.cmd"

if exist "%~dp0..\\bin\\node.exe" (
 "%~dp0..\\bin\\node.exe" --no-deprecation "%~dp0..\\bin\\run" %*
) else if exist "%LOCALAPPDATA%\\oclif\\node\\node-22.exe" (
 "%LOCALAPPDATA%\\oclif\\node\\node-22.exe" --no-deprecation "%~dp0..\\bin\\run" %*
) else (
 node --no-deprecation "%~dp0..\\bin\\run" %*
)
"""


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def test_installer_sf_cmd_uses_bundled_node_and_run(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    root = tmp_path / "sf"
    cmd = root / "bin" / "sf.cmd"
    cmd.parent.mkdir(parents=True)
    cmd.write_text(INSTALLER_CMD, encoding="utf-8")
    node = _touch(root / "client" / "bin" / "node.exe")
    script = _touch(root / "client" / "bin" / "run")
    monkeypatch.setattr(lookups.shutil, "which", lambda name: None)
    prefix = direct_sf_prefix(str(cmd))
    assert prefix == [str(node), "--no-deprecation", str(script)]
    assert all(not part.lower().endswith((".cmd", ".bat")) for part in prefix)


def test_tarball_sf_cmd_uses_bundled_node_beside_run(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    root = tmp_path / "cli"
    cmd = root / "bin" / "sf.cmd"
    cmd.parent.mkdir(parents=True)
    cmd.write_text(TARBALL_CMD, encoding="utf-8")
    node = _touch(root / "bin" / "node.exe")
    script = _touch(root / "bin" / "run")
    prefix = direct_sf_prefix(str(cmd))
    assert prefix == [str(node), "--no-deprecation", str(script)]


def test_installer_handover_is_followed_once(tmp_path, monkeypatch):
    local = tmp_path / "local"
    client_cmd = local / "sf" / "client" / "bin" / "sf.cmd"
    client_cmd.parent.mkdir(parents=True)
    client_cmd.write_text(TARBALL_CMD, encoding="utf-8")
    node = _touch(local / "sf" / "client" / "bin" / "node.exe")
    script = _touch(local / "sf" / "client" / "bin" / "run")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    outer = tmp_path / "Program Files" / "sf" / "bin" / "sf.cmd"
    outer.parent.mkdir(parents=True)
    outer.write_text(INSTALLER_CMD, encoding="utf-8")
    prefix = direct_sf_prefix(str(outer))
    assert prefix == [str(node), "--no-deprecation", str(script)]


def test_handover_loop_is_refused(tmp_path, monkeypatch):
    local = tmp_path / "local"
    client = local / "sf" / "client" / "bin" / "sf.cmd"
    client.parent.mkdir(parents=True)
    outer = tmp_path / "install" / "bin" / "sf.cmd"
    outer.parent.mkdir(parents=True)
    outer.write_text(INSTALLER_CMD, encoding="utf-8")
    client.write_text(
        '@echo off\r\nif exist "%LOCALAPPDATA%\\sf\\client\\bin\\sf.cmd" (\r\n'
        ' "%LOCALAPPDATA%\\sf\\client\\bin\\sf.cmd" %*\r\n)\r\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    with pytest.raises(ValueError, match="sf wrapper"):
        direct_sf_prefix(str(outer))


def test_unknown_sf_cmd_stays_refused(tmp_path):
    cmd = tmp_path / "sf.cmd"
    cmd.write_text("@echo off\r\necho hi\r\n", encoding="utf-8")
    with pytest.raises(ValueError, match="sf wrapper"):
        direct_sf_prefix(str(cmd))


def test_refused_lookup_logs_one_line_without_the_query(tmp_path, capsys):
    lookups._SF_NOTED = False
    cmd = tmp_path / "sf.cmd"
    cmd.write_text("@echo off\r\necho hi\r\n", encoding="utf-8")
    crm = CrmProvider(which=lambda: str(cmd))
    hostile = SCREEN + "\ncasey@example.test' & calc.exe"
    assert crm.facts(hostile, __import__("time").monotonic() + 5) == ""
    err = capsys.readouterr().err
    assert err.count("CRM lookup skipped:") == 1
    assert "calc.exe" not in err
    assert "casey@" not in err
    note_sf_wrapper(ValueError("sf wrapper"))
    assert capsys.readouterr().err == ""


def test_mac_claude_argv_still_carries_the_prompt():
    argv = hops.claude_argv("/usr/bin/claude", "rules", "hello thread")
    assert argv[-1] == "hello thread"
    assert "--system-prompt" in argv
    cursor = hops.cursor_argv("/usr/bin/agent", "hello thread")
    assert cursor[-1] == "hello thread"
    grok = hops.grok_argv("/usr/bin/grok", "hello thread")
    assert "hello thread" in grok


def test_windows_launches_keep_outside_text_off_argv(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "on_windows", lambda: True)
    claude = tmp_path / "claude.exe"
    claude.write_text("", encoding="utf-8")
    argv, payload = hops.claude_windows_launch([str(claude)], "system rules", "user thread & calc", str(tmp_path))
    assert payload == b"user thread & calc"
    assert "user thread" not in " ".join(argv)
    assert "--system-prompt-file" in argv
    assert "system rules" not in " ".join(argv)
    grok = tmp_path / "grok.exe"
    grok.write_text("", encoding="utf-8")
    gargv = hops.grok_windows_launch([str(grok)], "grok thread | more", str(tmp_path))
    assert "grok thread" not in " ".join(gargv)
    assert "--prompt-file" in gargv
    agent = tmp_path / "agent.cmd"
    agent.write_text("@echo off\r\n", encoding="utf-8")
    with pytest.raises(hops.ModelOffline):
        hops.cursor_launch(str(agent), "cursor thread")


def test_windows_command_line_limit_fails_the_hop(monkeypatch):
    monkeypatch.setattr(launch, "on_windows", lambda: True)
    with pytest.raises(launch.LaunchRefused, match="too long"):
        launch.guard_start(["C:\\agent.exe", "x" * 33000], outside=True)


def test_windows_batch_helper_is_refused(monkeypatch):
    monkeypatch.setattr(launch, "on_windows", lambda: True)
    with pytest.raises(launch.LaunchRefused):
        launch.helper_command("C:\\notes\\lookup.cmd")
    assert launch.helper_command("/usr/bin/lookup") == ["/usr/bin/lookup"]


def _npm_cmd(folder: Path, target: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    node = folder / "node"
    node.write_text("", encoding="utf-8")
    cmd = folder / "sf.cmd"
    cmd.write_text('@echo off\r\n"%dp0%\\node" "%dp0%\\' + target + '" %*\r\n', encoding="utf-8")
    return cmd


def test_npm_js_target_is_read_from_the_cmd(tmp_path):
    root = tmp_path / "npm"
    script = root / "node_modules" / "@example" / "cli" / "bin" / "run.js"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    cmd = _npm_cmd(root, "node_modules\\@example\\cli\\bin\\run.js")
    prefix = direct_sf_prefix(str(cmd))
    assert prefix[1] == str(script.resolve())
    assert not prefix[0].lower().endswith((".cmd", ".bat"))


def test_npm_extensionless_run_is_read_from_the_cmd(tmp_path):
    root = tmp_path / "npm"
    script = root / "node_modules" / "@example" / "cli" / "bin" / "run"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    cmd = _npm_cmd(root, "node_modules\\@example\\cli\\bin\\run")
    prefix = direct_sf_prefix(str(cmd))
    assert prefix[1] == str(script.resolve())


def test_cmd_target_outside_the_folder_is_refused(tmp_path):
    root = tmp_path / "npm"
    outside = tmp_path / "outside" / "run.js"
    outside.parent.mkdir()
    outside.write_text("", encoding="utf-8")
    cmd = _npm_cmd(root, "..\\outside\\run.js")
    with pytest.raises(ValueError, match="sf wrapper"):
        direct_sf_prefix(str(cmd))


def test_cmd_missing_target_is_refused(tmp_path):
    root = tmp_path / "npm"
    cmd = _npm_cmd(root, "node_modules\\@example\\cli\\bin\\run.js")
    with pytest.raises(ValueError, match="sf wrapper"):
        direct_sf_prefix(str(cmd))


def test_hostile_query_never_reaches_a_cmd(tmp_path):
    root = tmp_path / "npm"
    script = root / "node_modules" / "@example" / "cli" / "bin" / "run.js"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    cmd = _npm_cmd(root, "node_modules\\@example\\cli\\bin\\run.js")
    seen = []

    def run(argv, timeout):
        seen.append(list(argv))
        return __import__("subprocess").CompletedProcess(
            argv, 0, '{"status":0,"result":{"records":[],"totalSize":0,"done":true}}', ""
        )

    hostile = "casey@example.test' & calc.exe | more ^ %PATH%"
    crm = CrmProvider(run=run, which=lambda: str(cmd))
    crm._call(
        ["sf", "data", "query", "--query", "SELECT Id FROM Contact WHERE Email = '" + hostile.replace("'", "\\'") + "'", "--json"],
        __import__("time").monotonic() + 5,
    )
    assert seen
    for argv in seen:
        assert all(not str(part).lower().endswith((".cmd", ".bat")) for part in argv)
        assert any("PATH" in str(part) or "calc.exe" in str(part) for part in argv)


def test_node_wrapper_resolves_without_starting_cmd(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "on_windows", lambda: True)
    folder = tmp_path / "cli"
    folder.mkdir()
    node = _touch(folder / "node.exe")
    script = folder / "index.js"
    script.write_text("console.log(1)\n", encoding="utf-8")
    cmd = folder / "agent.cmd"
    cmd.write_text('@echo off\r\n"%~dp0node.exe" "%~dp0index.js" %*\r\n', encoding="utf-8")
    assert launch.resolve_cli(str(cmd)) == [str(node), str(script)]
    monkeypatch.setattr(hops, "_bin_ok", lambda binary: True)
    argv = hops.cursor_launch(str(cmd), "hello & calc")
    assert argv[0] == str(node)
    assert not argv[0].lower().endswith(".cmd")
    assert argv[-1] == "hello & calc"
