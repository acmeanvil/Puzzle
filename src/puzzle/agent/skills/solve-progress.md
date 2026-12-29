---
name: solve-progress
description: checking how a solve is going or why one failed, and following a result (a tip deflection, a reaction) while it solves
adr: 0054
---
Every solve keeps its progress: steps, increments (load or time steps) with their
cut-backs, each equilibrium iteration's residuals against their criteria, the solver's
warnings and errors (Code_Aster's French put in English), equations and memory. A
failed or stopped solve keeps it too, in its run folder.

## Why did a run fail, or how is it going

1. `run_progress("<study>")`: the newest attempt (a failed, stopped or running one
   included). Read `status`, `now` (one line: step, time, increment, iteration,
   residual), `cutbacks`, `failed`, `messages`, `diagnoses` (each has a `code` and
   plain advice), and `assessment` (for CalculiX static non-linear steps: whether a
   solution likely exists, why, what speaks against the verdict, and what to try next).
2. Act on the diagnosis and assessment, then run again with
   `submit(command={"command": "run_study", "study": "<study>"})`:
   - `friction_singular`: friction multipliers went singular. Check the contact's source
     face lies within its target, no source node is also held or a bolt end; try
     `type: "frictionless"` on the contact first, then friction.
   - `redundant_constraints`: a node held twice (contact plus a tie or a support).
   - `rigid_body`: something is not held; add a support, or a bond for parts held only
     by contact.
   - `fixed_increments`: the solve diverged with `fixed_increments` on and 0 cut-backs.
     Automatic stepping was never tried, so this does not tell whether a solution exists;
     turn off `fixed_increments` and rerun with automatic stepping (e.g. `increments: 20`).
   - `load_limit`: after cut-backs, secant stiffness collapsed below 0.5% of initial
     before giving up (plastic collapse, buckling/snap-through, or friction slip). Adding
     more increments will not pass this limit; measure capacity on a copy with a
     prescribed displacement, or change the physical problem (lower load, hardening,
     support, geometry).
   - `local_distortion`: the run stalled at a load fraction while overall stiffness stayed
     healthy and residuals pinned on one node (or a nonpositive Jacobian occurred). Adding
     more increments rarely helps; try first-order elements (`tet4` or `hex8`) or refine
     around that node on a copy.
   - `unheld_contact_gap`: increment 1 blew up on a model with contact. Set
     `weak_springs: "auto"` on a copy to tell a closing gap apart from an unseated body.
   - `cutbacks`: the steps are too large; raise the step's increments (stationary steps
     with contact or plasticity take `increments`), or hold the model before contact.
   - `chattering`: contact opening and closing in turn; more increments, or a softer
     contact (`stiffness: "fast"`). Only applies to models with contact.
   - `imprecise_solve` (Code_Aster `FACTOR_57`): MUMPS's answer failed the accuracy
     check on a large model. Set the study's `solver_settings.code_aster.refinement` to
     `FORCE` (Puzzle's default), or loosen it with the expert setting
     `MECA_STATIQUE.SOLVEUR.RESI_RELA = 1e-5`.
   - `not_converged` (CFD, OpenFOAM and Code_Saturne): a steady flow solve used all its
     `iterations` with a residual above its criterion. If it says still falling, it
     estimates how many more iterations: raise the step's `iterations` past that; if
     stalled, look at the mesh near walls and corners (`mesh_quality`) before anything
     else. The results exist but may be wrong.
   - `bad_setting`: the solver refused its input before solving; look at the study's
     `expert_settings` for that solver first.
3. `run_progress("<study>", run="<run id>")` reads a stored run's history instead (run
   ids from `runs`).

## Reading `assessment` (CalculiX static non-linear steps)

