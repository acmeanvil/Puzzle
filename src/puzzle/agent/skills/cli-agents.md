---
name: cli-agents
description: driving Puzzle from Claude Code or Antigravity as the agent's engine instead of an API provider, headless or for another program, and what each CLI error means
adr: 0115
---
Read this when the user asks to use Claude Code (their Claude subscription) instead of
an API key, why a turn through a CLI stopped, how to add Puzzle to their own Claude Code
sessions, or how another program (Clay) can drive the same agent.

## What it is

A coding-agent CLI runs its own loop and calls Puzzle's tools over MCP. Puzzle starts it
once per turn with Puzzle's tools and nothing else: the CLI's own file, shell, web and
memory tools are off, it runs in an empty folder of its own (never the project's), and
the first thing it says lists its tools. A tool that isn't Puzzle's, or a call to one,
stops the turn before it runs. Your changes go through the same commands, autonomy
level, proposals and budget as the built-in agent's; the history names you
`agent claude-code` and the turn can be undone as one.

The CLI signs in itself (`claude` in a terminal, once). Puzzle never reads its
credentials and you can't either: if a turn says `cli_signin`, tell the user to sign
in in a terminal.

## Choosing it

In the agent window: the model button lists, under "Coding-agent CLIs (your own
sign-in)", Claude Code with its default model, sonnet, opus and haiku when `claude` is
found, or why not. Choosing one starts a new chat; choosing a provider's model goes back
to the API providers. The window shows a CLI turn as its own: tools in words, proposals
as cards, Undo this turn, Stop (which ends the CLI and its server), and the chat's cost.

Or in `<user data dir>/agent.toml` (per user, never in a project):

```toml
engine = "cli"          # "provider" (the default) uses the API providers
[cli]
agent = "claude-code"
model = "sonnet"        # passed to the CLI; unset: its own default
program = ""            # its path, when `claude` isn't on PATH
send_files = false      # pictures and PDFs may go to it, and `render` is offered
```

Antigravity (`agy`, 1.5.30 or newer; `agent = "antigravity"`, found on PATH or in
`%LOCALAPPDATA%\agy\bin`) is offered too, held differently (ADR 0115 decision 8): its
own tools can't be taken away, so they stay listed, denied by rules for that run (reads,
writes, commands, URLs), and a turn that reaches for one of them is stopped as the step
starts. A read the rules refuse comes back refused and the turn goes on. A stopped turn
forgets the CLI's conversation, so the next message starts afresh. It takes no pictures
or PDFs. Through it:

- call `tool_info` with a tool's name to see its arguments before a first call (agy
  keeps its own copy of the schemas in a file it can't read);
- a long result comes back in pages: the page ends `[page 1 of N: call result_page with
  key "k" and page 2 for the rest]`; call `result_page(key, page)` until the last.

## In a terminal

- `puzzle ask PROJECT "question" --engine claude-code [--model sonnet] [--continue]`:
  one turn, tool calls printed, then the reply and its tokens and cost. `--continue`
  resumes the project's last terminal chat through the CLI (its session id is kept with
  the chat, in the user data folder).
- `puzzle agent connect claude-code PROJECT` prints `claude mcp add puzzle -- puzzle mcp
  PROJECT --name claude-code` for the user's own Claude Code sessions. Puzzle writes no
  CLI's configuration itself.
- `puzzle mcp PROJECT --name claude-code --engine` is the server a CLI turn uses: the
  turn's id from `PUZZLE_AGENT_TURN`, text from outside Puzzle (`run_log`,
  `field_import`, `field_check`) making the rest of the turn proposals, `render` only
  with `--images`.

## For another program

`puzzle.agent.cli_agents` imports nothing else of Puzzle's. `CliAgent(cli, servers,
folder, program=, model=, system=, session=)` with `Server(name, command, env)` for each
MCP server; its ask method takes the message, an event callback, a stop event,
attachments and `server_env`, returns the reply, and keeps `session` and `usage`.
Several servers can be named (Clay's and Puzzle's): the CLI is held to exactly their
tools.

## Errors

| code | meaning | what to do |
| --- | --- | --- |
| cli_missing | the CLI isn't installed or couldn't start | install it, or set `program` |
| cli_unavailable | that CLI isn't offered | choose another |
| cli_signin | the CLI isn't signed in | sign in in a terminal: `claude` or `agy` |
| cli_tools | it had or called a tool that isn't Puzzle's | Claude Code: nothing ran. Antigravity: a web search may have run, its result unused. Ask again; report it if it repeats after a CLI update |
| cli_server | Puzzle's server didn't start for it | check `puzzle mcp PROJECT` runs; the project's MCP access must not be off |
| cli_error | the CLI reported an error (an unknown model, an API error) | read its words; choose another model |

## Mistakes to avoid

- Expecting a CLI turn to read or write files: it has only Puzzle's tools.
- Asking the user for a Claude key: the CLI uses its own sign-in.
- Turning the project's MCP access off: the CLI reaches Puzzle over MCP, so its turns
  are refused then (`puzzle autonomy PROJECT --mcp local`).
- A CLI turn starts a process (a few seconds); for many small questions the API
  providers answer faster.
