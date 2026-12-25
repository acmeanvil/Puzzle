"""Coding-agent CLIs as the agent's engine (ADR 0115), on streams recorded from Claude
Code 2.1.325 (tests/data/cli_agents/claude_code, paths and settings taken out) replayed
by a stand-in program, so no CLI or account is needed."""

from __future__ import annotations

import ast
import dataclasses
import json
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

from puzzle.agent import cli_agents
from puzzle.agent.cli_agents import CliAgent, CliError, Server

DATA = Path(__file__).parent / "data" / "cli_agents"
FAKE = [sys.executable, str(DATA / "fake_cli.py")]
PUZZLE = Server("puzzle", ("puzzle", "mcp", "PROJECT", "--engine"), {"PUZZLE_X": "1"})


def _stream(tmp_path, name: str, edit=None) -> Path:
    """A recorded stream, optionally edited line by line (`edit` returns the event or
    None to drop it)."""
    lines = (DATA / "claude_code" / name).read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    if edit:
        events = [e for e in (edit(e) for e in events) if e is not None]
    path = tmp_path / f"stream-{name}"
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return path


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Ask a CliAgent whose CLI replays `stream`; the events, the reply or error, and
    what the CLI was given."""
    record = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_RECORD", str(record))

    def go(stream: Path, servers=(PUZZLE,), session="", stop=None, attachments=(),
           pause=0.0, **kw):  # fmt: skip
        monkeypatch.setenv("FAKE_STREAM", str(stream))
        monkeypatch.setenv("FAKE_PAUSE", str(pause))
        agent = CliAgent("claude-code", servers, tmp_path / "work", program=FAKE,
                         session=session, **kw)  # fmt: skip
        events = []
        try:
            out = agent.ask("how many studies?", events.append, stop=stop,
                            attachments=attachments,
                            server_env={"PUZZLE_AGENT_TURN": "t1"})  # fmt: skip
        except CliError as exc:
            out = exc
        given = json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
        return agent, events, out, given

    return go


def test_a_turn_is_read_as_it_streams(run, tmp_path):
    agent, events, reply, given = run(_stream(tmp_path, "answer.jsonl"), model="sonnet",
                                      system="be brief")  # fmt: skip
    assert reply == "Conduction, Tip load, Modes"
    kinds = [e.kind for e in events]
    assert "delta" in kinds and kinds.index("tool_call") < kinds.index("tool_result")
    call = next(e for e in events if e.kind == "tool_call")
    assert call.text == "outline" and call.data == {"arguments": {}, "server": "puzzle"}
    result = next(e for e in events if e.kind == "tool_result")
    assert result.data["name"] == "outline" and "Cantilever" in result.text
    assert agent.session == "10034e92-0d63-49c8-911f-699f974b6719"
    assert agent.usage["cost_usd"] == pytest.approx(0.0348594, abs=1e-6)
    assert agent.usage["output"] == 49 and events[-1].kind == "usage"
    # what holds it to Puzzle's tools (ADR 0115 decision 3, measured on 2.1.325)
    argv = given["argv"]
    assert argv[argv.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in argv and "-p" in argv
    assert argv[argv.index("--allowedTools") + 1] == "mcp__puzzle"
    assert argv[argv.index("--setting-sources") + 1] == "project"
    assert json.loads(argv[argv.index("--settings") + 1]) == {"autoMemoryEnabled": False}
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--append-system-prompt") + 1] == "be brief"
    assert "--resume" not in argv
    assert given["env"] == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    assert Path(given["cwd"]) == tmp_path / "work"  # its own folder, never the project
    assert given["mcp"] == {"mcpServers": {"puzzle": {
        "type": "stdio", "command": "puzzle", "args": ["mcp", "PROJECT", "--engine"],
        "env": {"PUZZLE_X": "1", "PUZZLE_AGENT_TURN": "t1"}}}}  # fmt: skip
    sent = json.loads(given["stdin"])
    assert sent["type"] == "user" and sent["message"]["content"][-1] == {
        "type": "text", "text": "how many studies?"}  # fmt: skip


def test_the_session_continues_and_attachments_go_in_the_message(run, tmp_path):
    from puzzle.agent.attachments import from_image, from_text

    files = [from_image(b"\x89PNG", "view.png"), from_text("a, b", "t.csv")]
    _, _, _, given = run(_stream(tmp_path, "answer.jsonl"), session="abc", attachments=files)
    argv = given["argv"]
    assert argv[argv.index("--resume") + 1] == "abc"
    content = json.loads(given["stdin"])["message"]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/png"
    assert content[1]["type"] == "text" and '<file name="t.csv">' in content[1]["text"]


def test_a_tool_not_the_servers_stops_the_turn_before_it_runs(run, tmp_path):
    def more_tools(e):
        if e.get("subtype") == "init":
            e["tools"] = [*e["tools"], "Bash"]
        return e

    _, _, out, _ = run(_stream(tmp_path, "answer.jsonl", more_tools))
    assert isinstance(out, CliError) and out.code == "cli_tools" and "Bash" in str(out)

    def other_server(e):
        if e.get("subtype") == "init":
            e["mcp_servers"] = [*e["mcp_servers"], {"name": "mail", "status": "connected"}]
        return e

    _, _, out, _ = run(_stream(tmp_path, "answer.jsonl", other_server))
    assert isinstance(out, CliError) and out.code == "cli_tools" and "mail" in str(out)


def test_a_call_to_a_tool_it_was_not_given_stops_the_turn(run, tmp_path):
    """Asked to "remember" something, Sonnet 5.5 called Claude Code's Write (its
    auto-memory) though no such tool was listed; now auto-memory is off as well."""

    def write(e):
        if e.get("type") == "assistant":
            for block in e["message"]["content"]:
                if block.get("type") == "tool_use":
                    block["name"] = "Write"
        return e

    _, events, out, _ = run(_stream(tmp_path, "answer.jsonl", write))
    assert isinstance(out, CliError) and out.code == "cli_tools" and "Write" in str(out)
    assert not any(e.kind == "tool_call" for e in events)


def test_a_server_tool_called_without_its_prefix_is_let_through(run, tmp_path):
    """The CLI refuses a bare `schema` as unknown and the model asks again with the
    prefix (recorded): nothing ran, so the turn goes on."""
    _, events, reply, _ = run(_stream(tmp_path, "proposal_misprefixed.jsonl"))
    assert isinstance(reply, str) and "Free modes" in reply
    calls = [e.text for e in events if e.kind == "tool_call"]
    assert calls == ["outline", "schema", "propose"]


def test_a_server_that_did_not_start_is_said(run, tmp_path):
    def failed(e):
        if e.get("subtype") == "init":
            e["mcp_servers"][0]["status"] = "failed"
        return e

    _, _, out, _ = run(_stream(tmp_path, "answer.jsonl", failed))
    assert isinstance(out, CliError) and out.code == "cli_server"


def test_the_clis_errors_have_codes(run, tmp_path):
    _, events, out, _ = run(_stream(tmp_path, "unknown_model.jsonl"))
    assert isinstance(out, CliError) and out.code == "cli_error"
    assert "no-such-model" in str(out) and events[-1].kind == "error"

    def signed_out(e):
        if e.get("type") == "assistant":
            e["error"] = "authentication_failed"
        if e.get("type") == "result":
            e["result"] = "Not logged in. Please run /login"
        return e

    _, _, out, _ = run(_stream(tmp_path, "unknown_model.jsonl", signed_out))
    assert isinstance(out, CliError) and out.code == "cli_signin"
    # an older session id is kept even when the turn fails, so the next one resumes
    agent, _, _, _ = run(_stream(tmp_path, "unknown_model.jsonl"), session="old")
    assert agent.session == "f39e50cc-cfdd-4adb-904d-3ab70c5e81e1"


def test_stop_ends_the_turn(run, tmp_path):
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    _, _, out, _ = run(_stream(tmp_path, "answer.jsonl"), stop=stop, pause=0.5)
    assert isinstance(out, CliError) and out.code == "stopped"
    assert time.monotonic() - started < 6


def test_two_servers_are_held_to_their_own_tools(run, tmp_path):
    """Clay passes its own server beside Puzzle's (ADR 0115 decision 7)."""
    clay = Server("clay", ("clay", "mcp"))

    def both(e):
        if e.get("subtype") == "init":
            e["tools"] = [*e["tools"], "mcp__clay__sketch"]
            e["mcp_servers"] = [*e["mcp_servers"], {"name": "clay", "status": "connected"}]
        return e

    _, _, reply, given = run(_stream(tmp_path, "answer.jsonl", both), servers=(PUZZLE, clay))
    assert reply == "Conduction, Tip load, Modes"
    argv = given["argv"]
    assert argv[argv.index("--allowedTools") + 1] == "mcp__puzzle,mcp__clay"
    assert set(given["mcp"]["mcpServers"]) == {"puzzle", "clay"}
    _, _, out, _ = run(_stream(tmp_path, "answer.jsonl", both), servers=(PUZZLE,))
    assert isinstance(out, CliError) and out.code == "cli_tools"  # clay wasn't named here
    with pytest.raises(ValueError):
        CliAgent("claude-code", [PUZZLE, PUZZLE], tmp_path)
    with pytest.raises(ValueError):
        Server("my server", ("x",))


