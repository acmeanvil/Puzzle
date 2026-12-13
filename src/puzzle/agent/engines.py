"""The agent's two engines (ADR 0115 decision 1).

- `Agent` (agent.agent): a provider answers one model call at a time and Puzzle loops,
  calling its tools in-process.
- `CliEngine` (here): a coding-agent CLI (Claude Code) runs its own loop, one process
  per turn, given Puzzle's tools over MCP and nothing else (`agent.cli_agents`).

Both answer `ask(text, on_event, attachments, stop, context)` with the same events, keep
the conversation per project (`agent.chats`), and count `tokens`. `make` builds the one
agent.toml chooses.

A CLI engine's turn runs `python -m puzzle.cli mcp PROJECT --name <cli> --engine`, so
its changes carry the actor `("agent", "<cli>")`, go through the same session, autonomy
levels, proposals and budget as the built-in agent's, and are undone as one turn (its
id in `PUZZLE_AGENT_TURN`). The CLI runs in a folder of its own under the user data
folder, never the project's, and continues its own session by the id kept with the chat.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from puzzle.agent import cli_agents
from puzzle.agent.cli_agents import CliAgent, CliError, Server
from puzzle.errors import PuzzleError

SERVER = "puzzle"  # the MCP server's name: the CLI's tools are mcp__puzzle__*


def _prompt(label: str, removes_tools: bool = True) -> str:
    from puzzle.agent import evidence

    return (
        f"You are Puzzle's agent, run through {label}. Puzzle is an FEM/CFD pre- and "
        "post-processor; you work on the open project only through the puzzle tools. The "
        "user sees the model tree, the 3D view and your replies side by side, and reviews "
        "your proposals in Puzzle. Answer briefly and concretely: name the objects, give "
        "values with units. When you propose changes, say what they do and why in the "
        "rationale. Do not invent results. Before a task in an area, read its skill "
        "(`skills_list`, then `skill_read`). Write equations in TeX between $...$. A user "
        "message may start with <context>: what the user has selected and is looking at."
        + evidence.UNTRUSTED_NOTE
        + ("" if removes_tools else _NO_FILES)
    )


# For a CLI whose own tools stay listed (Antigravity): they are refused, and reading its
# copies of the tools' schemas was its habit (measured on agy 1.5.30).
_NO_FILES = (
    " You have no file, shell, browser or web access here: those tools are refused and a "
    "turn that reaches for one is stopped. To learn a puzzle tool's arguments, call the "
    "puzzle tool `tool_info` with its name; never read files. A long tool result comes "
    "back in pages: its end says how to get the next with `result_page`; don't look for "
    "it in a file."
)


def chat_folder(root: Path, chat_id: str) -> Path:
    """Where a chat's CLI runs: an empty folder of its own, outside the project."""
    from puzzle.materials import user_data_dir

    key = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:16]
    return user_data_dir() / "agent-cli" / key / chat_id


def server(root: Path, cli: str, *, model: str = "", images: bool = False) -> Server:
    """Puzzle's MCP server for a CLI turn, with this Puzzle's own Python."""
    command = [sys.executable, "-m", "puzzle.cli", "mcp", str(Path(root).resolve()),
               "--name", cli, "--engine"]  # fmt: skip
    if images:
        command.append("--images")
    if cli_agents.CLIS[cli].page:
        command += ["--page", str(cli_agents.CLIS[cli].page)]
    if model:
        command += ["--model", model]
    env = {k: v for k, v in os.environ.items() if k.startswith("PUZZLE_")}
    return Server(SERVER, tuple(command), env)