`run_progress` includes an `assessment` object with `verdict`, `confidence`, `cause`,
`summary`, `evidence` (numbers with units beside what each is compared with), `against`
(what speaks against the verdict), and `next_step` (`code` and concrete `action` using
today's tools).

Verdicts:
- `converged`: finished with no red flags. Still read `against` (e.g. very low end
  stiffness warns you are close to collapse; cut-backs warrant checking the result).
- `converged_suspect`: CalculiX exited cleanly, but the state looks wrong or jumped
  (`weak_springs_carry`, displacement > 10x model size, contact that never touched, or
  an elastic large-deflection branch jump). Do not trust the result before verifying.
- `likely_fixable`: failed, but overall stiffness stayed healthy (e.g. local element
  distortion pinned on one node, or chattering contact without collapse). Try the
  suggested numerical/mesh change on a copy rather than giving up on the design.
- `likely_no_solution`: failed after cut-backs with global stiffness collapse (or
  rigid-body blow-up at t = 0 with no contact). Do not waste runs doubling increments;
  check capacity or change the physical problem.
- `cant_tell_yet`: honest uncertainty (fixed increments with 0 cut-backs, unheld body
  with contact at t = 0, still running, or borderline signals). Follow `next_step` to
  settle it cheaply on a copy.
- `not_assessed`: solver or analysis step is outside scope (other solvers, thermal,
  modal, buckling, dynamics, or plain linear static without drift).

When to disagree with `assessment`:
- Read `against` every time. If the run folder (`.frd` or `job.inp`) was missing or
  truncated, the verdict rests on events alone and has lower confidence.
- Near full load (t > 0.90), small modelling choices (slight hardening, mesh density,
  boundary conditions) can move a limit load by a few percent.
- A large mid-step jump on a membrane or intentional post-buckled structure can be
  physically valid even if flagged `converged_suspect`; verify with finer increments.
- Zero active contact elements is benign if the gap was meant to remain open at that load.

Traps to avoid:
- **Halving increments and stopping at the same load is not proof of a load limit by
  itself.** A folding quadratic element (`tet10`) can stall at the exact same load
  fraction under 4x as many increments while global `.frd` stiffness stays healthy (~1.0);
  switching to first-order `tet4` or `hex8` solves it cleanly. Check `frd_stiffness_ratio`
  and `worst_residual_node_pinning` before calling a stall a load limit.
- **A coarser mesh converging is not proof a solution exists.** Coarse elements lock and
  raise plastic collapse loads by a few percent, so a near-miss overload can falsely
  converge on a coarser mesh.
- **A prescribed movement's peak reaction is not identical to the force limit.** Holding
  a whole face at uniform displacement is a different boundary condition from spreading a
  force over it; measured limits differed by about 2% in either direction. Treat a wanted
  load within about 5% of a displacement-driven peak as too close to call.
- **A finished solve can still be wrong.** Coarse increments can jump over a snap-through
  limit point onto an inverted branch or tunnel straight through a contact (`0` active
  contact elements); an unheld linear block can silently return huge drift; weak springs
  can absorb an overload (`weak_springs_carry`).
- **Fixed increments with 0 cut-backs never prove a solution exists.** A model at twice
  its collapse load diverges on increment 1 in the exact same way as a solvable elastica.
- **Do not stop a running solve on low stiffness alone.** Weakly hardened or near-limit
  solves can dip below 0.005 stiffness ratio and still converge cleanly.

## CFD runs (OpenFOAM, Code_Saturne)

- A steady flow solve is one increment of many iterations: `now` reads "iteration 170
  of 500" and the residual furthest from its criterion; progress is the iteration over
  the step's `iterations` setting.
- OpenFOAM's residuals are each field's initial residual (`Ux`, `Uy`, `Uz`, `p`, `k`,
  `epsilon`, `omega`, `T`) against its `residualControl` criterion (the step's
  `tolerance` sets p's and U's); it stops early once all are below (`Converged`).
  `continuity` has no criterion. At its iteration limit short of them it counts as
  converged when every residual fell three decades from its largest (turbulent runs
  stall near 1e-4, often in a component that is about zero, such as a spanwise `Uz`).
- Code_Saturne's time marches (transient steps) are followed by time, each time step an
  increment; their residuals measure change per step and aren't judged.
- Code_Saturne's are each variable's time residual (`velocity`, `pressure`, `k`,
  `epsilon`, `omega`, `temperature`); it always runs all its `iterations` and has no
  criterion, so Puzzle counts it converged when every residual fell three decades from
  its largest. A heat-transfer channel converges much faster with `pseudo_time_step`.

## Follow a result while it solves (trackers)

A probe with `track: true` whose `source` is the study is followed while it solves and
plotted in the Solution panel (and in `run_progress` as `trackers_last`):

```
submit(command={"command": "create", "kind": "probe", "data": {"name": "Tip deflection",
  "source": "<study id>", "type": "selection", "selection": "Part/Tip",
  "quantity": "displacement:y", "reduction": "min", "track": true}})
```

- Types: `point` (needs `point`, metres), `selection` (max, min or mean), `reaction`
  (the force a selection takes). Quantities: `displacement` (`:total`, `:x`, `:y`,
  `:z`), `temperature` (or `temperature:value`), reactions.
- CalculiX follows all of them; Code_Aster, in nonlinear static solves, follows up to
  four columns: a displacement component over a selection (max, min, mean), a point's
  displacement, a reaction (a magnitude takes three columns, one per component), in
  the probes' order; FEniCSx and Elmer follow
  displacement and temperature (point and selection probes, not reactions) at every
  time step. Others are noted as not tracked and still work on the finished result
  (`probes`).
- Progress comes from CalculiX, Code_Aster, FEniCSx, Elmer and MOOSE: time steps (or
  harmonic frequencies, counted k of n) and nonlinear iterations (Picard or Newton on
  FEniCSx, `ComputeChange` on Elmer, as a relative change against the tolerance; on
  MOOSE Newton's residual over its first, `relative`, against the looser of nl_rel_tol
  and nl_abs_tol over the first; physics solved together also give each physics' part,
  `temperature`, `displacement`, `electric potential`, `contact`, over the same first
  residual and against the same criterion, so the one still above it is the physics
  holding Newton back). MOOSE's cut-backs show as attempts of one time step
  (a frictional static step's pseudo-step too); it prints "Aborting as solve did not
  converge" after every failed attempt, so read `final` for whether it gave up. Its
  probes aren't followed while solving.
- Palace (ADR 0111) reports each solve of a sweep as an increment: a frequency (counted
  over every excited port: 82 for 41 frequencies and two ports), a time step, or a
  terminal; its linear solve as one iteration, `linear`, Palace's own reduction (f^n
  from "avg. reduction factor") against the config's Linear.Tol; an adaptive sweep's
  greedy iterations as `sweep error` against `adaptive_tolerance`; an eigen solve's
  SLEPc iterations as `eigen error` against the step's tolerance (the first unconverged
  pair's, so it is large until the last). A linear solve that did NOT converge is a
  `diverged` event; Palace goes on to the next frequency. Its probes aren't followed.
- A linear solve has one increment: nothing to follow while solving.

## The solver's own words

When `run_progress` doesn't explain it (no diagnosis, or the user asks what the solver
said), read the logs with `run_log`:

