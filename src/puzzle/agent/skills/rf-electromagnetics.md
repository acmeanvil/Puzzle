---
name: rf-electromagnetics
description: Palace: cavity eigenmodes and Q; lumped and wave ports, S-parameters (Touchstone), pulses in time; capacitance and inductance matrices; em_results (ADR 0111)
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
- `ports(component)` lists a component's ports by the number the S-parameters use
  ("2-1": port 2 answering, port 1 excited; lumped, wave and Floquet ports together in
  feature order), and adds (`add=[{"type": "lumped_port", "selection": "Line/End",
  "values": {"excited": true, "R": 50}}]`, the catalog's defaults for the rest) or
  removes (`remove=[2]`) them in one edit, adding the physics when it is missing.
- Ports (ADR 0111 step 5): a `lumped_port` on a face from one conductor to the other,
  values `R` (ohm, default 50), `excited` (1 = driven at 1 W incident, 0 = only a
  load), and the direction across the face from conductor to conductor, `x`, `y`, `z`
  (default z; global, or a Cartesian system's axes). Palace makes it a sheet of
  resistance R w / l. Each excited port is solved on its own: excite every port for the
  whole S matrix (needed for a Touchstone file); excite one for S11, S21... A port with
  R = 0 is refused: a short is a `perfect_conductor`.
  - A `modal` step: a lumped port is a resistor loading the modes (`excited` is let
    be: nothing is driven). Each mode's `quality_factor` then holds the port's loss,
    and `port_quality_factor` gives each port's own external Q (components the port
    numbers): the coupling of a resonator to its feed, Q_ext, beside the whole Q.
    Benchmark: a line shorted at one end and closed by R at the other, its quarter- or
    half-wave modes and Q against the exact round-trip roots (f within 2.3e-7, Q within
    5e-5; `test_palace_ports.py`). Wave ports are refused in a `modal` step.
  - A `frequency_domain` step: a sweep, `frequencies` ("2e9, 5e9") or
    `start_frequency`/`end_frequency`/`points`/`spacing`, all Hz; `frames` (default
    20; 0 none) is how many frequencies keep their fields. A dense sweep (a filter's
    passband, a resonance): set Palace's solver settings `adaptive_tolerance` (e.g.
    1e-6; 0, the default, solves every frequency) and optionally `adaptive_samples`
    (most full solves per excited port, default 20) in `solver_settings.palace`. Palace
    then solves where its greedy sampling puts them and gives every frequency from a
    reduced model good to that tolerance. Two frequencies or more; `frequency_domain`
    only (refused elsewhere). The results carry `adaptive_samples` (full solves per
    excited port) and `adaptive_converged` (1/0); a run that hit the cap first warns
    `adaptive_sweep`: raise the samples or loosen the tolerance. Benchmark: the
    WR-90 slab at 41 frequencies, 13 + 6 full solves instead of 82, within 7e-9 of full
    solves between its samples, 45 s against 143 s (`test_palace_wave_ports.py`).
  - An equivalent circuit for a circuit simulator: with the adaptive sweep on, the
    Palace setting `circuit_synthesis` true (Equivalent circuit) has Palace turn the
    reduced model into nodal C, L⁻¹ and R⁻¹ matrices whose first nodes are the ports'
    voltages (`p1`, `p2`, ...; `n<k>` internal), stored with each port's own resistor
    taken out, so the circuit is the structure alone and the simulator closes the
    ports. Lumped ports only (wave ports refused: Palace adds states for their
    frequency dependence, not benchmarked). `em_results` gives its size, ports and
    `growing_roots` (0 = stable; above 0 the run warns `circuit_unstable`: right in an
    AC analysis, runs away in a transient one); `export(format="spice")` writes a
    `.SUBCKT puzzle_circuit p1 p2 ...` of C, R and L branches, values possibly negative,
    every digit kept (the elimination of internal nodes magnifies rounding). Use it in
    an AC analysis; a DC operating point may warn about a missing pivot. Benchmark: the
    parallel-plate line shorted (Z_in = j Z0 tan βl) and open to two ports (its Y
    matrix), the circuit reduced onto its ports within 3.9e-7, the netlist in ngspice
    within 6e-7 (`test_palace_ports.py`).
  - A `transient` step: `time_step`, `end_time` (s); `excitation` the pulse's shape
    (`modulated_gaussian`, `gaussian`, `differentiated_gaussian`, `sinusoidal`, `ramp`,
    `smooth_step`), `excitation_frequency` (Hz: modulated and sinusoidal) and
    `excitation_width` (s: the Gaussians and the smooth step); one excited port;
    `frames` as above. Palace steps by its own generalized-alpha scheme:
    `time_scheme` is refused. Take dt ≤ 1/(20 f_max).
  - Benchmark: a parallel-plate line, matched and shorted, S-parameters to 1e-6 and a
    pulse's delay (`tests/integration/test_palace_ports.py`).
