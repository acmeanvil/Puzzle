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


CLIS: dict[str, Cli] = {
    "claude-code": Cli("claude-code", "Claude Code", ("claude",), "2.1.325",
                       models=("sonnet", "opus", "haiku")),  # fmt: skip
    "antigravity": Cli(
        "antigravity", "Antigravity", ("agy",), "1.5.30", offered=False,
        note="its built-in tools can't be removed, so Puzzle can't yet hold it to its "
             "own tools (ADR 0115 decision 8)",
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
        config = self.folder / CONFIG
        config.write_text(json.dumps(_config(self.servers, server_env or {}), indent=1),
                          encoding="utf-8")  # fmt: skip
        reader = _ClaudeCode(self.servers, emit)
        argv = reader.argv(program, config, self.model, self.system, self.session)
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
            proc.stdin.write((json.dumps(reader.message(text, attachments)) + "\n").encode())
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

    def argv(self, program: str | list[str], config: Path, model: str, system: str,
             session: str) -> list[str]:  # fmt: skip
        start = list(program) if isinstance(program, list) else [program]
        argv = [*start, "-p", "--input-format", "stream-json",
                "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--tools", "", "--strict-mcp-config", "--mcp-config", str(config),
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
