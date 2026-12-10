---
name: phase-field
description: a phase field on MOOSE (Allen–Cahn order parameter or Cahn–Hilliard concentration): grain or phase boundaries moving by curvature, phases separating and coarsening (ADR 0111)
adr: 0111
---
Read this when the user wants interfaces between phases or grains to move on their own:
a grain shrinking by its curvature, a precipitate coarsening, a mixture separating
(spinodal decomposition), a droplet settling into equilibrium with its matrix.

Puzzle solves one phase variable phi between 0 and 1 on MOOSE's phase_field module, with
the double-well free energy W phi² (1 − phi)² plus kappa/2 |∇phi|²:

- `allen_cahn`: phi an order parameter (which grain or phase a point is in), not
  conserved; interfaces move toward their centre of curvature at v = m σ H (H the sum of
  the principal curvatures).
- `cahn_hilliard`: phi a concentration, conserved: it only moves by diffusion down the
  chemical potential mu = f'(phi) − kappa ∇²phi.

## Steps

1. Geometry: one body per region that starts in a different phase (a disc inside a
   square, bodies of one part sharing faces), or a single body with noise. A thin slab
   one element thick is a 2D model (2D models aren't written for MOOSE yet).
2. A material on every body (any: the phase field reads no property).
3. The physics, in one edit: `{"op": "append", "path": "physics", "value": {"type":
   "phase_field", "settings": {"phase_model": "allen_cahn", "interface_width":
   "50 um", "interface_energy": "1 J/m^2", "interface_mobility": "1e-9 m^4/(J*s)"},
   "features": [...]}}`. Settings, in measurable terms (Puzzle makes W, kappa and L or M
   of them):
   - `phase_model`: `allen_cahn` (default) or `cahn_hilliard`.
   - `interface_width` δ (m): the tanh profile ½(1 + tanh(2x/δ)), about its 10–90 % width.
     W = 12 σ/δ, kappa = 3 σ δ / 2.
   - `interface_energy` σ (J/m²).
   - `interface_mobility` m (m⁴/(J·s), Allen–Cahn): L = 2m/(3δ).
   - `diffusivity` D (m²/s, Cahn–Hilliard), the same in both phases: M = D/(2W).
4. Features: `initial_phase` on each body (`phi`, and `noise`, a uniform random spread
   about it, seeded so a run repeats); `phase_value` on faces to hold phi there. Faces
   left alone pass nothing (zero gradient, no flux), which also makes them symmetry
   planes.
5. Mesh: elements of δ/6 or finer across the interface (δ/4 moved a curved interface
   2.3 % fast, δ/8 0.5 %); first or second order.
6. A study with solver `moose` and one `transient` step: `time_step`, `end_time`,
   `time_scheme` `backward_euler` or `bdf2`. A step should move an interface by a small
   part of δ.
7. Results: `phase` and (Cahn–Hilliard) `chemical_potential` (J/m³) at the nodes;
   globals `free_energy` (J, it only falls) and `phase_content` (∫phi dV, m³: constant
   under Cahn–Hilliard).

## Mistakes

- Steady steps, Crank–Nicolson (it rings after a sharp start), a phase field beside
  another physics, two initial phases on one body, a width, energy or rate of zero:
  refused.
- Meshing coarser than the interface: the profile can't be resolved and interfaces
  stick to the mesh or move at the wrong speed.
- Reading a radius from `phase_content` under Cahn–Hilliard without the matrix's share:
  each phase holds mu/(2W) away from 0 or 1.
- Nodes on a face two starting bodies share take one of their values, so the start is
  sharp to an element; it relaxes into the tanh profile within a few steps.