- Wave ports: a `wave_port` on a face where a guide (a waveguide, a coax, a microstrip
  in its box) leaves the model. Palace solves the face's own 2D mode problem and
  matches the port to that mode, so nothing reflects there however far the mode is from
  TEM. Values `excited` (1/0, as a lumped port), `mode` (1 = the guide's first mode;
  Palace ranks the modes by their distance to a target effective index n_eff = β/k0,
  by default just above the port materials' own, so 1 is the fastest), `target_index`
  (0 = Palace's default; set it near the n_eff of the mode you want, then mode 1 is
  that mode: the slow-wave mode of a line with several, or a waveguide's TE20 at 0.5
  where TE10, TE20 and TE01 all propagate),
  `offset` (moves S's reference plane that far into the model: de-embedding a length of
  feed line), and an optional direction `x`, `y`, `z` of the mode's E across the face,
  signal to ground (a waveguide's TE10: across the short side; a coax: inner to outer,
  e.g. x). With a direction Puzzle writes a voltage path along it through the face's
  centre (from the inner conductor outward when the centre is in a hole), which fixes
  the mode's sign and gives its impedance Z_PV; 0, 0, 0 leaves the sign to Palace and
  gives no impedance. Rules: the face is flat, on the model's outer boundary (one
  side only), its walls conductors (`perfect_conductor` or `surface_impedance`);
  frequency-domain steps only (a `transient` refuses it); lumped and wave ports share one
  numbering, in the order of the features. The face must be wide enough for the mode to
  propagate: below cut-off (a TE10 guide below c/2a) there is nothing to match.
  Benchmark: a WR-90 guide, empty (S21 within 2.5e-4 of exp(-jβL), Z_PV within 1e-6),
  with offsets, and with a dielectric slab against the three-section line's S11 and S21
  (within 5e-4; `tests/integration/test_palace_wave_ports.py`); at 15-16 GHz, TE20 by
  mode 2 or a target of 0.5 and TE01 by a target of 0.2, S21 within 2e-3 (TE01 9e-3,
  just above its cut-off). A direction must cross where the mode's E is: through the
  middle of a guide TE20's E is zero, so leave its direction 0, 0, 0.
