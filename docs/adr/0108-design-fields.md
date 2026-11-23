# 0108. Design fields: results that drive the design, and the loop that iterates them

- Status: Proposed
- Date: 2026-11-22

## Context

Field-driven design (nTop's term) uses a simulation's results as inputs to the geometry:
- stress grades a lattice's density;
- strain energy sets wall thickness;
- temperature sizes cooling channels.

Clay (0100) works this way. It needs:
- results out of Puzzle in a form it can read, with units, smoothed, on the regions it
  designs;
- a loop: design, simulate, export fields, redesign, until the design stops changing.

Puzzle has:
- point-cloud exports (0043);
- derived results (0025);
- result operators (0062);
- design packages that carry fields (0101);
- generators that take fields in (`--field`, 0102);
- optimisation's run caching and versions (0063, 0059).

What's missing:
- a design-oriented field export (smoothed, normalised, on a grid or on the design's
  regions);
- a loop object that iterates a generator with fields;
- convergence for that loop.

## Decision

1. **Design field export.** From a run, any result field or derived quantity is exported as
   a field in a design package (0101). Typical fields:
   - von Mises stress;
   - strain energy density;
   - principal stress directions;
   - temperature and heat flux magnitude;
   - safety factor (0026);
   - displacement.

   Options:
   - **where:** at nodes, at element centres, or on a regular grid (a spacing, inside the
     part only);
   - **which regions:** bodies or selections, default all;
   - **smoothing:** a filter radius, a Gaussian over neighbours. Mesh noise and singular
     peaks at supports shouldn't drive the design. Peaks at known singularities (point
     loads, re-entrant corners) can be clipped at a percentile;
   - **normalising:** none, by a value (an allowable stress, giving utilisation), or 0–1 over
     the region;
   - **steps:** one step, the envelope over steps or combinations (the worst case), or one
     field per step.

   Units are SI and stated per column.

2. **A field loop** is a project object (kind `field_loop`, beside optimisations). It names:
   - a geometry with a generator (0102);
   - a study;
   - one or more design fields to export (item 1), each passed to the generator by name
     (`--field stress=…`);
   - stopping rules, any of:
     - the change in mass (or any output, 0062) between iterations below a tolerance;
     - the largest change in the exported field below a tolerance;
     - the most iterations;
     - a budget (0063's).

   Each iteration:
   1. builds the design with the previous iteration's fields (the first with none, or with
      starting fields);
   2. meshes and runs the study;
   3. exports the fields.

   Iterations are stored runs, cached by their generator keys, so a stopped loop resumes.

3. **Results of a loop:**
   - a table of iterations (outputs, field change, time);
   - plots of each output against iteration;
   - the design at any iteration opened as a geometry;
   - **Apply iteration**, which fixes the generator's inputs to that iteration's fields:
     one command, a version first (0059), as Apply best does in 0063.

4. **With optimisation.** A field loop's final design can be an optimisation's point, so an
   optimisation varies a field loop's settings (target utilisation, minimum density). Each
   point is then a converged loop. This is expensive and said so; response surfaces (0063)
   are the way.

5. **What the design program does with fields is its own business.** Puzzle doesn't
   prescribe density-from-stress rules. Clay holds those, and a test generator in Puzzle's
   tests holds a simple one (item 7).

6. **Twins:**
   - `puzzle design-fields PROJECT RUN --field von_mises --grid 2mm --smooth 3mm --out PATH`;
   - `puzzle field-loop PROJECT NAME [--resume] [--budget N]`;
   - MCP `design_fields_export`, `field_loop_run` (at act in budget) and
     `field_loop_iterations`;
   - skill `field-driven-design`.

7. **Tests:**
   - **export:** a linear stress field exported on a grid exactly; smoothing of a known
     noisy field; normalisation; the envelope over two combinations;
   - **the loop, fully stressed design:** a stepped bar under axial load and a test
     generator that sets each segment's area to F/σ_allow from the exported stress. The
     loop reaches the closed-form areas (every segment at σ_allow) within tolerance, in the
     number of iterations the fixed-point iteration predicts. A second case adds self-weight
     so the answer differs per segment;
   - resume after stop; a failed build stops the loop with its reason; Apply iteration is
     undoable.

## Consequences

- Clay's field-driven design runs with Puzzle's solvers, caching and history. Every
  iteration is a traceable run, not a file passed by hand.
- Loops may oscillate or creep. The stopping rules and the iteration plots make that
  visible; damping (relaxing between iterations) is the generator's choice, and the skill
  shows how.
- Exports are smoothed by design. They are inputs to a design, not results to report, and
  the export's settings say so in its provenance.

## Alternatives considered

- **Point-cloud exports only (0043):** they exist, but without smoothing, normalising,
  regions or a loop, every design program would redo them.
- **Running the loop in the design program,** calling Puzzle per iteration: possible over
  the CLI, but each program would rebuild caching, resume and history. Puzzle has them.
- **Topology optimisation instead:** a different method with its own sensitivities; out of
  this series (0100).

## Review questions

1. Should Puzzle offer simple built-in rules (density ∝ utilisation, with bounds) for
   generators that want them, or leave all rules to the design program?
2. Grid exports: a regular grid only, or also an octree (finer where the field varies)?