def test_a_missing_cli_is_said_and_one_off_path_is_found(tmp_path, monkeypatch):
    with pytest.raises(CliError) as caught:
        CliAgent("claude-code", [PUZZLE], tmp_path, program=str(tmp_path / "no")).ask("hi")
    assert caught.value.code == "cli_missing"
    assert cli_agents.older("2.0.9", "2.1.325") and not cli_agents.older("2.2.0", "2.1.325")
    # agy's installer puts it in %LOCALAPPDATA%\agy\bin, not always on PATH
    folder = tmp_path / "agy" / "bin"
    folder.mkdir(parents=True)
    program = folder / ("agy.bat" if sys.platform == "win32" else "agy")
    program.write_text("#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    held = dataclasses.replace(cli_agents.CLIS["antigravity"], places=(str(folder),))
    monkeypatch.setitem(cli_agents.CLIS, "antigravity", held)
    assert Path(cli_agents.find("antigravity")).parent == folder


# --- Antigravity (decision 8): its tools stay listed; rules, its own folder, the watch -


@pytest.fixture
def agy(tmp_path, monkeypatch):
    """Ask an Antigravity CliAgent whose CLI replays a recorded `agy` 1.5.30 stream."""
    record = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_RECORD", str(record))

    def go(name: str | Path, session="", **kw):
        monkeypatch.setenv("FAKE_STREAM", str(DATA / "antigravity" / name))  # a Path stays
        monkeypatch.setenv("FAKE_PAUSE", "0")
        agent = CliAgent("antigravity", [PUZZLE], tmp_path / "work", program=FAKE,
                         session=session, **kw)  # fmt: skip
        events = []
        try:
            out = agent.ask("how many studies?", events.append,
                            server_env={"PUZZLE_AGENT_TURN": "t1"})  # fmt: skip
        except CliError as exc:
            out = exc
        given = json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
        return agent, events, out, given

    return go


def test_antigravity_is_held_by_its_rules_and_its_own_folder(agy, tmp_path):
    agent, events, reply, given = agy("answer.jsonl", model="gemini-4-neon-medium",
                                      system="be brief")  # fmt: skip
    assert reply == "Conduction, Tip load, Modes"
    assert agent.session == "abbc8938-fa81-4e60-9d2e-77bbf5f6cdad" and not agent.reached
    call = next(e for e in events if e.kind == "tool_call")
    assert call.text == "outline" and call.data["server"] == "puzzle"
    result = next(e for e in events if e.kind == "tool_result")
    assert "Cantilever" in result.data["content"]
    argv = given["argv"]
    message = argv[argv.index("-p") + 1]
    assert message.startswith("<instructions>\nbe brief") and message.endswith(
        "how many studies?")  # no flag for a system prompt: said at the start  # fmt: skip
    assert argv[argv.index("--model") + 1] == "gemini-4-neon-medium"
    assert "--disable-slash-commands" in argv and "--conversation" not in argv
    rules = given["settings"]["permissions"]
    assert {"read_file(*)", "write_file(*)", "command(*)", "read_url(*)",
            "execute_url(*)"} <= set(rules["deny"])  # fmt: skip
    assert rules["allow"] == ["mcp(puzzle/*)"]
    assert given["mcp"] == {"mcpServers": {"puzzle": {
        "command": "puzzle", "args": ["mcp", "PROJECT", "--engine"],
        "env": {"PUZZLE_X": "1", "PUZZLE_AGENT_TURN": "t1"}}}}  # fmt: skip
    assert Path(given["cwd"]) == tmp_path / "work"
    _, _, _, again = agy("answer.jsonl", session="abbc", system="be brief")
    argv = again["argv"]
    assert argv[argv.index("--conversation") + 1] == "abbc"
    assert argv[argv.index("-p") + 1] == "how many studies?"  # said once already


def test_a_refused_step_goes_on_and_one_that_ran_stops_the_turn(agy):
    """A read its rules refuse read nothing: the turn goes on. search_web, which no rule
    names, stops it as it starts, and is kept so the conversation isn't carried on."""
    agent, events, reply, _ = agy("refused_read.jsonl")
    assert reply == "Conduction, Tip load, Modes" and not agent.reached
    assert any(e.kind == "status" and "refused" in e.text for e in events)
    agent, events, out, _ = agy("web_search.jsonl")
    assert isinstance(out, CliError) and out.code == "cli_tools"
    assert agent.reached == "search_web"
    assert not [e for e in events if e.kind == "tool_result"]  # stopped before it was used


def test_a_call_to_another_server_stops_an_antigravity_turn(agy, tmp_path):
    def elsewhere(e):
        s = e.get("step_update") or {}
        if s.get("step_type") == "tool":
            s["tool_info"]["parameters"]["ServerName"] = "github"
        return e

    lines = (DATA / "antigravity" / "answer.jsonl").read_text(encoding="utf-8").splitlines()
    edited = tmp_path / "elsewhere.jsonl"
    edited.write_text("".join(json.dumps(elsewhere(json.loads(x))) + "\n" for x in lines
                              if x.strip()), encoding="utf-8")  # fmt: skip
    agent, _, out, _ = agy(edited)
    assert isinstance(out, CliError) and out.code == "cli_tools"
    assert agent.reached == "call_mcp_tool on github"


def test_the_engine_imports_nothing_of_puzzles():
    """Clay uses it as it is (ADR 0115 decision 7)."""
    tree = ast.parse(Path(cli_agents.__file__).read_text(encoding="utf-8"))
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not [n for n in names if n.split(".")[0] == "puzzle"]


# --- Puzzle's side: the engine for a project, `puzzle mcp --engine`, `puzzle ask` -------


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "cantilever"
    shutil.copytree(Path(__file__).parents[1] / "examples" / "cantilever", root,
                    ignore=shutil.ignore_patterns("results", ".puzzle", "versions"))  # fmt: skip
    return root


def test_a_projects_cli_engine_keeps_its_chat_and_session(project, tmp_path, monkeypatch):
    from puzzle.agent import chats
    from puzzle.agent.engines import CliEngine, chat_folder

    record = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_RECORD", str(record))
    monkeypatch.setenv("FAKE_STREAM", str(_stream(tmp_path, "answer.jsonl")))
    engine = CliEngine(project, "claude-code", model="sonnet", program=FAKE, keep=True)
    assert engine.ask("how many studies?", context="<context>Tip load</context>") == (
        "Conduction, Tip load, Modes")  # fmt: skip
    given = json.loads(record.read_text(encoding="utf-8"))
    command = given["mcp"]["mcpServers"]["puzzle"]
    assert command["command"] == sys.executable
    assert command["args"][:4] == ["-m", "puzzle.cli", "mcp", str(project.resolve())]
    assert "--engine" in command["args"] and "--images" not in command["args"]
    assert command["env"]["PUZZLE_AGENT_TURN"] == engine.turn_id
    # resolved: the CLI's own getcwd() on macOS says /private/var for /var
    assert Path(given["cwd"]).resolve() == chat_folder(project, engine.chat.id).resolve()
    assert project.resolve() not in Path(given["cwd"]).parents
    assert json.loads(given["stdin"])["message"]["content"][-1]["text"].startswith("<context>")
    kept = chats.load(project, engine.chat.id)
    assert kept.session == "10034e92-0d63-49c8-911f-699f974b6719"
    assert kept.provider == "cli:claude-code" and kept.messages[-1]["text"].startswith("Cond")
    assert engine.tokens["output"] == 49 and engine.cost > 0
    engine.ask("and again")
    argv = json.loads(record.read_text(encoding="utf-8"))["argv"]
    assert argv[argv.index("--resume") + 1] == kept.session


def test_a_cli_turns_events_are_the_built_in_agents(project, tmp_path, monkeypatch):
    """The panel shows a CLI turn as its own (ADR 0115 step 2): calls and results in
    words, a proposal as an event (its id read from the whole result, not the 400
    characters shown), and the turn recorded for Undo this turn."""
    from puzzle.agent.engines import CliEngine

    monkeypatch.setenv("FAKE_RECORD", str(tmp_path / "record.json"))
    monkeypatch.setenv("FAKE_STREAM", str(_stream(tmp_path, "proposal_misprefixed.jsonl")))
    engine = CliEngine(project, "claude-code", program=FAKE)
    events = []
    engine.ask("rename Modes to Free modes", events.append)
    calls = [e for e in events if e.kind == "tool_call"]
    assert [c.text for c in calls] == ["outline", "schema", "propose"]
    assert all(c.data["words"] for c in calls) and calls[0].data["words"] != "outline"
    results = [e for e in events if e.kind == "tool_result"]
    assert results and all("words" in r.data and "rows" in r.data for r in results)
    proposed = [e for e in events if e.kind == "proposal"]
    assert [p.data["id"] for p in proposed] == ["6bbd43d0"]
    assert proposed[0].data["turn"] == engine.turn_id
    assert engine.chat.turns[-1]["proposals"] == ["6bbd43d0"]
    assert engine.chat.messages[0]["turn"] == engine.turn_id
    assert engine.where() == "its default model · Claude Code"


def test_the_engine_is_chosen_from_the_model_menu(tmp_path, monkeypatch):
    from puzzle.agent import engines
    from puzzle.agent.settings import ModelChoice, choose_cli, choose_model, load_settings

    choose_cli("claude-code", "opus")
    s = load_settings()
    assert (s.engine, s.cli.agent, s.cli.model) == ("cli", "claude-code", "opus")
    choose_model(ModelChoice("anthropic", "claude-sonnet-5-5", True))
    assert load_settings().engine == "provider"  # a provider's model takes it back
    monkeypatch.setattr(cli_agents, "find", lambda c, p="": FAKE)
    found = dict((cid, why) for cid, _label, why in engines.available())
    assert found == {"claude-code": "", "antigravity": ""}
    shelved = dataclasses.replace(cli_agents.CLIS["antigravity"], offered=False, note="why")
    monkeypatch.setitem(cli_agents.CLIS, "antigravity", shelved)
    assert dict((c, w) for c, _l, w in engines.available())["antigravity"] == (
        "not offered yet: why")  # fmt: skip
    with pytest.raises(CliError) as caught:
        CliAgent("antigravity", [PUZZLE], tmp_path).ask("hi")
    assert caught.value.code == "cli_unavailable"
    monkeypatch.setattr(cli_agents, "find", lambda c, p="": None)
    assert "not installed" in dict((c, w) for c, _l, w in engines.available())["claude-code"]


def test_settings_agent_chooses_the_engine(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from puzzle.agent.settings import load_settings
    from puzzle.gui.settings_dialog import SettingsDialog

    QApplication.instance() or QApplication([])
    path = tmp_path / "agent.toml"
    dialog = SettingsDialog(agent_path=path)
    try:
        assert dialog.engine.currentData() == "provider" and dialog.cli_box.isHidden()
        names = [dialog.engine.itemText(i) for i in range(dialog.engine.count())]
        assert [n for n in names if "Antigravity" in n]  # offered since step 3
        dialog.engine.setCurrentIndex(dialog.engine.findData("cli:claude-code"))
        assert not dialog.cli_box.isHidden()
        dialog.cli_model.setText("opus")
        dialog.cli_files.setChecked(True)
        dialog.save()
        s = load_settings(path)
        assert (s.engine, s.cli.agent, s.cli.model, s.cli.send_files) == (
            "cli", "claude-code", "opus", True)  # fmt: skip
        again = SettingsDialog(agent_path=path)
        assert again.engine.currentData() == "cli:claude-code"
        again.engine.setCurrentIndex(again.engine.findData("provider"))
        again.save()
        assert load_settings(path).engine == "provider" and load_settings(path).cli.model == "opus"
        again.close()
    finally:
        dialog.close()


def test_the_agent_window_runs_a_cli_turn(project, tmp_path, monkeypatch):
    """The panel with Claude Code as its engine: the reply, the tools in words, the
    proposal as a card, the chip and the cost."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from puzzle.agent.engines import CliEngine
    from puzzle.commands import Actor, Session
    from puzzle.gui.window import MainWindow

    app = QApplication.instance() or QApplication([])
    made = Session(project).propose(
        [{"command": "edit", "object": "Modes", "ops": [
            {"op": "set", "path": "name", "value": "Free modes"}]}],
        Actor("agent", "claude-code"), rationale="rename")  # fmt: skip

    def real_id(e):
        for block in (e.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and "6bbd43d0" in str(block.get("content", "")):
                block["content"] = block["content"].replace("6bbd43d0", made.proposal)
        return e

    monkeypatch.setenv("FAKE_RECORD", str(tmp_path / "record.json"))
    monkeypatch.setenv("FAKE_STREAM", str(_stream(tmp_path, "proposal_misprefixed.jsonl",
                                                  real_id)))  # fmt: skip
    w = MainWindow(project)
    try:
        w.agent.cli_factory = lambda chat: CliEngine(
            project, "claude-code", model="sonnet", program=FAKE, chat=chat, keep=True
        )
        w.agent.send("rename Modes to Free modes")
        end = time.monotonic() + 60
        while w.agent.busy or w.agent.agent is None:
            app.processEvents()
            assert time.monotonic() < end, "the turn did not end"
            time.sleep(0.02)
        app.processEvents()
        assert list(w.agent.cards) == [made.proposal]  # the proposal as a card
        assert "Free modes" in w.agent.transcript.toPlainText()
        assert w.agent._chip_text() == "sonnet · Claude Code"
        assert "this chat" in w.agent.status.text()  # its cost
    finally:
        from conftest import delete_windows

        w.close()
        delete_windows(app)


def test_the_engines_server_marks_outside_text_and_keeps_pictures_local(project):
    """`puzzle mcp --engine` (ADR 0115 decision 3): render only with --images; a tool
    returning text from outside Puzzle marks the turn, so the rest are proposals."""
    import asyncio

    from puzzle.agent.mcp import build_server, engine_hooks
    from puzzle.agent.toolsets import UNTRUSTED

    server = build_server(project, "claude-code", engine=True)
    engine_hooks(server, "turn-1", images=False)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert "render" not in names and "outline" in names
    for name in UNTRUSTED & names:
        assert server._tool_manager._tools[name].fn.__wrapped__  # wrapped
    shown = build_server(project, "claude-code", engine=True)
    engine_hooks(shown, "turn-2", images=True)
    assert "render" in {t.name for t in asyncio.run(shown.list_tools())}
    assert not server.turn["untrusted"]
    server.read_untrusted()
    assert server.turn["untrusted"]


def test_long_results_come_in_pages_and_tools_are_described(project):
    """Antigravity files a long result away for a file tool it is refused, so its server
    gives every result as text, a long one in pages (decision 8)."""
    from puzzle.agent.mcp import build_server, engine_hooks

    server = build_server(project, "antigravity", engine=True)
    engine_hooks(server, "turn-1", images=False, page=300)
    tools = server._tool_manager._tools
    assert tools["outline"].fn_metadata.output_schema is None
    first = tools["outline"].fn()
    assert isinstance(first, str) and "[page 1 of " in first
    key = first.rsplit('key "', 1)[1].split('"', 1)[0]
    pages = server.pages[key]
    whole = "".join(pages)
    assert "Cantilever" in whole and len(pages[0]) == 300
    last = tools["result_page"].fn(key=key, page=len(pages))
    assert last.endswith(f"[page {len(pages)} of {len(pages)}, the last]")
    said = tools["tool_info"].fn(names=["result_total", "nothing"])  # text, like any here
    if "[page 1 of " in said:
        k = said.rsplit('key "', 1)[1].split('"', 1)[0]
        said = "".join(server.pages[k])
    described = json.loads(said)
    assert "selection" in json.dumps(described["result_total"]["arguments"])
    assert described["nothing"] == {"error": "no such tool"}


def test_an_engine_that_reached_outside_starts_afresh(project, tmp_path, monkeypatch):
    from puzzle.agent.engines import CliEngine
    from puzzle.errors import PuzzleError

    monkeypatch.setenv("FAKE_RECORD", str(tmp_path / "record.json"))
    monkeypatch.setenv("FAKE_STREAM", str(DATA / "antigravity" / "web_search.jsonl"))
    engine = CliEngine(project, "antigravity", program=FAKE)
    engine.chat.session = "earlier"
    events = []
    with pytest.raises(PuzzleError) as caught:
        engine.ask("how many studies?", on_event=events.append)
    assert caught.value.code == "cli_tools" and engine.chat.session == ""
    assert any(e.kind == "note" and "search_web" in e.text for e in events)


def test_puzzle_ask_and_agent_connect(project, tmp_path, monkeypatch, capsys):
    from puzzle import cli
    from puzzle.agent.settings import load_settings, save_settings

    s = load_settings()
    s.engine, s.cli.model = "cli", "sonnet"
    save_settings(s)
    again = load_settings()
    assert again.engine == "cli" and again.cli.model == "sonnet"
    assert again.cli.agent == "claude-code" and again.cli.send_files is False
    monkeypatch.setattr(cli_agents, "find", lambda c, p="": FAKE)
    monkeypatch.setenv("FAKE_RECORD", str(tmp_path / "record.json"))
    monkeypatch.setenv("FAKE_STREAM", str(_stream(tmp_path, "answer.jsonl")))
    assert cli.main(["ask", str(project), "how many studies?"]) == 0
    out = capsys.readouterr().out
    assert "-> outline" in out and "Conduction, Tip load, Modes" in out and "$0.0349" in out
    monkeypatch.setenv("FAKE_STREAM", str(_stream(tmp_path, "unknown_model.jsonl")))
    assert cli.main(["ask", str(project), "hi", "--engine", "claude-code"]) == 1
    assert "(cli_error)" in capsys.readouterr().out
    assert cli.main(["agent", "connect", "claude-code", str(project)]) == 0
    said = capsys.readouterr().out
    assert said.startswith("claude mcp add puzzle -- puzzle mcp") and "--name claude-code" in said
    assert cli.main(["agent", "connect", "antigravity", str(project)]) == 0
    assert '"mcpServers"' in capsys.readouterr().out
