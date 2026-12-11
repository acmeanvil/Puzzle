---
name: coupled-studies
description: two studies solved together on MOOSE (MultiApps): heat across a joint between two heat studies, or a heat study and a structure study passing temperature and contact pressure (ADR 0111)
adr: 0111
---
Read this when heat crosses between two components that are each their own study: parts
meshed apart at different sizes, a part whose study must start at its own temperature,
or a model the user wants kept as two studies. Where both parts can sit in one component
with a contact (a bond conducts perfectly), one study is simpler and faster: prefer it.

A coupled study (kind `coupled_study`) names two studies and what crosses between them.
MOOSE solves the first (the lead) with the second as its sub-application; each pass, one
side takes the other's temperature on its joint face, the other takes the heat leaving
through it, until the lead's residual at a pass's start falls by `tolerance`.

## Two heat studies across a joint

1. Two components, each with its own geometry part, mesh recipe, material and
   `heat_transfer` physics. The joint faces are named selections on each (Part/Name),
   facing each other in place (the transfers match by position).
2. A study on each: solver `moose`, one solve step, both `stationary` or both
   `transient` with the same `time_step` and `end_time`. No sweeps or shoot-outs.
3. Leave the joint faces free of features: a face taking the other's temperature or heat
   can't have its own (refused).
4. MCP `coupled_study(first, second, first_face, second_face, name)`: one create. Puzzle
   picks the side that takes the temperature (the less effusive, k sqrt(rho c); k when
   steady) and returns it as `takes_temperature`; the first study leads.
5. Settings on the object, if needed (`edit`): `iterations` (30, per solve or time step),
   `tolerance` (1e-8), `relaxation` (0.5: each pass keeps half the lead's last
   temperature).
6. Run either study (`run_study`): it runs the lead, which solves both; each study keeps
   its own results and run, and its run key covers the other's setup.

## A heat study and a structure study

Read this when the user wants heat and stress solved as two studies that still agree:
the structure's thermal expansion from the heat's temperature, the heat across a contact
whose conductance follows its pressure (`conductance_per_pressure`, h = h0 + a p), each
study kept on its own. One study solving both (the component's `thermal_expansion`
coupling) gives the same answer in one input; the pair is for keeping them apart.

1. One component (or two alike: the same part, body and contact names) with
   `heat_transfer` and `solid_mechanics` physics, materials with conductivity, E, ν and
   thermal expansion, the contact frictionless with its `conductance` and
   `conductance_per_pressure`.
2. Two studies, solver `moose`, one step each, the step's `physics`
   `["heat_transfer"]` in one and `["solid_mechanics"]` in the other. Steady: both
   `stationary`. In time: the heat `transient` (`time_step`, `end_time`) and the
   structure still `stationary`: it is solved at each of the heat's times,
   quasi-statically (`coupled.paced`), a result step per time. Small strain (no
   `geometric_nonlinearity`), no frictional contact, no structure `transient` step
   (dynamics): refused so far.
3. MCP `coupled_study(first=<heat study>, second=<structure study>)`, no faces: an
   exchange `body_temperature` per body of the structure the heat also has, and
   `contact_pressure` per contact with a conductance per pressure. The heat study leads.
4. Run either. The structure's results include the temperature it was given.

## Mistakes

- A study solving two physics, a structure crossing with another structure, studies on
  different solvers or step types (but a transient heat study with a stationary
  structure), the structure given a transient step: refused (`coupled_study` or
  `unsupported`, with the reason).
- A study in two coupled studies, a face taking two exchanges, a face name not on the
  study's component: the problem `coupled_study`.
- Relaxation 1 on a steady pair where the side taking the temperature is cooled or held
  elsewhere: it can diverge (each pass's mismatch growing); keep 0.5, or lower it if the
  log shows Picard |R| growing.
- Tolerance far below the solves' own (Newton's 1e-8): passes stop gaining; 1e-6 is
  plenty for most transients and much faster.
