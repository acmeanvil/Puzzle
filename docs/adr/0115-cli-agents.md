# 0115. Drive Puzzle from Claude Code and Antigravity as agent engines

- Status: Accepted (built, steps 0-4)
- Date: 2026-12-13

## Context

The built-in agent (ADR 0015, 0084) talks to a model through a provider: an API wire
(Anthropic, OpenAI, Gemini, the chat-style ones) that makes one model call at a time.
Puzzle runs the loop: it sends the prompt and tools, runs the tool calls in-process
through the same MCP tools outside agents use (`agent.mcp.build_server(outside=False)`),
sends the results back, and repeats. The provider needs an API key, kept in the
keychain or an environment variable, never seen by a tool.

The maintainer wants two coding-agent CLIs as options as well, both inside Puzzle and
headless:

- **Claude Code** (`claude`): Anthropic's CLI, signed in with a Claude subscription or a
  key of its own. It has a print mode (`-p`) with streamed JSON in and out, MCP servers
  given per run (`--mcp-config`, `--strict-mcp-config`), its built-in tools limited by
  flags, a model choice and sessions resumed by id. Its first streamed event lists the
  tools it has.
- **Google Antigravity CLI** (`agy`): Google's, signed in with a Google account. It
  reads MCP servers from a JSON file (`mcpServers`, stdio `command`/`args`), and is
  reported to have a print mode with a timeout and an option that approves every tool
  request. One third-party package reports its print mode broken, its flags have
  changed between 1.0 and 1.2, and no flag found so far turns its built-in tools off.

Either CLI runs its own loop: it decides which tool to call and calls it itself, over
MCP. So it is not one more provider (a provider answers one call; Puzzle loops), but a
second kind of engine for the agent: Puzzle starts it, gives it Puzzle's tools and
nothing else, and shows what it does.

Already true, and kept:

- Every project change goes through the command layer, so autonomy levels, proposals,
  the budget gate on solves, versions and the history apply to whoever calls the tools.
- Keys never pass through Puzzle's tools. The CLIs sign in themselves: Puzzle reads no
  credential of theirs.
- An outside MCP client already works: `puzzle mcp PROJECT` serves every tool, and a
  user can add it to either CLI by hand.

## Decision

### 1. Two engines behind one agent

`agent/engines.py` defines what the agent panel and `puzzle ask` drive: `ask(text,
on_event, stop, attachments)` returning the reply, the conversation kept per project,
`tokens`/usage, and the same `Event` kinds (delta, text, tool_call, tool_result, error,
usage, status, note). Two implementations:

- `Agent` as now: a provider, Puzzle's loop.
- `CliAgent` (`agent/cli_agents.py`): a CLI's loop, one process per turn.

Settings > Agent and `agent.toml` choose the engine: a provider (as now) or a CLI
(`engine = "cli"`, `[cli.<id>]` with the program's path when not on PATH and the model
to ask for, passed through; never a key). The model chip lists the CLIs found beside
the providers' models ("Claude Code (CLI): opus", "Antigravity (CLI)").

### 2. The CLIs' catalogue

`agent/cli_agents.py` holds `CLIS` (built in its own file rather than `agent/catalog.py`,
so it imports nothing of Puzzle's, decision 7): per CLI its programs, how it is found and its
version read (`--version`), the lowest version measured, and how each of these is said
on its command line: print mode and streamed output, the system prompt appended, the
model, the MCP configuration for this run alone, built-in tools off, a session resumed,
and the reader of its stream (`claude_code`, `antigravity`). A CLI is offered only
where every entry is filled and measured (step 0).

### 3. Puzzle's tools and nothing else

Each turn starts the CLI:

- in a scratch folder of the run, never the project folder, so a file tool that slipped
  through would see nothing of the project;
- with a per-run MCP configuration naming one server, `puzzle mcp PROJECT --name <cli>
  --engine`, and the CLI told to use no other (`--strict-mcp-config` on Claude Code);
- with its built-in tools off (file, shell, web, task tools), by its own flag;
- with its permission prompts off for Puzzle's server only: Puzzle's gates (autonomy,
  proposals, the budget) are the permissions.

The first event of its stream lists the tools it has. A tool that isn't Puzzle's ends
the turn before anything runs, with the error `cli_tools` saying which. A CLI that
can't be held to Puzzle's tools is not offered.

`puzzle mcp --engine` serves as the built-in agent is served: INSTRUCTIONS and the
skills, images only with `--images` (agent.toml's `[cli] send_files`; these are remote
models: ADR 0015). It serves every tool, not the core set: the 8k-token limit of ADR
0090 package 12 was for small local models, and Claude Code took all 124 tools at
$0.035 a turn on Opus once its cache was warm (measured below), so `tools_load` stays a
no-op for it. The actor is `Actor("agent", "claude-code" or
"antigravity", model=...)`. The turn's id comes in `PUZZLE_AGENT_TURN`, so the
turn's changes are undone as one (`undo_turn`) and text from outside Puzzle makes the
rest of the turn's changes proposals, as for the built-in agent.

### 4. Inside Puzzle

The agent panel runs a CLI turn as it runs a provider's: its stream read into the
transcript (text as Markdown, thinking folded, each tool call one folded line), the
status line and Stop (the process tree killed, `jobs.processes`), attachments (images
and PDFs as the CLI takes them in its streamed input; text inline), the conversation
continued by the CLI's own session id kept with the chat (`agent/chats.py`, the user
data folder). `MainWindow.agent_turn` holds reloads to the turn's end, as now; the
server's changes reach the window through `history.jsonl`. A CLI's reported cost or
tokens show as the turn's usage.

