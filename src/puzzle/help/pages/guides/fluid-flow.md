---
title: Flow and convection
section: guide
order: 97
keys: physics:fluid_flow
summary: Set up an incompressible flow on Code_Saturne, OpenFOAM or MOOSE, laminar or turbulent, with a temperature carried by the flow, run it, read it and compare the solvers.
adrs: 0012, 0016, 0111
---

Puzzle solves steady incompressible flow, laminar or turbulent (RANS), on Code_Saturne
and OpenFOAM, and flow that changes in time on Code_Saturne. MOOSE solves steady
laminar flow, with or without a temperature, steady k-epsilon flow without one, laminar
flow in time, and flow against a flexible structure (fluid–structure interaction). A
temperature can ride on the flow:
forced convection from heated walls into a fluid whose properties don't change with
it. The solvers run in their containers, so Docker or Podman must be installed;
Settings > Solvers says whether they can run here.

## How to set up a flow

1. Make the geometry of the fluid, not of its pipe: one body that the fluid fills.
   Name a face selection for each inlet, outlet, wall and symmetry plane. A 2D section
   works too (Model → Symmetry → Model type (3D, 2D planar, axisymmetric)…): Puzzle
   solves it one cell thick.
2. Give the body a fluid from the library: Materials → Add material… (Water, Air and
   six gases at 20 °C). A flow needs density and dynamic viscosity; a temperature also
   thermal conductivity and specific heat.
3. Model → Physics and loads → Add physics → Fluid flow.
4. Add the boundaries with the component's right-click → Add load or support → Fluid
   flow (or Model → Physics and loads → Add load or support once the physics is there):
   - **Velocity inlet**: the speed U into the fluid, normal to the face. For turbulent
     flow also its turbulence intensity (a fraction, 0.05 by default) and hydraulic
     diameter (by default 4A/P of the face).
   - **Pressure outlet**: the pressure p there (0 Pa by default). On Code_Saturne every
     outlet must have the same pressure.
   - **Wall (no slip)** and **Symmetry**. A boundary face in no selection is a wall on
     Code_Saturne and OpenFOAM; MOOSE refuses it, so there give every boundary face a
     condition.
5. Choose laminar or turbulent on the physics in Properties: Turbulence model is
   Laminar, k-epsilon or k-omega SST (with wall functions; MOOSE has k-epsilon only).
6. For a temperature, add Heat transfer to the same component: a Temperature on the
   inlet (needed) and on walls, a Heat flux into the fluid on a wall, or Convection
   (Code_Saturne only). Other walls are adiabatic.
7. Model → Studies → New study…: a stationary study on Code_Saturne, OpenFOAM or MOOSE, then
   run it with Model → Run → Run study.

## How to read the result

Flow results are per cell: velocity, pressure and temperature, and for turbulent flow
the turbulent kinetic energy and turbulent viscosity. The outlet's pressure is the
level: an outlet at 100 Pa reads 100 Pa there. Window → Solution shows the residuals
as the solve goes; a steady run whose residuals have all fallen three decades from
their peak counts as converged.

<!-- key: coupling:fluid_structure_interaction -->
## Flow against a flexible structure (MOOSE)

When a fluid and an elastic structure push each other, as with a liquid column on a
piston, a flap in a stream or a pipe wall swelling under the pressure inside, MOOSE
solves both in one study. The flow's pressure and friction load the structure, and the
structure's motion moves the fluid's boundary. The fluid's mesh follows the structure.

1. Make one part with two bodies that touch: the fluid and the structure. Share faces
   (on by default) gives them common nodes where they meet.
2. Give the fluid a fluid material (Water, Air or a gas) and the structure an elastic
   one. Each body needs only its own physics' properties.
3. Add Solid mechanics and Fluid flow to the component. Put supports and loads on the
   structure's faces, and give every outer face of the fluid a velocity inlet, pressure
   outlet (at least one), wall or symmetry.
4. Model → Physics and loads → Couplings… and tick Fluid–structure interaction.
5. Use a first-order mesh, then make a stationary or transient study on MOOSE whose step
   names no physics. In time, the scheme is backward Euler or BDF2.

Read the velocity and pressure in the fluid and the displacement and stress in the
structure. The flow must be laminar, the structure linear elastic under small
deflection, and there may be no contacts and no heat beside it. Reactions are not read
yet.

A flow in time on its own (no structure) is solved the same way, laminar and without a
temperature, on a fixed mesh.

## How to compare the two solvers

Model → Run → Run shoot-out… (or the study's right-click) solves the study on its own
solver and on the other on one mesh and compares the velocity cell by cell: the laminar
channel benchmark agrees to 0.16 %. See [Studies and solvers](help:guides/studies-and-solvers).

## Options worth knowing

- Iterations: the step's `iterations` setting, 500 by default on Code_Saturne and 2000
  on OpenFOAM. OpenFOAM stops early once its residuals are below their targets; the
  step's `tolerance` sets the pressure's and velocity's.
- Pseudo time step (Code_Saturne): its default 0.1 s is slow for a temperature that
  conduction dominates; a larger one reaches steady state in fewer iterations.
- A flow in time (Code_Saturne; MOOSE when laminar and without a temperature): a transient step with a time step and end time;
  Output every k keeps every k-th time. The heat physics' initial temperature starts it.

## Mistakes to avoid

- Wall functions under-predict friction by about 15 % at a friction Reynolds number
  near 400; the turbulence models are benchmarked at a Reynolds number of 1e5.
- Heat with no inlet temperature is refused: give the inlet a Temperature.
- Mass flow inlet is in the list but neither solver writes it yet: use a velocity inlet
  with U = ṁ / (ρ A).
- OpenFOAM has no convection wall and no transient flow yet: use Code_Saturne.
- MOOSE solves steady flow, and laminar flow in time without a temperature, on a
  first-order 3D mesh with flat velocity inlets. k-omega SST, a temperature in turbulent
  flow or in time, turbulent flow in time, convection walls, 2D models and
  unselected boundary faces are refused there. Laminar flow is solved by Newton, so the
  step's iterations and pseudo time step don't apply and its tolerance is Newton's;
  k-epsilon flow is solved by SIMPLE, whose iterations are the step's (2000 by
  default), and a tolerance is refused there.
- Two selections whose names differ only in case or punctuation are refused: the
  solvers' boundary names would meet.

## For agents and scripts

The agent's skills are `cfd` and, for a flexible structure, `fluid-structure-interaction`. It builds the physics with [submit](help:mcp:submit),
checks a study with [check_study](help:mcp:check_study), follows the residuals with
[run_progress](help:mcp:run_progress) and compares the solvers with
[solver_shootout](help:mcp:solver_shootout). From a terminal, `puzzle run PROJECT
--study NAME --shootout openfoam`.

## See also

- Theory: [Flow (CFD)](help:theory/cfd).
- Verification: [Flow](help:verification/cfd).
- [Choosing an analysis](help:guides/analyses)
- [Studies and solvers](help:guides/studies-and-solvers)