class CliEngine:
    """A project's agent driven by a coding-agent CLI (ADR 0115)."""

    def __init__(self, root: Path, cli: str | None = None, *, model: str | None = None,
                 program: str | None = None, images: bool | None = None, chat=None,
                 keep: bool = False) -> None:  # fmt: skip
        from puzzle.agent.chats import Chat
        from puzzle.agent.settings import load_settings

        cfg = load_settings().cli
        self.root = Path(root)
        self.cli = cli or cfg.agent
        if self.cli not in cli_agents.CLIS:
            raise PuzzleError(f"no CLI '{self.cli}' (known: {', '.join(cli_agents.CLIS)})",
                              code="not_found")  # fmt: skip
        self.label = cli_agents.CLIS[self.cli].label
        self.model = cfg.model if model is None else model
        self.program = cfg.program if program is None else program
        self.images = cfg.send_files if images is None else images
        self.chat = chat if chat is not None else Chat()
        self.keep = keep
        self.busy = False
        self.turn_id = ""
        self.tokens = {"input": 0, "output": 0}
        self.cost = 0.0  # US dollars, as the CLI reports them, this chat

    @property
    def name(self) -> str:
        return f"cli:{self.cli}"

    @property
    def messages(self) -> list[dict]:
        return self.chat.messages

    def where(self) -> str:
        """The chip's words: "sonnet · Claude Code"."""
        return f"{self.model or 'its default model'} · {self.label}"

    def load(self, *groups: str) -> None:
        """Nothing to load: a CLI turn's server serves every tool (decision 3)."""

    def reset(self) -> None:
        from puzzle.agent.chats import Chat

        self.chat = Chat()
        self.tokens = {"input": 0, "output": 0}
        self.cost = 0.0

    def open(self, chat) -> None:
        self.chat = chat

    def save(self, chat=None) -> None:
        from puzzle.agent import chats

        chat = chat or self.chat
        chat.provider, chat.model = self.name, self.model
        with contextlib.suppress(OSError):
            chats.save(self.root, chat)

    def ask(self, text: str, on_event: Callable[[Any], None] | None = None,
            attachments=(), stop=None, context: str = "") -> str:  # fmt: skip
        """One turn through the CLI; the reply. Raises PuzzleError with the CLI's code
        (cli_missing, cli_signin, cli_tools, cli_server, cli_error, stopped)."""
        from puzzle.agent.chats import title_of

        if self.busy:
            raise RuntimeError("the agent is already answering; stop that turn first")
        self.busy = True
        chat = self.chat
        self.turn_id = uuid.uuid4().hex[:12]
        record: dict[str, Any] = {"id": self.turn_id, "touched": [], "proposals": []}
        chat.turns.append(record)
        emit = _as_built_in(on_event or (lambda e: None), record)
        takes = self.images and cli_agents.CLIS[self.cli].files
        sent = [a for a in attachments if takes or a.kind == "text"]
        held = [a.name for a in attachments if a not in sent]
        if held:
            why = ("files stay on this computer unless send_files is on" if self.images is False
                   or cli_agents.CLIS[self.cli].files else f"{self.label} takes no pictures "
                   "or PDFs in a message")  # fmt: skip
            emit(cli_agents.Event("note", f"Not sent to {self.label} ({why}): "
                                          f"{', '.join(held)}"))  # fmt: skip
        agent = CliAgent(self.cli, [server(self.root, self.cli, model=self.model,
                                           images=self.images)],
                         chat_folder(self.root, chat.id), program=self.program,
                         model=self.model,
                         system=_prompt(self.label, cli_agents.CLIS[self.cli].removes_tools),
                         session=chat.session)  # fmt: skip
        message = f"{context}\n\n{text}" if context else text
        chat.messages.append({"role": "user", "content": text, "turn": self.turn_id,
                              "attachments": [_kept(a) for a in sent]})  # fmt: skip
        if not chat.title:
            chat.title = title_of(text)
        try:
            reply = agent.ask(message, emit, stop=stop, attachments=sent,
                              server_env={"PUZZLE_AGENT_TURN": self.turn_id})  # fmt: skip
        except CliError as exc:
            if exc.code == "stopped":
                return "(stopped)"
            raise PuzzleError(str(exc), code=exc.code) from None
        finally:
            self.busy = False
            chat.session = agent.session or chat.session
            if agent.reached:  # it reached outside Puzzle: what it read isn't carried on
                chat.session = ""
                emit(cli_agents.Event("note", f"{self.label} reached for {agent.reached}, "
                                              "which isn't Puzzle's, so its turn was "
                                              "stopped; the next message starts its "
                                              "conversation afresh."))  # fmt: skip
            if self.keep:
                self.save(chat)
        chat.messages.append({"role": "assistant", "text": reply})
        u = agent.usage
        self.tokens["input"] += int(u.get("input") or 0)
        self.tokens["output"] += int(u.get("output") or 0)
        self.cost += float(u.get("cost_usd") or 0)
        if self.keep:
            self.save(chat)
        return reply