### 5. Headless

- `puzzle ask PROJECT "question" --engine claude-code|antigravity [--model M]
  [--continue]` runs one turn in a terminal, printing tool calls as now; exit code 0
  on a reply, 1 on an error.
- `puzzle agent connect claude-code|antigravity PROJECT` prints the command that adds
  Puzzle's server to the CLI for the user's own sessions (`claude mcp add puzzle --
  puzzle mcp PROJECT --name claude-code`, or the `mcpServers` entry for `agy`). It
  writes no CLI's configuration itself: that file is the user's.

### 6. Signing in

The CLIs keep their own sign-in. Puzzle finds a CLI, reads its version, and reports one
that isn't signed in from its own error (the reader classifies it: `cli_signin`, "sign
in to Claude Code in a terminal: claude"). Puzzle never starts a sign-in or reads a
credential. Each user brings their own installed CLI and account; Puzzle ships neither.

### 7. Not Puzzle's alone

The maintainer wants the most flexibility here: the user picks the agent, and other
programs, Clay first (ADR 0100, 0110), drive the agent they want the same way. So the
CLI engine knows nothing of Puzzle beyond its arguments:

- `CliAgent` takes the MCP servers to give the CLI (each a name and a command line),
  the system prompt to append, the folder to run in, the turn's id and the event
  callback. Puzzle passes one server, `puzzle mcp PROJECT --engine`; Clay passes its
  own, or both its own and Puzzle's for ADR 0110's work across the two (one CLI
  session holding both servers, each server's gates its own).
- The tool check of decision 3 allows exactly the tools of the servers named, so a
  session with two servers is held to those two.
- `cli_agents.py` imports nothing else of Puzzle's (as `runner/` and FEniCSx's
  `study.py` keep to themselves), so Clay can use it as it is until it is shared as a
  package of its own; `tests/test_cli_agents.py` checks the import list.
- The CLI chosen and its model are per user (`agent.toml`'s `[cli]` section, the user
  data folder), not per project, so a program reading the same file starts the same
  agent; a program may also name one itself.

### 8. Antigravity after a check

Claude Code is built first. Antigravity is offered only once step 0 shows, on an
installed copy, that its print mode answers, that one run can use its own MCP file
without changing the user's, that its built-in tools can be turned off, and that its
output can be read as it streams. Until then it is listed under Settings > Agent as not
available, with the reason.

Measured on `agy` 1.5.30 (Windows, 2026-12-13), ahead of its published docs, which
lack `--settings`:

- **Print mode and stream:** `-p --output-format stream-json` answers; events are
  `init` (the tools, the permission mode), `step_update` (user input, agent text as
  `text_delta`, tool steps with `tool_info` name, parameters, output or error, usage)
  and one `result` (status, response, usage). A question answered through Puzzle's
  `outline` took 13 s.
- **Puzzle's server for one run:** a file `.agents/mcp_config.json` in the run's own
  folder (the workspace) names `puzzle mcp`; the user's global file is untouched. MCP
  calls go through agy's `call_mcp_tool` (ServerName, ToolName, Arguments).
