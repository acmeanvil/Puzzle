---
name: coupled-studies
description: two heat studies on separate components and meshes solved together on MOOSE (MultiApps): temperature one way across a joint, heat flux the other, iterated until they agree (ADR 0111)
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

## Steps

1. Two components, each with its own geometry part, mesh recipe, material and
   `heat_transfer` physics. The joint faces are named selections on each (Part/Name),
   facing each other in place (the transfers match by position).
2. A study on each: solver `moose`, one solve step, both `stationary` or both
   `transient` with the same `time_step` and `end_time`. No sweeps or shoot-outs.
3. Leave the joint faces free of features: a face taking the other's temperature or heat
   can't have its own (refused).
4. MCP `coupled_study(first, first_face, second, second_face, name)`: one create. Puzzle
   picks the side that takes the temperature (the less effusive, k sqrt(rho c); k when
   steady) and returns it as `takes_temperature`; the first study leads.
5. Settings on the object, if needed (`edit`): `iterations` (30, per solve or time step),
   `tolerance` (1e-8), `relaxation` (0.5: each pass keeps half the lead's last
   temperature).
6. Run either study (`run_study`): it runs the lead, which solves both; each study keeps
   its own results and run, and its run key covers the other's setup.

## Mistakes

- Heat with anything else, other fields than `temperature` and `heat_flux`, studies on
  different solvers or step types: refused (`coupled_study`, with the reason).
- A study in two coupled studies, a face taking two exchanges, a face name not on the
  study's component: the problem `coupled_study`.
- Relaxation 1 on a steady pair where the side taking the temperature is cooled or held
  elsewhere: it can diverge (each pass's mismatch growing); keep 0.5, or lower it if the
  log shows Picard |R| growing.
- Tolerance far below the solves' own (Newton's 1e-8): passes stop gaining; 1e-6 is
  plenty for most transients and much faster.
