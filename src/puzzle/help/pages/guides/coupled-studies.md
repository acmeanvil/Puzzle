---
title: Coupled studies
section: guide
order: 98
keys: kind:coupled_study, section:coupled studies
summary: Two heat studies, each on its own component and mesh, solved together on MOOSE: one takes the other's temperature across a joint, the other the heat crossing it, until both agree.
adrs: 0111
---

Heat that crosses from one part to another is usually one study: both parts in one
component, joined by a contact (a bond conducts perfectly). A coupled study is for when
that won't do: each part is its own component and study, perhaps meshed at its own size
or starting at its own temperature, and the two are solved together so that what crosses
the joint agrees on both sides.

## Making one

Model → Studies → New coupled study… (or right-click Coupled studies in the tree) asks for
a study and its joint face, and the study and face it meets. The two studies need:

- solver MOOSE, one solve step each, both steady or both in time with the same time
  step and end time; heat transfer alone;
- the joint faces free of loads and conditions of their own: the coupled study gives
  them theirs.

Puzzle chooses which side takes the temperature: the less effusive one (k√(ρc), or k
when steady). The other side takes the heat leaving the first through the joint. The
first study chosen leads: MOOSE solves it with the second inside each pass.

## How it is solved

Each pass (each time step, in time) the second study solves with the heat flux it was
last given, its temperature on the joint is handed to the first, the first solves and
hands back the heat leaving through its joint face. Passes go on until the first's
residual at a pass's start has fallen by the **tolerance** (1e-8), at most **iterations**
(30). The **relaxation** (0.5) blends each pass's new temperature in the first study
with its last; at 1 a steady pair whose temperature-taking side is cooled or held
elsewhere can swing apart. If the log (a run's Solver output…) shows the Picard |R| lines
growing, lower it.

The meshes needn't match at the joint: temperatures are evaluated in the other side's
elements, heat fluxes taken from the nearest face element.

## Results

Running either study runs the pair. Each study keeps its own results under its own run,
and each run key covers the other study's setup, so changing either reruns both.

## See also

- [Contacts](help:panel:contacts): parts in one component, one study
- [Verification: heat transfer](help:verification:heat)