- Floquet ports: a periodic array (a frequency-selective surface, a radome's wall, a
  grating, a metasurface, an antenna array's unit cell) is one unit cell with a
  plane wave onto it. The component needs two periodic pairs, one per lattice
  direction (`symmetry_repeat(component, "periodic", source, target, translation,
  source2, target2, translation2)`, metres; each target face is the source moved by
  its translation, meshed to match), and a `floquet_port` on each flat end face, its
  body one homogeneous material. Values `excited` (1/0), `polarization` (1 TE: E along
  the face, across the plane of incidence; 2 TM; 3 right-hand circular; 4 left-hand),
  `theta` (deg, from the port's normal into the cell, below 90) and `phi` (deg, about
  the normal from the first pair's direction toward normal × it) on the excited port
  only (the incidence is the cell's), `max_order` (0 = Palace's own, capped by the
  mesh). The angle holds over the sweep (the wave vector grows with frequency).
  Frequency-domain steps only; no lumped/wave port circuit synthesis with them. Mind
  the convention: TE is k_t × n with n each port's own normal, so a TE wave passing
  straight through shows S21 = −t (TM's is +t). A cell wider than λ/(1 + sin θ) lets
  higher diffraction orders propagate: read them in `floquet_s_parameters`.
  Benchmark: a dielectric sheet (εr 4, 10 mm) in a 10 mm cell against the closed-form
  plane-wave slab, TE and TM at 0° and 30°, within 2e-4 to 8 GHz and 2e-3 at 12 GHz
  (`tests/integration/test_palace_floquet.py`).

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
- Mesh: elements per wavelength by Palace's order (solver setting `order`, default 2):
  4 at order 2, 2 at order 3 and up, 40 at order 1 (measured on a WR-90 guide: where
  S21 comes within about 2e-3, 0.1°). λ = c / (f √(εr μr)) in each body at the sweep's
  top frequency (a pulse's: its carrier plus 3/(2πτ)). `wave_check(study)` gives each
  body's wavelength, the size its recipe asks for and the size needed, and `edits`: one
  Edit of the recipe to submit (it tightens a size control already on a body rather than
  add a second, which is refused). A solve warns (`wavelength`) at its start from the
  elements meshed, and an eigenmode solve after, against its highest mode. Long
  structures (many wavelengths) want finer: the phase error accumulates. Raising
  `order` to 3 is often cheaper than halving the size.

## Results

- One step per mode, its value the frequency (Hz); the global field `quality_factor`
  (10^9 and up for lossless walls); `electric_field` and `magnetic_flux_density` at the
  nodes (each mode's shape: E at its peak, B a quarter period later); with lumped
  ports, `port_quality_factor` per port (1/Q = 1/Q_walls + Σ 1/Q_ext).
- Check: a closed rectangular box's modes f = c/2 √((m/a)² + (n/b)² + (p/d)²) came within
  0.014 %, copper walls' Q within 0.02 % of Pozar's formula
  (`tests/integration/test_palace.py`).
- A frequency sweep: one step per frequency (Hz). Global fields `s_parameters` (|S|,
  linear) and `s_phase` (degrees), components "i-j" = port i answering with port j
  excited, ports numbered in the order of the port features (lumped and wave together);
  `input_resistance`/`input_reactance` (Ω, the impedance each excited port sees, from
  S_jj and its reference: a lumped port's R, a wave port's Z_PV; none for a wave port
  without a direction); `port_resistance` (lumped ports); `port_impedance` (wave ports
  with a direction: Z_PV, which changes with frequency off TEM); `port_voltage`
  (peak |V|; a wave port's along its path) and `port_current` (lumped ports only;
  Palace's port current is the current in its resistor, V/R, so don't divide them for
  an impedance); `electric_energy`, `magnetic_energy`; E and B (real parts: the instant
  of zero phase of the first excited port) at the frequencies kept. A wave port's S is
  normalised to its own mode (power waves). Floquet ports: `floquet_s_parameters` and
  `floquet_s_phase`, components "i(m,n)POL-j" (port i's diffraction order (m, n) in TE
  or TM, excitation j; m along the first periodic pair), every order that propagates
  somewhere in the sweep (0 where it doesn't); lossless, Σ|S|² over them is 1. The
  specular order (0,0) in the excited port's own polarization is also the plain
  `s_parameters` "i-j" (not for circular excitations).
- A transient: one step per time step (s): `port_voltage`, `port_current` (components
  the ports), `incident_voltage` at the excited port, energies; E and B at about
  `frames` of them. Palace's own tables stay in the run folder's `postpro/`.

## Reading them back

`em_results` with the study's name: each mode's frequency (Hz) and quality factor
(and `port_q`, each loading port's external Q), and
matrices (the capacitance matrix in F, rows and columns by terminal in the order of the
electric potential features; the inductance matrix in H by surface current in their
order), and `s_parameters` for a sweep (`pairs`, `port_resistance`, per frequency `db`,
`phase_deg` and `impedance_ohm` [R, X] per excited port). In the GUI: Window → Modes and
matrices (its S-parameters table and Export Touchstone…). A Touchstone file (`.sNp`,
magnitude and angle) through `export(format="touchstone")`; every port must have been
excited. Wave ports are written with a nominal 50 Ω reference, a comment saying S is
normalised to each port's mode, and each frequency's port impedances as comment lines.

As curves, to plot, check or compute with: `operator_add(type="s_parameters",
inputs={"result": {"source": "<study>", "port": "result"}}, settings={"show":
"magnitude_db", "pairs": "21"})` gives S21 in dB against frequency (Hz); `show` also
`magnitude` (ratio), `phase` (degrees, as Palace gives them, −180 to 180), `vswr` (a
port's (1 + |S_jj|)/(1 − |S_jj|); `pairs` then names ports, "1, 2") and `impedance` (R
and X at each excited port, ohm); empty `pairs` = every one. Wire it into a Plot with a
`limit_line` (−3 dB, −10 dB return loss), or `annotate` it to mark the worst S11 over
the band. It is already one value per frequency: no Over the steps. The recipe
`recipe_insert("s_parameters_db", {"result": {"source": "<study>", "port": "result"}})`
puts in |S| in dB beside a −3 dB line and the phase, two Plots, in one batch. A pair
the run lacks (S12 when only port 1 was excited) is refused with the pairs it has.

## Mistakes

- Leaving the outer walls without a condition (they become magnetic walls: the wrong
  modes).
- A conductivity on the air (0 is fine) or a loss tangent typed in percent.
- Expecting one mode when the box has two equal ones: degenerate pairs are reported
  separately, a few kHz apart.
- A port's direction along the face's long side, or a port face that isn't from one
  conductor to the other: Palace then puts the resistance in the wrong place. The view
  draws each port's direction as an arrow across its face, labelled "Port n" in the
  numbering S uses: a render (where the client has one) shows both at a glance.
- A port whose R isn't the line's impedance when you want a matched end: S11 then
  measures that mismatch, not the structure. A wave port has no R: it is matched to its
  mode, which is why it suits waveguides and other non-TEM lines.
- A wave port inside the model (between two bodies) or on a face whose edges aren't
  conductors: Palace refuses the first, and the second solves the wrong mode.
- A waveguide's walls left without a condition: they become magnetic walls and the
  mode is not TE10.