- `run_log(study=..., problems=true)`: the error and warning lines of the newest
  attempt, by each solver's markers (CalculiX `*ERROR`/`*WARNING`, Code_Aster's message
  codes `<F>`, `<E>`, `<S>` and alarms `<A>`, Elmer `ERROR::`, OpenFOAM `FOAM FATAL`,
  MOOSE `*** ERROR ***` and `*** Warning ***`, Palace `--> Warning!` and MFEM's
  `Verification failed`),
  with `counts` over all of them.
- `pattern` (a regular expression, any case) with `context` lines around, e.g.
  `pattern="MODELISA8_14", context=8` for a Code_Aster message's whole box.
- `run=<id prefix>` reads a stored run's folder instead.
- No logs: the run folder was cleared, or the run was reused from an identical one.

The user reads the same logs in a window: a run's right-click Solver output…, Results →
View → Solver output…, or Open in window beside the message tabs (the Output tab as it
grows, or on the Solution tab the run's logs); search, errors and warnings coloured,
Next problem. In a terminal: `puzzle log PROJECT --study S --problems`.

## Several studies

Run them one at a time (`run_study`, never in a batch), a study that another reads
through a transfer first (ADR 0073: the GUI's Run all and `puzzle run --all` use the
same order); if one fails, read its `run_progress`, then go on with the rest.

## Mistakes to avoid

- Don't start with the solver log to find out why a run failed: `run_progress` has it
  in English, with the diagnosis and assessment; `run_log` is the next step, not the
  first.
- A stall (no progress for minutes) is not a failure: a big factorisation can be quiet.
  Check `now` again before suggesting a stop; only the user stops a run (the Solution
  panel's Stop).
