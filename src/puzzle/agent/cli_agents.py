"""Coding-agent CLIs as the agent's engine (ADR 0115).

A CLI such as Claude Code runs its own loop: it decides which tool to call and calls it
over MCP. So it is not a provider (one model call, Puzzle looping) but an engine: a
process per turn, given the MCP servers it may use and nothing else, read as it streams.

This module knows nothing of Puzzle beyond its arguments (decision 7): `CliAgent` takes
the servers (a name and a command line each), the prompt to append, the folder to run
in and the event callback. Puzzle passes one server, `puzzle mcp PROJECT --engine`; Clay
passes its own, or both. It imports nothing of Puzzle's, as `runner/` keeps to itself,
and `tests/test_cli_agents.py` checks that.

What holds a CLI to the servers named (decision 3), measured on Claude Code 2.1.325:
its built-in tools off (`--tools ""`), only this run's MCP file (`--strict-mcp-config`,
`ENABLE_CLAUDEAI_MCP_SERVERS=false` for the claude.ai connectors), no settings of the
user's (`--setting-sources project`, in an empty folder), no permission prompts and only
the servers' tools allowed. Its first event lists the tools it has: one not of a server
named ends the turn before anything runs (`cli_tools`).

Antigravity (`agy` 1.5.30) can't take its own tools away, so it is held by deny rules
for this run, its own empty workspace and a watch on its stream that stops the turn at
the first step outside the servers (decision 8; `_Antigravity`). A step that stopped a
turn is left in `CliAgent.reached`, so the caller can start the conversation afresh.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIG = "mcp.json"  # the run's MCP configuration, in its own folder
DENIED = "Matches user-configured deny rule"  # agy 1.5.30's words for a refused step
POLL = 0.2  # seconds between looks at Stop


@dataclass(frozen=True)
class Server:
    """An MCP server for the CLI to start: its name (the tools are `mcp__<name>__*`),
    the program and its arguments, and what to add to its environment."""

    name: str
    command: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.name):
            raise ValueError(f"a server's name is letters, digits, - and _: {self.name!r}")


@dataclass
class Event:
    """As the built-in agent's (`agent.agent.Event`): delta, text, thinking, tool_call,
    tool_result, error, usage, status, note."""

    kind: str
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Cli:
    """One CLI: its programs, the lowest version measured, and whether it is offered."""

    id: str
    label: str
    programs: tuple[str, ...]
    measured: str
    offered: bool = True
    note: str = ""  # why it isn't offered
    models: tuple[str, ...] = ()  # names its --model takes; "" is its own default
    files: bool = True  # takes pictures and PDFs in its message
    places: tuple[str, ...] = ()  # where its installer puts it when not on PATH
    # Its own tools taken away (Claude Code), or listed and held by rules and the
    # stream watch (Antigravity, decision 8).
    removes_tools: bool = True
    # Results longer than this many characters given in pages (0: whole). Antigravity
    # files long ones away for a file tool it is refused (decision 8).
    page: int = 0


CLIS: dict[str, Cli] = {
    "claude-code": Cli("claude-code", "Claude Code", ("claude",), "2.1.325",
                       models=("sonnet", "opus", "haiku"),
                       places=("~/.local/bin", "~/.claude/local")),  # fmt: skip
    "antigravity": Cli(
        "antigravity", "Antigravity", ("agy",), "1.5.30", files=False,
        places=("%LOCALAPPDATA%/agy/bin", "~/.local/bin", "~/.agy/bin"),
        removes_tools=False, page=3500,
        note="its own tools stay listed: denied by rules for this run, and a turn that "
             "reaches for one is stopped (ADR 0115 decision 8)",
    ),
}  # fmt: skip


class CliError(Exception):
    """A turn that couldn't run or finish; `code` as Puzzle's error codes."""

    def __init__(self, message: str, code: str = "cli_error") -> None:
        super().__init__(message)
        self.code = code


def find(cli: str, program: str | list[str] = "") -> str | list[str] | None:
    """The CLI's program: `program` when given and present, else found on PATH. A list
    is a command to start it with (an interpreter and a script), taken as it is."""
    if isinstance(program, (list, tuple)):
        return list(program)
    if program:
        return program if Path(program).is_file() or shutil.which(program) else None
    for name in CLIS[cli].programs:
        found = shutil.which(name)
        if found:
            return found
    for place in CLIS[cli].places:  # installed for the user but not on this PATH
        folder = Path(os.path.expanduser(os.path.expandvars(place)))
        for name in CLIS[cli].programs:
            found = shutil.which(name, path=str(folder))
            if found:
                return found
    return None


def version(program: str) -> str:
    """The version a CLI reports ("2.1.325"), or "" when it says none."""
    try:
        done = subprocess.run([program, "--version"], capture_output=True, encoding="utf-8",
                              errors="replace",
                              timeout=30, stdin=subprocess.DEVNULL, **_hidden())  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.search(r"\d+\.\d+(?:\.\d+)?", done.stdout or "")
    return found.group(0) if found else ""


def older(found: str, measured: str) -> bool:
    """Whether a version is below the lowest measured (an older CLI is refused)."""

    def parts(v: str) -> tuple[int, ...]:
        return tuple(int(p) for p in v.split("."))

    try:
        return parts(found) < parts(measured)
    except ValueError:
        return False


class CliAgent:
    """One CLI holding a conversation: `ask` runs a turn as a process of its own and
    returns the reply; `session` (the CLI's own id) continues the conversation."""

    def __init__(self, cli: str, servers: Iterable[Server], folder: Path | str, *,
                 program: str | list[str] = "", model: str = "", system: str = "",
                 session: str = "",
                 timeout: float | None = None) -> None:  # fmt: skip
        if cli not in CLIS:
            raise CliError(f"no CLI '{cli}' (known: {', '.join(CLIS)})", "not_found")
        self.cli = CLIS[cli]
        self.servers = tuple(servers)
        if not self.servers:
            raise ValueError("a CLI agent needs at least one MCP server")
        names = [s.name for s in self.servers]
        if len(set(names)) != len(names):
            raise ValueError(f"two servers share a name: {names}")
        self.folder = Path(folder)
        self.program = program
        self.model = model
        self.system = system
        self.session = session
        self.timeout = timeout
        self.usage: dict[str, Any] = {}  # the last turn's tokens and cost, as reported
        self.found_model = ""  # the model the CLI said it uses
        self.reached = ""  # the last turn's tool not the servers' (stopped), if any

    def ask(self, text: str, on_event: Callable[[Event], None] | None = None, *, stop=None,
            attachments=(), server_env: dict[str, str] | None = None) -> str:  # fmt: skip
        """Answer one message. `stop` (anything with `is_set()`) set kills the CLI and
        its servers; `server_env` is added to every server's environment for this turn
        (Puzzle's turn id). Raises CliError when it can't run, a tool isn't the servers',
        the CLI reports an error, or it is stopped (code `stopped`)."""
        emit = on_event or (lambda e: None)
        if not self.cli.offered:
            raise CliError(f"{self.cli.label} isn't offered: {self.cli.note}", "cli_unavailable")
        program = find(self.cli.id, self.program)
        if program is None:
            raise CliError(f"{self.cli.label} wasn't found: install it, or give its "
                           "program's path", "cli_missing")  # fmt: skip
        self.folder.mkdir(parents=True, exist_ok=True)
        reader = READERS[self.cli.id](self.servers, emit)
        reader.prepare(self.folder, server_env or {})
        argv = reader.argv(program, self.folder, self.model, self.system, self.session,
                           text, attachments)  # fmt: skip
        env = dict(os.environ) | reader.ENV
        emit(Event("status", f"Starting {self.cli.label}…"))
        try:
            proc = subprocess.Popen(argv, cwd=self.folder, env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    **_hidden(), **_group())  # fmt: skip
        except OSError as exc:
            raise CliError(f"{self.cli.label} couldn't start: {exc}", "cli_missing") from None
        err: deque[str] = deque(maxlen=40)
        threading.Thread(target=_drain, args=(proc.stderr, err), daemon=True).start()
        ended = threading.Event()
        why: dict[str, str] = {}

        def watch() -> None:
            started = time.monotonic()
            while not ended.wait(POLL):
                if stop is not None and stop.is_set():
                    why["stopped"] = "stopped"
                elif self.timeout and time.monotonic() - started > self.timeout:
                    why["stopped"] = "timeout"
                else:
                    continue
                _kill(proc)
                return

        threading.Thread(target=watch, daemon=True).start()
        try:
            given = reader.stdin(text, attachments)
            if given:
                proc.stdin.write(given)
            proc.stdin.close()
        except OSError:
            pass  # it ended at once: its own error follows from its output
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("{"):
                    continue
                try:
                    reader.feed(json.loads(line))
                except CliError:
                    _kill(proc)
                    raise
                except ValueError:
                    continue
        finally:
            ended.set()
            proc.wait()
            self.session = reader.session or self.session  # kept, so the next turn resumes
            # A tool not the servers' that it reached for: text from outside may be in
            # its conversation, so whoever continues it should treat it as untrusted.
            self.reached = reader.reached
        if why.get("stopped") == "stopped":
            emit(Event("note", "Stopped."))
            raise CliError(f"{self.cli.label} was stopped", "stopped")
        if why.get("stopped") == "timeout":
            raise CliError(f"{self.cli.label} took longer than {self.timeout:g} s", "cli_error")
        self.found_model = reader.model or self.found_model
        self.usage = reader.usage
        if reader.failed:
            emit(Event("error", reader.failed))
            raise CliError(reader.failed, reader.code)
        if reader.reply is None:
            tail = " ".join(err).strip()[-600:]
            raise CliError(f"{self.cli.label} ended (exit {proc.returncode}) without a "
                           f"reply{': ' + tail if tail else ''}", "cli_error")  # fmt: skip
        if reader.usage:
            emit(Event("usage", data=dict(reader.usage)))
        return reader.reply


def _config(servers: Iterable[Server], extra: dict[str, str]) -> dict[str, Any]:
    """The run's MCP configuration: these servers and none other."""
    return {"mcpServers": {s.name: {"type": "stdio", "command": s.command[0],
                                    "args": list(s.command[1:]),
                                    "env": dict(s.env) | extra}
                           for s in servers}}  # fmt: skip


class _ClaudeCode:
    """Claude Code's print mode (2.1.325): stream-json in and out."""

    ENV = {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}  # the claude.ai connectors stay out
    # Auto-memory writes with the Write tool even when `--tools ""` lists none: asked to
    # "remember" something, Sonnet 5.5 called Write (measured on 2.1.325).
    SETTINGS = {"autoMemoryEnabled": False}

    def __init__(self, servers: tuple[Server, ...], emit: Callable[[Event], None]) -> None:
        self.servers = servers
        self.emit = emit
        self.prefixes = tuple(f"mcp__{s.name}__" for s in servers)
        self.session = ""
        self.model = ""
        self.reply: str | None = None
        self.failed = ""
        self.code = "cli_error"
        self.usage: dict[str, Any] = {}
        self.texts: list[str] = []
        self.calls: dict[str, str] = {}  # tool_use id -> tool name
        self.checked = False
        self.shorts: set[str] = set()  # the servers' tools without their prefix
        self.reached = ""  # a tool not the servers' it called (the turn stopped)

    def prepare(self, folder: Path, extra: dict[str, str]) -> None:
        (folder / CONFIG).write_text(json.dumps(_config(self.servers, extra), indent=1),
                                     encoding="utf-8")  # fmt: skip

    def stdin(self, text: str, attachments=()) -> bytes:
        return (json.dumps(self.message(text, attachments)) + "\n").encode()

    def argv(self, program: str | list[str], folder: Path, model: str, system: str,
             session: str, text: str = "", attachments=()) -> list[str]:  # fmt: skip
        start = list(program) if isinstance(program, list) else [program]
        argv = [*start, "-p", "--input-format", "stream-json",
                "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--tools", "", "--strict-mcp-config", "--mcp-config", str(folder / CONFIG),
                "--allowedTools", ",".join(f"mcp__{s.name}" for s in self.servers),
                "--permission-prompts", "none", "--setting-sources", "project",
                "--settings", json.dumps(self.SETTINGS)]  # fmt: skip
        if model:
            argv += ["--model", model]
        if system:
            argv += ["--append-system-prompt", system]
        if session:
            argv += ["--resume", session]
        return argv

    def message(self, text: str, attachments=()) -> dict[str, Any]:
        """The user's message as one stream-json line: text, then images and PDFs as
        their blocks, text files inline (attachments as `agent.attachments`')."""
        content: list[dict[str, Any]] = []
        for a in attachments:
            kind = getattr(a, "kind", "text")
            if kind == "image":
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": a.media_type,
                    "data": base64.b64encode(a.data).decode()}})  # fmt: skip
            elif kind == "pdf":
                content.append({"type": "document", "source": {
                    "type": "base64", "media_type": "application/pdf",
                    "data": base64.b64encode(a.data).decode()}})  # fmt: skip
            else:
                content.append({"type": "text", "text": f'<file name="{a.name}">\n'
                                                        f"{a.text}\n</file>"})  # fmt: skip
        content.append({"type": "text", "text": text})
        return {"type": "user", "message": {"role": "user", "content": content}}

    def feed(self, e: dict[str, Any]) -> None:
        kind, sub = e.get("type"), e.get("subtype")
        if kind == "system" and sub == "init":
            self._init(e)
        elif kind == "stream_event":
            self._partial(e.get("event") or {})
        elif kind == "assistant":
            self._assistant(e)
        elif kind == "user":
            self._results(e)
        elif kind == "result":
            self._result(e)

    def _init(self, e: dict[str, Any]) -> None:
        self.session = e.get("session_id", "") or self.session
        self.model = e.get("model", "") or ""
        foreign = [t for t in e.get("tools") or [] if not t.startswith(self.prefixes)]
        if foreign:
            raise CliError("the CLI has tools that aren't the servers': "
                           + ", ".join(sorted(foreign)[:10]), "cli_tools")  # fmt: skip
        self.shorts = {t.split("__", 2)[2] for t in e.get("tools") or []}
        named = {s.name for s in self.servers}
        for s in e.get("mcp_servers") or []:
            if s.get("name") not in named:
                raise CliError(f"the CLI started a server not named: {s.get('name')}",
                               "cli_tools")  # fmt: skip
            if s.get("status") != "connected":
                raise CliError(f"the MCP server '{s.get('name')}' didn't start "
                               f"({s.get('status')})", "cli_server")  # fmt: skip
        self.checked = True
        self.emit(Event("status", "Thinking…"))

    def _partial(self, ev: dict[str, Any]) -> None:
        if ev.get("type") != "content_block_delta":
            return
        delta = ev.get("delta") or {}
        if delta.get("type") == "text_delta" and delta.get("text"):
            self.emit(Event("delta", delta["text"]))
        elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
            self.emit(Event("thinking", delta["thinking"]))

    def _assistant(self, e: dict[str, Any]) -> None:
        if not self.checked:
            raise CliError("the CLI answered before saying which tools it has", "cli_tools")
        if e.get("error"):
            self.code = "cli_signin" if _signin(e["error"]) else "cli_error"
        for block in (e.get("message") or {}).get("content") or []:
            if block.get("type") == "text" and block.get("text"):
                self.texts.append(block["text"])
                self.emit(Event("text", block["text"]))
            elif block.get("type") == "tool_use":
                name = str(block.get("name", ""))
                if name in self.shorts:  # a server's tool without its prefix: the CLI
                    self.calls[block.get("id", "")] = name  # refuses it as unknown and
                    continue  # the model asks again (seen once with `schema`)
                if not name.startswith(self.prefixes):
                    self.reached = name
                    raise CliError(f"the CLI called a tool not the servers': {name}",
                                   "cli_tools")  # fmt: skip
                server, short = name[5:].split("__", 1)
                self.calls[block.get("id", "")] = short
                self.emit(Event("status", f"Calling {short}…"))
                self.emit(Event("tool_call", short, {"arguments": block.get("input") or {},
                                                     "server": server}))  # fmt: skip

    def _results(self, e: dict[str, Any]) -> None:
        content = (e.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") != "tool_result":
                continue
            name = self.calls.get(block.get("tool_use_id", ""), "")
            text = _text_of(block.get("content"))
            self.emit(Event("error" if block.get("is_error") else "tool_result", text[:400],
                            {"name": name, "content": text}))  # fmt: skip

    def _result(self, e: dict[str, Any]) -> None:
        self.session = e.get("session_id", "") or self.session
        since = e.get("model_usage_since_last_result") or e.get("modelUsage") or {}
        cost = sum(float(m.get("costUSD") or 0) for m in since.values())
        u = e.get("usage") or {}
        self.usage = {"input": int(u.get("input_tokens") or 0)
                      + int(u.get("cache_read_input_tokens") or 0)
                      + int(u.get("cache_creation_input_tokens") or 0),
                      "output": int(u.get("output_tokens") or 0),
                      "cost_usd": round(cost, 6) if since else e.get("total_cost_usd"),
                      "model": self.model,
                      "seconds": (e.get("duration_ms") or 0) / 1000}  # fmt: skip
        text = str(e.get("result") or "")
        if e.get("is_error") or e.get("subtype") != "success":
            self.failed = text or f"the CLI reported an error ({e.get('subtype')})"
            if _signin(text):
                self.code = "cli_signin"
        else:
            self.reply = text or "\n\n".join(self.texts)


class _Antigravity:
    """Antigravity's print mode (`agy` 1.5.30): the message as `-p`, stream-json out.

    agy can't take its own tools away (its `init` lists sixty), so it is held by three
    layers (ADR 0115 decision 8): a deny rule for each kind of tool its permissions
    name (`--settings`, for this run only) with only the servers' MCP tools allowed;
    the run's own empty folder as its workspace, holding the run's MCP file
    (`.agents/mcp_config.json`); and this reader, which stops the turn at the first
    tool step that isn't `call_mcp_tool` on a server named (or agy's `finish`), as the
    step starts, before its result is used. A tool no rule names (`search_web`) may
    have run by then, so the step is kept in `reached` and the turn counted untrusted.
    """

    ENV: dict[str, str] = {}
    WORKSPACE_CONFIG = Path(".agents") / "mcp_config.json"
    SETTINGS = "agy-settings.json"
    DENY = ("read_file(*)", "write_file(*)", "command(*)", "read_url(*)", "execute_url(*)")
    OWN = {"call_mcp_tool", "finish"}  # the only steps a turn may take
    # Steps the deny rules cover, by the names agy's stream gives them (measured:
    # read_file, write_file, run_command); waited on, since they come back refused.
    RULED = {"read_file", "write_file", "run_command"}

    def __init__(self, servers: tuple[Server, ...], emit: Callable[[Event], None]) -> None:
        self.servers = servers
        self.emit = emit
        self.named = {s.name for s in servers}
        self.session = ""
        self.model = ""
        self.reply: str | None = None
        self.failed = ""
        self.code = "cli_error"
        self.usage: dict[str, Any] = {}
        self.texts: dict[int, str] = {}  # agent_response step -> its text
        self.started: set[int] = set()  # tool steps already said
        self.reached = ""

    def prepare(self, folder: Path, extra: dict[str, str]) -> None:
        config = folder / self.WORKSPACE_CONFIG
        config.parent.mkdir(parents=True, exist_ok=True)
        servers = {s.name: {"command": s.command[0], "args": list(s.command[1:]),
                            "env": dict(s.env) | extra} for s in self.servers}  # fmt: skip
        config.write_text(json.dumps({"mcpServers": servers}, indent=1), encoding="utf-8")
        rules = {
            "permissions": {
                "deny": list(self.DENY),
                "allow": [f"mcp({s.name}/*)" for s in self.servers],
            }
        }
        (folder / self.SETTINGS).write_text(json.dumps(rules, indent=1), encoding="utf-8")

    def stdin(self, text: str, attachments=()) -> bytes:
        return b""  # the message is on the command line

    def argv(self, program: str | list[str], folder: Path, model: str, system: str,
             session: str, text: str = "", attachments=()) -> list[str]:  # fmt: skip
        start = list(program) if isinstance(program, list) else [program]
        text = self.message_text(text, attachments)
        if system and not session:  # no flag for it: said once, at the conversation's start
            text = f"<instructions>\n{system}\n</instructions>\n\n{text}"
        argv = [
            *start,
            "-p",
            text,
            "--output-format",
            "stream-json",
            "--settings",
            str(folder / self.SETTINGS),
            "--disable-slash-commands",
        ]
        if model:
            argv += ["--model", model]
        if session:
            argv += ["--conversation", session]
        return argv

    @staticmethod
    def message_text(text: str, attachments=()) -> str:
        """Text files inline; agy's print mode takes no pictures or PDFs."""
        files = [f'<file name="{a.name}">\n{a.text}\n</file>' for a in attachments
                 if getattr(a, "kind", "text") == "text"]  # fmt: skip
        return "\n\n".join([*files, text])

    def feed(self, e: dict[str, Any]) -> None:
        kind = e.get("event")
        if kind == "init":
            self.session = e.get("conversation_id", "") or self.session
            tools = (e.get("init") or {}).get("tools") or []
            if "call_mcp_tool" not in tools:
                raise CliError("Antigravity offered no MCP tools this run", "cli_server")
            self.emit(Event("status", "Thinking…"))
        elif kind == "step_update":
            self._step(e.get("step_update") or {})
        elif kind == "result":
            self._result(e.get("result") or {})

    def _step(self, s: dict[str, Any]) -> None:
        index, state = int(s.get("step_index") or 0), s.get("state")
        if s.get("step_type") == "agent_response":
            if s.get("text_delta"):
                self.texts[index] = self.texts.get(index, "") + s["text_delta"]
                self.emit(Event("delta", s["text_delta"]))
            return
        if s.get("step_type") != "tool":
            return
        info = s.get("tool_info") or {}
        name = str(s.get("tool_name") or info.get("name") or "")
        params = info.get("parameters") or {}
        if name == "call_mcp_tool" and params.get("ServerName") not in self.named:
            self._stop(f"{name} on {params.get('ServerName')}")
        if name not in self.OWN:
            # A kind the rules deny is let start: it comes back refused, having read
            # nothing (agy reaches for read_file on its own copies of the tools' schemas).
            # Anything else, or one that ran, ends the turn.
            refused = state == "ERROR" and DENIED in str((info.get("error") or {}).get(
                "message", ""))  # fmt: skip
            if refused:
                self.emit(Event("status", f"Its own {name} refused; going on…"))
            elif not (state == "ACTIVE" and name in self.RULED):
                self._stop(name)
            return
        if name == "finish":
            return
        server, short = params.get("ServerName", ""), str(params.get("ToolName", ""))
        if index not in self.started:
            self.started.add(index)
            self.emit(Event("status", f"Calling {short}…"))
            self.emit(Event("tool_call", short, {"arguments": params.get("Arguments") or {},
                                                 "server": server}))  # fmt: skip
        if state == "DONE":
            text = str(info.get("output") or "")
            self.emit(Event("tool_result", text[:400], {"name": short, "content": text,
                                                         "server": server}))  # fmt: skip
        elif state == "ERROR":
            text = str((info.get("error") or {}).get("message") or "the tool failed")
            self.emit(Event("error", text[:400], {"name": short, "content": text,
                                                   "server": server}))  # fmt: skip

    def _stop(self, what: str) -> None:
        self.reached = what
        raise CliError(f"Antigravity reached for a tool not the servers': {what}", "cli_tools")

    def _result(self, r: dict[str, Any]) -> None:
        self.session = r.get("conversation_id", "") or self.session
        u = r.get("usage") or {}
        self.usage = {"input": int(u.get("input_tokens") or 0) + int(u.get("cache_read_tokens")
                                                                     or 0),
                      "output": int(u.get("output_tokens") or 0),
                      "cost_usd": None, "model": self.model,
                      "seconds": float(r.get("duration_seconds") or 0)}  # fmt: skip
        if r.get("status") == "SUCCESS":
            text = str(r.get("response") or "").strip()
            self.reply = text or "\n\n".join(self.texts[k] for k in sorted(self.texts)).strip()
            if text:
                self.emit(Event("text", text))
            return
        said = r.get("error") or r.get("response") or f"Antigravity ended: {r.get('status')}"
        self.failed = said if isinstance(said, str) else json.dumps(said)
        if _signin(self.failed):
            self.code = "cli_signin"


READERS = {"claude-code": _ClaudeCode, "antigravity": _Antigravity}


def _signin(said: str) -> bool:
    return bool(re.search(r"auth|log ?in|sign ?in|credential|oauth|api key", str(said),
                          re.IGNORECASE))  # fmt: skip


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content
                         if isinstance(b, dict) and b.get("type") == "text")  # fmt: skip
    return ""


def _drain(stream, keep: deque[str]) -> None:
    for raw in stream:
        keep.append(raw.decode("utf-8", "replace").rstrip())


def _hidden() -> dict[str, Any]:
    """No console window for the CLI on Windows."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _group() -> dict[str, Any]:
    """Its own process group, so Stop takes the CLI and the servers it started."""
    if sys.platform == "win32":
        return {}  # taskkill /T follows the tree
    return {"start_new_session": True}


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30, **_hidden())  # fmt: skip
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, subprocess.TimeoutExpired):
        proc.kill()
