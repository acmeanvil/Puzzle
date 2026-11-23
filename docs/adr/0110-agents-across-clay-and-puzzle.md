# 0110. Agents across Clay and Puzzle: tools, skills, autonomy and evaluation

- Status: Proposed
- Date: 2026-11-22

## Context

Clay is AI-assisted by design (0100): an agent writes and edits a design, then builds,
renders, measures and simulates it. Its simulation is Puzzle, which is AI-aware from the
start (0015):
- one command layer with history and undo;
- an MCP server;
- autonomy levels and budgets;
- skills (0057);
- an evaluation suite;
- providers chosen by measurement (0022, 0084).

An agent working on a Clay design will hold two sets of tools: Clay's MCP server (designs)
and Puzzle's (simulation). The records 0101–0109 each add MCP tools and skills. This record
sets what holds across them:
- how the two servers meet;
- what an agent may do on Puzzle's side;
- how the combined work is tested.

## Decision

1. **Two servers, one agent, no proxy.** An agent (Claude Code, looking_glass's agent,
   Puzzle's built-in agent with a Clay server added) connects to both MCP servers. Puzzle
   doesn't wrap Clay's tools or the other way round. What joins them is shared data:
   - design packages (0101), passed by path;
   - names: face and region names from the design, the same in both programs;
   - parameters, by name and unit.

2. **Puzzle's MCP tools in this series:**

   | Tool | From |
   |---|---|
   | `design_import`, `design_check` | 0101 |
   | `generator_list`, `generator_describe`, `generator_run` | 0102 |
   | `mesh_import` | 0103 |
   | `lattice_material`, `lattice_check` | 0104 |
   | `homogenisation_results`, `lattice_fit` | 0105 |
   | `submodel_create`, `submodel_check` | 0106 |
   | `lattice_import` | 0107 |
   | `design_fields_export`, `field_loop_run`, `field_loop_iterations` | 0108 |

   Each returns compact summaries, not arrays (0015), and structured errors with codes.

3. **Autonomy.** Puzzle's levels apply to its side unchanged:
   - **Advise:** read packages, check them, describe generators.
   - **Propose:** imports, lattice materials, submodels and saved fits are proposals.
   - **Act in budget:** generator builds and field loops run within the budget. Builds
     count as solver time, since they run programs (0102), and the budget's run count
     includes builds.
   - **Act:** as 0015, with its double sign-off.

   Clay's own autonomy is Clay's to define. Its notes recommend copying this model.

4. **Data leaving the machine.** A design package is geometry. Under 0015's guardrail, it
   isn't sent to a remote provider unless the user allows geometry to be sent. Outlines,
   names, parameters and summaries are.

5. **Skills** (0057), one per area, each with when to use it, the steps, the tools and their
   arguments, units, and the usual mistakes:
   - `design-packages`;
   - `geometry-generators`;
   - `lattices` (routes A to D, and which to choose when: cell count, wall thickness, what's
     being checked);
   - `submodels`;
   - `field-driven-design`.

   Each is listed in `WITH_SKILLS` (`tests/test_agent_skills.py`) when its ADR is finished.

6. **Evaluation tasks** (0015's suite, scripted, checked against the project or solver
   output), using a fake generator so they run without Clay:
   1. import a design package and set up a static study with loads on its named bolt holes;
   2. find the lightest wall thickness that keeps stress under an allowable, by optimising
      a generator parameter;
   3. diagnose a failed generator build from its message;
   4. homogenise a unit cell, fit its law, and save it as a lattice material (proposal);
   5. pick the right route for a described lattice part, and explain why;
   6. put a submodel at a homogenised lattice's peak and report whether the estimate held;
   7. run three iterations of a field loop and report the mass change.

   The results table records which models pass, as 0015's does.

7. **A cross-program check** lives in Clay's repository, not Puzzle's: Clay's tests run
   Puzzle's `design-check` on Clay's packages, so the contract is checked from both sides.

## Consequences

- An agent can take a part from a description to a checked, simulated design across both
  programs, with every Puzzle change reviewable and undoable.
- Evaluation tasks keep the tools usable by small models (0015's goal), and show where a
  workflow needs a better tool rather than a better model.
- Two servers mean two sets of tool descriptions in the agent's context. Tool lists stay
  compact, and skills load only when needed (0057).

## Alternatives considered

- **Puzzle proxies Clay's tools** (one server): simpler for the agent, but couples Puzzle to
  Clay's tool set and versions.
- **Clay calls Puzzle internally,** with the agent seeing only Clay: hides simulation's
  provenance and Puzzle's autonomy rules.
- **No evaluation tasks until Clay exists:** loses the early signal; a fake generator makes
  the tasks runnable now.

## Review questions

1. Should Puzzle's built-in agent be able to add Clay's MCP server itself (an MCP client in
   Puzzle), or is that left to outside agents at first?
2. Are generator builds rightly counted as solver time in budgets, or as their own budget
   line?