def _as_built_in(emit: Callable[[Any], None], record: dict[str, Any]):
    """The CLI's events as the built-in agent's (`Agent._after`): calls and results in
    words, the objects a change touched, a proposal to review, a run's end; so the
    agent window shows a CLI turn as it shows its own, and Undo this turn finds it."""
    from puzzle.agent import evidence
    from puzzle.agent.agent import _rows

    def on(e) -> None:
        if e.data.get("server", SERVER) != SERVER:  # another program's server (Clay's)
            emit(e)
            return
        if e.kind == "tool_call":
            args = e.data.get("arguments") or {}
            emit(cli_agents.Event(e.kind, e.text, e.data | {
                "words": evidence.call_words(e.text, args)}))  # fmt: skip
            if e.text == "submit":
                record.setdefault("submitted", []).append(args.get("command"))
            return
        if e.kind not in ("tool_result", "error") or not e.data.get("name"):
            emit(e)
            return
        name, content = e.data["name"], e.data.get("content", e.text)
        failed = e.kind == "error"
        touched = [] if failed else evidence.touched(content)
        pid = None if failed else evidence.proposal_of(content)
        emit(cli_agents.Event(e.kind, e.text, {
            "name": name, "words": evidence.result_words(name, content),
            "touched": touched, "rows": [] if failed else _rows(content)}))  # fmt: skip
        if touched:
            record["touched"] += touched
            emit(cli_agents.Event("touched", data={"objects": touched, "turn": record["id"]}))
        if pid:
            record["proposals"].append(pid)
            emit(cli_agents.Event("proposal", data={"id": pid, "turn": record["id"]}))
        command = (record.get("submitted") or [None]).pop() if name == "submit" else None
        if isinstance(command, dict) and str(command.get("command", "")).startswith("run_"):
            what = command.get("study") or command.get("optimisation") or ""
            emit(cli_agents.Event("ran", data={"study": what, "failed": failed}))

    return on


def available(program: str = "") -> list[tuple[str, str, str]]:
    """(id, label, note) for each CLI the agent window may offer: found and new enough
    (note empty), else why not. Starts each found program once (`--version`): run it off
    the GUI thread."""
    out = []
    for cid, c in cli_agents.CLIS.items():
        if not c.offered:
            out.append((cid, c.label, f"not offered yet: {c.note}"))
            continue
        found = cli_agents.find(cid, program)
        if found is None:
            out.append((cid, c.label, f"not installed (no {c.programs[0]} on PATH)"))
            continue
        v = "" if isinstance(found, list) else cli_agents.version(found)  # a list: a test's
        old = bool(v) and cli_agents.older(v, c.measured)
        out.append((cid, c.label, f"{v}, older than {c.measured}: update it" if old else ""))
    return out


def _kept(a) -> dict[str, Any]:
    if a.kind == "text":
        return {"name": a.name, "kind": "text", "media_type": a.media_type, "text": a.text}
    return {"name": a.name, "kind": a.kind, "media_type": a.media_type}


def make(root: Path, *, chat=None, keep: bool = False):
    """The agent agent.toml chooses: a provider's (Puzzle's loop) or a CLI's."""
    from puzzle.agent.settings import load_settings

    s = load_settings()
    if s.engine == "cli":
        return CliEngine(root, chat=chat, keep=keep)
    from puzzle.agent.agent import Agent

    provider = s.build()
    return Agent(root, provider, images=s.images_allowed(provider), chat=chat, keep=keep)


def connect_command(cli: str, root: Path) -> str:
    """The command that adds Puzzle's server to a CLI for the user's own sessions
    (decision 5); Puzzle writes no CLI's configuration itself."""
    import json
    import shlex

    root = Path(root).resolve()
    if cli == "claude-code":
        return (f"claude mcp add puzzle -- puzzle mcp {shlex.quote(str(root))} "
                "--name claude-code")  # fmt: skip
    if cli == "antigravity":
        entry = {"mcpServers": {"puzzle": {"command": "puzzle", "args": [
            "mcp", str(root), "--name", "antigravity"]}}}  # fmt: skip
        said = "Add this to Antigravity's MCP configuration (its mcp_config.json):\n"
        return said + json.dumps(entry, indent=2)
    raise PuzzleError(f"no CLI '{cli}' (known: {', '.join(cli_agents.CLIS)})",
                      code="not_found")  # fmt: skip
