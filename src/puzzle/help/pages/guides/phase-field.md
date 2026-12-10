---
title: Phase field
section: guide
order: 99
keys: physics:phase_field
summary: Interfaces that move on their own on MOOSE: grains shrinking by their curvature (Allen–Cahn) and phases separating or coarsening while conserved (Cahn–Hilliard), set up by the interface's width, energy and speed.
adrs: 0111
---

A phase field describes where each phase or grain is by a smooth variable φ, 0 in one
and 1 in the other, with a narrow interface between. Puzzle solves it on MOOSE's
phase_field module, with one of two equations:

- **Allen–Cahn**: φ is an order parameter, not conserved. Interfaces move toward their
  centre of curvature, so a round grain shrinks and vanishes: grain growth, the motion
  of a boundary under its own tension.
- **Cahn–Hilliard**: φ is a concentration, conserved. It moves only by diffusion, so
  a mixture separates into its phases and small particles give way to large ones:
  spinodal decomposition, coarsening, a droplet in equilibrium with its matrix.

## How to set it up

1. Make the geometry: one body for each region that starts in a different phase, as
   bodies of one part that share faces (a disc inside a square), or a single body that
   starts mixed. Give every body a material; the phase field reads no property from it.
2. Model → Physics and loads → Add physics → Phase field.
3. In Properties, choose the model and describe the interface:
   - **Interface width** δ: about the 10–90 % width of its profile.
   - **Interface energy** σ, per area.
   - **Interface mobility** (Allen–Cahn): how fast it moves, v = m σ H with H its
     curvature.
   - **Diffusivity** (Cahn–Hilliard): how fast the phases' content diffuses.

   Puzzle turns these into the free energy's barrier W = 12σ/δ, the gradient
   coefficient κ = 3σδ/2 and the mobility the equation needs.
4. Add an **Initial phase** to each body: its starting φ, and a noise, a random spread
   about it that starts a separation. Add a **Fixed phase** on faces where φ is held.
   Other faces pass nothing, so they act as symmetry planes.
5. Mesh it with elements of about δ/6 or smaller: the interface must be resolved.
6. Model → Studies → New study…: a transient study on MOOSE, with a time step that
   moves an interface by a small part of δ, backward Euler or BDF2.

## How to read the result

The phase and, for Cahn–Hilliard, the chemical potential (J/m³) are drawn at the nodes,
one step per output time. Two whole-model values come with each step: the free energy
(J), which only falls, and the phase content, the integral of φ over the model (m³),
which Cahn–Hilliard keeps constant.

## Mistakes to avoid

- A mesh coarser than the interface: it moves at the wrong speed or sticks to the
  elements.
- Expecting a steady state from a steady step: a phase field evolves in time, so only
  transient steps are taken, and Crank–Nicolson is refused (it rings after a sharp
  start).
- Under Cahn–Hilliard each phase holds a little of the other at equilibrium (μ/2W), so
  take that out before reading a particle's size from the phase content.
- A phase field beside other physics is not solved yet.

## For agents and scripts

The agent's skill is `phase-field`. It adds the physics with [submit](help:mcp:submit)
and reads the free energy and phase content as global results.

## See also

- Verification: [Phase field](help:verification/phase-field).
- [Choosing an analysis](help:guides/analyses)
- [Studies and solvers](help:guides/studies-and-solvers)