- **Permissions for one run:** `--settings FILE` with `permissions.deny`
  `read_file(*)`, `write_file(*)`, `command(*)`, `read_url(*)`, `execute_url(*)` and
  `allow` `mcp(puzzle/*)`: Puzzle's tools ran without a prompt; writing a file, a shell
  command, listing the folder and reading a file outside it were each refused ("Matches
  user-configured deny rule"; no file made).
- **Not held:** the built-in tools stay in `init`'s list (agy has no way to remove
  them), and `search_web` succeeded, since no permission rule names it. Other tools
  outside the rules' kinds (image generation, messages, schedules) are untested.

So agy can't meet decision 3 as written. It is held instead by three layers: the deny
rules above; the run's own empty folder; and Puzzle reading the stream, where any tool
step other than `call_mcp_tool` on the servers named (and agy's `finish`) stops the turn
and marks it untrusted (text from outside reached the model: the rest is proposals, as
UXA-11), before its result is used. Whether that is enough to offer it is the
maintainer's call; Claude Code, which removes its tools, stays the first built.

The maintainer chose to offer it held so (2026-12-13). Measured further while building
it, on 1.5.30:

- **Rules take a kind or an exact path:** `read_file(*)` and `read_file(C:\exact\path)`
  hold; globs and `**` in a path are ignored. Deny beats allow, and with no deny a read
  is allowed in print mode. So no rule can let agy read its own folders alone.
- **agy reads its own files:** it keeps each MCP tool's schema in
  `~/.gemini/antigravity-cli/mcp/<server>/<tool>.json` and files a long result in
  `~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/steps/N/output.txt`
  (3,614 characters came back inline, 14,121 filed), both for its model to open with
  `read_file`, which the rules refuse. Two things replace them: the server's
  `tool_info(names)` (each tool's description and argument schema), and `puzzle mcp
  --page N`, which gives every result as text and one longer than N characters in pages
  read with `result_page(key, page)` (agy uses 3,500).
- **The watch, refined:** a step the rules cover (`read_file`, `write_file`,
  `run_command`) is let start; if it comes back refused ("Matches user-configured deny
  rule") the turn goes on, and any other end of it stops the turn. Every other tool step
  stops the turn as it starts. A stopped turn's CLI conversation is forgotten, so the
  next message starts afresh and nothing it reached carries on.
- **A turn through it:** a rename asked in the window was proposed in 45 s, the schema
  read through `tool_info`, the outline in four pages, with no refused step.

### Claude Code measured (step 0)

On Claude Code 2.1.325 (Windows, 2026-12-13), signed in with a subscription:

- **Held to Puzzle's tools:** `-p --input-format stream-json --output-format
  stream-json --verbose --include-partial-messages --tools "" --strict-mcp-config
  --mcp-config FILE --allowedTools mcp__puzzle --permission-prompts none
  --setting-sources project --settings '{"autoMemoryEnabled": false}'` with
  `ENABLE_CLAUDEAI_MCP_SERVERS=false` (the claude.ai connectors) and stdin closed after
  the message: `init` listed only the 124 `mcp__puzzle__*` tools and one server,
  `puzzle`, connected. `--bare` can't use a subscription and `--safe-mode` drops the
  `--mcp-config` servers too, so neither is used.
- **Auto-memory:** asked to "remember" a number, Sonnet 5.5 called `Write` though no
  tool was listed; the stream check stopped the turn before it ran. With
  `autoMemoryEnabled` false, two runs of the same prompt called only Puzzle's tools.
- **A tool named without its prefix:** once the model called `schema` bare; Claude Code
  refused it as unknown and the model asked again with the prefix. A call whose bare
  name is one of the servers' own tools is let through; any other stops the turn.
- **Stream:** `system/init` (tools, MCP servers and their status, model, session id),
  `stream_event` partials (text and thinking deltas), `assistant` (text, `tool_use`;
  an `error` field on a failure such as `model_not_found`), `user` (`tool_result`),
  one `result` (`is_error`, the reply, cost and usage). An unknown model is a result
  with `is_error` and exit 1.
- **Resume:** `--resume SESSION` continued a conversation, from the same folder or
  another; a failed turn's session id is kept so the next one resumes.
- **Cost and time:** a one-tool question 6-8 s; $0.035 on Opus with a warm cache
  ($0.39 the first time, writing it), $0.19 on Sonnet the first time and $0.006 resumed.
- **Built (steps 1 and 4, headless):** `agent/cli_agents.py` (`CliAgent`, `Server`,
  `CLIS`), `agent/engines.py` (`CliEngine`, `make`, `connect_command`), `puzzle mcp
  --engine [--images] [--model]`, `puzzle ask --engine --model --continue`, `puzzle
  agent connect`, agent.toml `engine` and `[cli]`, the chat's `session`, error codes
  `cli_*`; tests on recorded streams in `tests/test_cli_agents.py`; the skill
  `cli-agents` and the agent guide's Claude Code section. A proposal made through it
  was listed "from agent claude-code" with its model and turn.
- **Built (step 2, the panel):** the model button lists "Coding-agent CLIs" (each found
  CLI's default model and `Cli.models`, or why not: `engines.available`), Settings >
  Agent an Engine row and a CLI box (model, program, files); `CliEngine` turns the
  CLI's events into the built-in agent's (`engines._as_built_in`: calls and results in
  words, touched objects, proposals from the whole result, a run's end), so cards, Undo
  this turn and Stop work unchanged; the status line adds the chat's cost. Measured in
  a window on 2.1.325 (Sonnet): a rename proposed in 7 s for $0.045, shown as its card.
- **Built (step 3, Antigravity):** `cli_agents._Antigravity` (the run's workspace MCP
  file and rules, the message on the command line with the instructions said first, the
  stream watch of decision 8, `CliAgent.reached`), `Cli.places` (found in
  `%LOCALAPPDATA%\agy\bin` off PATH), `files`, `removes_tools`, `page`; the MCP tools
  `tool_info` and `result_page`, `puzzle mcp --page`; `CliEngine` forgetting the CLI's
  session after a stop and saying why; tests on recorded agy streams
  (`tests/data/cli_agents/antigravity`: an answer, a refused read, a web search).

## Consequences

- A user with a Claude subscription or a Google account drives Puzzle without an API
  key, in the panel or a terminal, with the same gates and history as the built-in agent.
- Two loops to keep: Puzzle's for providers, the CLI's own for CLIs. What a CLI does
  between tool calls is its own (its prompt, its retries); Puzzle sees only its stream.
- The CLIs change often: flags and stream formats are pinned by measured versions and
  read by recorded streams in tests (`tests/data/cli_agents/`); a newer CLI is tried and
  warned of, an older one refused.
- A CLI turn is a process start each time (seconds); the provider path stays the fast one.
- If a CLI later gains a tool Puzzle doesn't expect, the first-event check stops the
  turn rather than letting it run.
- Clay and Puzzle share one way of starting an agent: a user picks Claude Code or
  Antigravity once, and either program, or both together, drives it.

## Alternatives considered

- **A CLI as one more provider wire.** A provider answers one call and Puzzle loops; a
  CLI loops itself and calls tools over MCP. Wrapping it as a provider would run two
  loops against each other. Rejected.
- **The Claude Agent SDK** (Python, over the same CLI). One more dependency in the app
  for one CLI of two; the plain process and stream serve both. Revisit if the CLI's
  stream proves harder to read than the SDK.
- **The Agent Client Protocol** (one protocol for several coding agents). Not yet known
  for Antigravity; revisit when both speak it.
- **Leaving the CLIs' own tools on, in the project folder.** They could then write
  project files past the command layer, with no undo or history. Rejected.
- **Writing the CLIs' MCP configuration for the user.** Their configuration is the user's
  file; printing the command keeps Puzzle out of it.

## Steps

0. Measured, on installed copies: each CLI's version, print mode, streamed events (a
   recorded stream per kind kept for tests), the per-run MCP configuration, tools off
   and the first event's tool list, resume, Stop, an image attached, a signed-out run's
   error, and a turn's time against the provider path on the same question.
1. `engines.py`, `cli_agents.py` with Claude Code (MCP servers as arguments, no other
   import of Puzzle's), `puzzle mcp --engine`, `PUZZLE_AGENT_TURN`, `puzzle ask
   --engine`, `puzzle agent connect`; a test with two servers named.
2. The panel and Settings > Agent: engine choice, the model chip, Stop, attachments,
   resume with the chat.
3. Antigravity, if step 0 passed for it.
4. The skill `cli-agents` and a help section (Settings > Agent), the ADR in
   `WITH_SKILLS` and `WITH_HELP`, the reference regenerated.
