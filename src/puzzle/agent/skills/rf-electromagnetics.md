---
name: rf-electromagnetics
description: Palace: a cavity's eigenmodes, frequencies and Q, conducting and absorbing walls; electrostatic capacitance matrices; inductance matrices from surface currents; em_results (ADR 0111)
adr: 0111
---
Read this before setting up a resonator, a cavity filter or anything at radio or
microwave frequencies where the wavelength is comparable to the part: the physics
`electromagnetic_waves`, solved by Palace. (Low-frequency coils, eddy currents and
induction heating are magnetic fields instead: the eddy-currents skill.)

## What runs today

- A `modal` step: eigenmodes. Settings `modes` (how many, default 6) and
  `lowest_frequency` (Hz, the modes are sought above it). Without it Puzzle takes
  c / (2 D √(εr μr)), D the model's diagonal: below any closed cavity's first mode.
  Ask for a few more modes than you need: degenerate pairs come together.
- Electrostatics on Palace (solver `palace`, a `stationary` step): each
  `electric_potential` face is a terminal, `ground` faces are 0 V. Palace solves each
  terminal on its own and reports the Maxwell capacitance matrix; Puzzle sums the
  solutions at the potentials given, so `electric_potential`, `electric_field` and
  `electric_energy` match Elmer's and FEniCSx's (the capacitor benchmark: C within
  1e-9). No `surface_charge` on Palace (refused): use Elmer or FEniCSx for that.
- Magnetostatics on Palace (physics `magnetic_fields`, a `stationary` step, solver
  `palace`): inductance between sheets of current, for thin conductors (traces, foils,
  sheet busbars) where a coil body would be too thin to mesh. Model the space the field
  fills (air between and around the conductors) as the body; the conductors' faces are
  `magnetic_insulation` (Palace's perfect conductor: the flux stays tangential); each
  source is a `surface_current` on a face closing the circuit, values `I` (A) and the
  direction it flows across the face, `x`, `y`, `z` (global axes; dimensionless). The
  face must let a uniform current flow straight across it, from one conductor to the
  other (a rectangle); a radial sheet (a coax's end) isn't written. A face left alone
  is magnetic symmetry (the flux crosses it normally). Results: `inductance` (the
  matrix, H, by source in the order of the surface current features),
  `magnetic_energy` (½ Iᵀ M I at the currents given) and `magnetic_flux_density`.
  Benchmark: shorted parallel-plate lines, L = μ0 h l / w to 1.3e-10, no mutual
  (`tests/integration/test_palace_inductance.py`). Coils as bodies (`coil_current`,
  `stranded_coil`) are Elmer's and FEniCSx's: Palace refuses them.
- Driven sweeps (S-parameters), ports and transients on Palace are not built yet:
  refused with code `unsupported`.

## Model

- The body is the space the waves fill (air, a dielectric); every body needs
  `relative_permittivity`. Optional: `relative_permeability` (default 1),
  `loss_tangent`, `electrical_conductivity` (losses, so the quality factor drops).
- Boundary features (faces of the body):
  - `perfect_conductor`: a metal wall with no loss.
  - `surface_impedance`: a real metal wall, `sigma` (S/m; copper 5.8e7) and
    `thickness` (0 = thick, the usual case once it is a few skin depths). This is what
    gives a cavity its Q.
  - `absorbing_boundary`: open space (first order), for radiating structures.
  - A face with none of these is a perfect magnetic wall: right on a symmetry cut where
    the magnetic field is normal, wrong on an outer wall you forgot.
- Each element has one attribute in Palace: material selections must not overlap, nor
  the boundary selections (refused with `unsupported`).
- Mesh: about λ/6 at the highest frequency with Palace's default order 2 (solver
  setting `order`); 12 mm on a 2.4 GHz cavity (λ = 125 mm) gave five digits.

## Results

- One step per mode, its value the frequency (Hz); the global field `quality_factor`
  (10^9 and up for lossless walls); `electric_field` and `magnetic_flux_density` at the
  nodes (each mode's shape: E at its peak, B a quarter period later).
- Check: a closed rectangular box's modes f = c/2 √((m/a)² + (n/b)² + (p/d)²) came within
  0.014 %, copper walls' Q within 0.02 % of Pozar's formula
  (`tests/integration/test_palace.py`).

## Reading them back

`em_results` with the study's name: each mode's frequency (Hz) and quality factor, and
matrices (the capacitance matrix in F, rows and columns by terminal in the order of the
electric potential features; the inductance matrix in H by surface current in their
order). In the GUI: Window → Modes and matrices.

## Mistakes

- Leaving the outer walls without a condition (they become magnetic walls: the wrong
  modes).
- A conductivity on the air (0 is fine) or a loss tangent typed in percent.
- Expecting one mode when the box has two equal ones: degenerate pairs are reported
  separately, a few kHz apart.
