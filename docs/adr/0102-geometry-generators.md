# 0102. Geometry generators: an outside program builds the geometry from Puzzle's parameters

- Status: Proposed
- Date: 2026-11-22

## Context

Puzzle's parameters (numbers, sliders, parameter sets; 0062) drive its own history steps, and
its sweeps and optimisation (0018, 0063) vary them. A design built in another program (Clay,
or a CadQuery/build123d script) can't be driven this way. Every change is a manual export and
re-import, so neither the parameter loop (0100) nor an optimisation over a lattice's cell size
or a wall thickness is possible.

0062 already runs user code safely:
- a separate `scripts` environment, in a sandbox;
- only in a trusted project (`puzzle/trust.py`);
- with time limits.

The same rules fit a program that builds geometry.

## Decision

1. **A geometry may come from a generator.** `Geometry.generator` (instead of `source` or
   `history`) names:
   - the generator by its registered name;
   - the design it builds: a file or folder copied into the project, `designs/<name>/`;
   - its parameters, each a value or the name of a Puzzle parameter;
   - which parts of the result to use.

   The result is a design package (0101), imported as 0101 says. Selections, fields and
   contacts follow its names.

2. **The contract.** A generator is a program run as:

   ```text
   <command> build <design> --set name=value[unit] ... [--field name=path ...] --out <folder>
   ```

   It writes a design package into `<folder>` and exits 0. Otherwise it exits non-zero with
   a message on stderr, which Puzzle shows as the failure's reason. `--field` passes design
   fields in (0108). `<command> describe <design>` prints the design's parameters (name,
   unit, default, bounds) as JSON, so Puzzle can offer them.

3. **Registered per user, never per project.** Generators are listed in
   `<user data dir>/generators.toml` (name → command, environment). A project names a
   generator only by its registered name, so opening a project can't run a program the user
   didn't install. A generator also runs only in a trusted project (0062's gate), in a
   separate process with a time limit, and is cancelled with the job.
   - Clay registers itself as `clay`.
   - A built-in `python` generator runs a CadQuery or build123d script in the `scripts`
     environment, sandboxed as 0062's scripts are.

4. **Cached by what it was built from.** The generator key is the hash of:
   - the design's files;
   - the resolved parameter values (in SI);
   - the fields passed in;
   - the generator's name and version (from `describe`).

   Results are kept in `.puzzle/generated/<key>/`, so a value already built is never built
   again, as a run is never solved twice (0033). The geometry's hash is the package's, so
   studies go out of date when the design or a value changes.

5. **Parameters drive it like any history.** A generator parameter may name a Puzzle
   parameter, so:
   - sliders preview it (on release; a build can take seconds);
   - sweeps and optimisations vary it;
   - a failed build is an infeasible point with its reason, never a crash of the
     optimisation (0063 item 3).

   Points that change the geometry remesh; where only a lattice's density changes, route B
   (0104) needs no new geometry at all.

6. **Builds are jobs.** A build runs through the job runner (0067) with progress, cancel and
   its log. In a sweep or optimisation, builds run before solves and count against an
   agent's budget (0015) as solver time does.

7. **GUI:**
   - Geometry → New from a generator… picks a generator and a design and lists its
     parameters (from `describe`), each a value or a parameter;
   - the geometry's Properties shows the generator, the key and the last build's log;
   - Rebuild forces a build.

8. **Twins:**
   - `puzzle generators` (list, add, check);
   - `puzzle generate PROJECT GEOMETRY [--set ...]`;
   - MCP `generator_list`, `generator_describe` and `generator_run`. A build at "propose"
     is a proposal; it executes a program, so building needs "act in budget" or above.
   - Skill `geometry-generators`.

9. **Tests:**
   - a fake generator (a Python script writing a box package of a given size) built, cached
     and rebuilt on a change;
   - an optimisation over its width finding the closed-form best (0063's beam);
   - a failing build marked infeasible with its message;
   - an unregistered generator refused;
   - an untrusted project refused;
   - a CadQuery script through the `python` generator;
   - cancelling a slow build.

## Consequences

- The parameter loop works for any program that follows the contract, and Puzzle's
  optimisers (Bayesian, robust) apply to designs made elsewhere.
- Builds add time to each point; caching and response surfaces (0063) are the defence.
- The contract is a second interface to keep stable, beside the package schema. `describe`
  reports the contract version.
- Projects that use a generator need it installed to rebuild. Without it, the last cached
  build still meshes and runs, and a rebuild is refused with the generator's name.

## Alternatives considered

- **Re-import by hand after each change:** what exists; no loops.
- **Generators named by command in the project file:** convenient, but opening a project
  could run anything.
- **A Python plugin API inside Puzzle:** ties generators to Python and to Puzzle's process;
  a command line works for Rust, Python and anything else.

## Review questions

1. The `python` generator for CadQuery and build123d scripts: in this ADR, or later?
2. Should a slider rebuild while dragging for fast generators (a measured build time under
   some limit), or always on release?
