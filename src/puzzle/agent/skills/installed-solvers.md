---
name: installed-solvers
description: which solvers this computer has (the six core always, extended ones only when chosen) and what to tell the user when a study needs one that isn't installed
adr: 0114
---
Read this when a study, analysis or physics needs a solver outside the core six, when a
run is refused with `solver_not_installed`, or when the user asks what Puzzle can solve
on this computer.

## What is installed

The core solvers (CalculiX, Elmer, Code_Aster, FEniCSx, Code_Saturne, OpenFOAM) are
always installed. The extended ones are installed only when the user chooses them, in
the Windows installer's page, the first-launch form, Settings > Solvers > Choose
solvers… or `puzzle solvers --choose`:

| Solver | Needed for |
| --- | --- |
| pynite | frames: load combinations, P-Delta, member checks, seismic |
| opencourant | explicit dynamics |
| moose | physics solved together, porous flow, phase field, level set, fluid-structure |
| palace | electromagnetic waves, capacitance and inductance matrices |
| openmc | radiation transport, nuclear heating, activation |
| cardinal | radiation transport with heat (and structure) fed back; brings openmc |

## Steps

1. `solvers_list` gives every solver's `group` (core or extended), `state` and `reason`,
   and `runs` (how a solve would run it here: native, container, machine, missing).
   States: `installed`, `installing` (being downloaded in the background),
   `not_chosen` (the user didn't choose it), `missing` (chosen or core, but not found
   or its install failed: `reason` says why).
2. `problems` lists a `solver_not_installed` warning for each study whose solver isn't
   ready; `next_steps` gives the Advisor's "Choose solvers…" step for it.
3. Prefer an installed solver that runs the analysis: `analysis_new` and Automatic pick
   installed ones first. Only when none does, tell the user which solver to choose, its
   size from `solvers_list`, and where: Settings > Solvers > Choose solvers…, or
   `puzzle solvers --choose moose --install` in a terminal.
4. OpenMC and Cardinal need nuclear data; the form offers ENDF/B-VII.1 and VIII.0.
   FENDL-3.2c and IRDFF-II are installed by hand (skill `nuclear-data`).

## Mistakes

- Don't try to install a solver: no tool does, by design. Installing downloads gigabytes
  onto the user's computer, so the user decides.
- Don't run a study whose solver is `not_chosen` or `installing`: the run is refused.
  Wait for `installing` to become `installed` (the user sees a message when it does).
- A source checkout (pixi) counts every solver as chosen; there only `runs.how ==
  "missing"` says one can't run.
