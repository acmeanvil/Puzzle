---
title: Choosing an analysis
section: guide
order: 95
keys: analysis, panel:modes
summary: Which analysis answers your question, which solvers run it, and the settings that matter.
adrs: 0028, 0041, 0047, 0085, 0111
---

A study's step says what kind of answer you want: a steady state, a history in time, the
natural frequencies, a buckling load, a response over frequencies, or an impact. The
component's physics says what is solved: structure, heat, electric or magnetic fields,
flow, or your own equation.

## How to choose and set an analysis

1. Model → Studies → New study… asks for the component, the solver and the
   **Analysis**: Stationary, Transient, Modal, Buckling, Frequency domain or Explicit
   dynamics. A component with several physics also asks which one the step solves.
2. To add another step to a study, right-click it in the model tree, Add step.
3. Select the step in the tree: its settings show in Properties, in the units shown.
4. A solver that can't run the analysis is refused when you choose it, never solved
   without it. [What each solver does](help:reference/capabilities) has every matrix.

## The analyses

### Stationary

The steady answer: a static stress, a steady temperature, a converged flow. Every physics
has one. Choose it when the loads are slow next to the structure's lowest natural
period, or don't change. A structural study needs a support, or it is refused as
`unconstrained`.

### Transient

A history in time. Set `time_step` and `end_time` (s). Heat and magnetics take a
`time_scheme`: Backward Euler by default on every solver, so a shoot-out compares like
with like; Crank Nicolson, BDF2 and Theta where the solver allows. On solid mechanics it
is structural dynamics (Newmark): `method` direct or modal, `hht_alpha` from −1/3 to 0
(0 is no numerical damping). Take about 20 steps per period of the highest mode that
matters. Runs on CalculiX, Code_Aster, Elmer, FEniCSx and MOOSE (MOOSE solves directly,
plastic materials included, in 3D without contact); heat also on Code_Saturne and
MOOSE; magnetics on Elmer and FEniCSx.

### Modal

Natural frequencies and mode shapes, set by `modes` (6 when the step is made). Every
material needs a density. A free body is allowed: its first six modes are near 0 Hz.
A pair of equal modes (a round shaft bends the same in two directions) is never split:
when the last mode asked for has a partner within 0.5 %, the partner comes back too, so
a round bar asked for 4 modes may return 5. A modal step after a static one is its own
analysis: the static step's loads don't stiffen it (that is a prestress transfer).
Runs on CalculiX, Code_Aster, Elmer, FEniCSx, MOOSE and PyNite (MOOSE solves once per
mode, since each solve writes one mode's shape).

In electromagnetic waves a modal step finds a resonator's **eigenmodes** on Palace: each
mode's frequency and quality factor, and its electric field and magnetic flux density.
Window → Modes and matrices lists each mode's frequency and quality factor on its
Modes tab (a structural run's frequencies too) and exports them; double-click a mode to
show its field in the view.
The modes are sought above the step's `lowest_frequency` (Hz); without one, above
c / (2 D √(εr μr)), D the model's diagonal, which is below any closed cavity's first
mode. A **Lumped port** in an eigenmode study is a resistor loading the modes (nothing is
driven): each mode's quality factor takes in its loss, and Modes and matrices adds each
port's own external Q (how strongly the resonator couples to its feed).

### Buckling

A linear eigenvalue solve: each mode's **load factor**, the multiple of the step's loads
at which it buckles. Settings `modes` (default 4) and `preload` (hold the static step
just before it, such as self weight or a bolt). `shift` (search near a factor) works on
Code_Aster only. Runs on CalculiX and Code_Aster. A factor below 1 buckles before the
applied load; linear buckling overestimates thin shells.

### Frequency domain

A steady response to a load at each listed frequency. Give `frequencies` as text in Hz
("50, 100, 200"), or `start_frequency`, `end_frequency`, `points` and `spacing` (linear
or log; default 10 to 1000 Hz, 50 points). Every solver answers at exactly those
frequencies. On solid mechanics it is harmonic response:
amplitude, phase, and the shape at the peak instant. CalculiX solves it over modes;
Code_Aster, Elmer and FEniCSx solve it directly. On magnetic fields it is time-harmonic
eddy currents (Elmer, FEniCSx). On electromagnetic waves it is a driven sweep through
lumped or wave ports (Palace): S-parameters, below.

### Ports and S-parameters

On electromagnetic waves (Palace), a **Lumped port** on a face from one conductor to the
other feeds and loads the structure: its resistance R (Ω, 50 when made; set it to the
line's impedance for a matched end), Excited (1 = driven with 1 W incident, 0 = only a
load) and the direction across the face, from conductor to conductor (x, y, z; z when
made). Each excited port is solved on its own, so exciting every port gives the whole
S-matrix; exciting one gives its column (S11, S21...). To plot them, or check them
against a limit, add an **S-parameters** operator in the schematic and wire the study
into it: it gives a curve per pair against frequency, |S| in dB (or as a ratio, the
phase, the VSWR at a port, or the input impedance), which a Plot draws beside a Limit
line. The recipe S-parameters in dB (the schematic's palette, Recipes) puts in both
plots at once, |S| in dB beside a −3 dB line and the phase, wired to the study you
pick.

A **Wave port** is where a guide leaves the model: a waveguide's open end, a coax's or a
microstrip's cross-section, flat and on the model's outer boundary, with conducting
walls around it. Palace works out the guide's own mode on the face and matches the port
to it, so nothing reflects there, TEM or not. Its values: Excited (as above), Mode (1,
the guide's first), Offset (moves the S-parameters' reference plane that far into the
model, to leave out a length of feed line) and, optionally, the direction of the mode's
electric field across the face, from signal to ground (x, y, z: across a waveguide's
short side; a coax's inner conductor outward). With a direction, Puzzle draws a voltage
path along it through the face's middle, which fixes the mode's sign and gives the
port's impedance (Port impedance, Z_PV) and the input impedance; left at 0, 0, 0 you get
S alone. Wave ports work in frequency-domain steps only; lumped and wave ports are
numbered together, in the order they were added.

A **Floquet port** closes a unit cell of a periodic array (a frequency-selective
surface, a radome's wall, a grating): give the component two periodic pairs, one per
direction the array repeats (Model → Symmetry → Periodic symmetry…, the second
direction's faces too), and put a Floquet port on each flat end of the cell. The excited
one sends a plane wave in its Polarization (TE, TM or circular) at Theta from the
normal and Phi about it (measured from the first pair's direction); the angle holds
over the sweep. S comes back per diffraction order (Floquet S-parameters, "port(m,n)
polarization–excitation"), and the straight-through order as the ordinary S. Palace's TE
is defined from each port's own normal, so a TE wave passing straight through reads
S21 = −t. Palace has a known fault here (its issue 1368, open): on some meshes of a
periodic cell it gives wrong S-parameters and nothing in the solve shows it, so a run
with Floquet ports warns you; solve again at a second mesh size and compare.

Where the guide carries several modes, Mode counts them from the fastest (the one whose
effective index, β/k0, is nearest the material's own). Target index picks another way:
the modes are then counted from the one nearest that index, so a waveguide's TE20 is
Mode 1 with a target index of 0.5 at a frequency where its index is about that. Leave
it at 0 for the usual first mode.

- A **frequency-domain** step sweeps the frequencies (as above; 1 to 10 GHz, 10 points
  when made) and gives each frequency's S-parameters, the input impedance each excited
  port sees, and the fields at about `frames` frequencies (default 20; 0 none). Window →
  Modes and matrices' S-parameters tab plots |S| in dB and the phase against frequency
  for the pairs you tick (ports named by their faces, "S21: port 2 (Line/Far) from port
  1 (Line/Near)"), with the table beneath, and Export Touchstone… writes them as a `.s2p` (`.sNp`) file for a circuit simulator; so does
  Results → Export → Export…, format Touchstone. A Touchstone file needs every port excited.
  For a dense sweep (a filter's passband, a sharp resonance) set the study's Palace
  setting **Adaptive sweep tolerance** above 0 (1e-6, say): Palace then solves the full
  model only at the frequencies its own sampling picks, at most **Adaptive sweep
  samples** of them per excited port (20 unless set), until a reduced model meets the
  tolerance, and gives every frequency asked for from that model. On a waveguide with a
  dielectric slab, 41 frequencies took 13 and 6 full solves for its two ports instead of
  82, agreed with full solves to 7e-9 between them, and ran in a third of the time. A run
  whose model reached the sample cap before its tolerance is warned.
  With the adaptive sweep on and the Palace setting **Equivalent circuit** ticked, Palace
  turns its reduced model into a circuit: capacitances, inductances and resistances
  between a node per lumped port and a few internal nodes, the ports' own resistors
  taken out so the circuit simulator closes the ports as it likes. Results → Export →
  Export…, format Equivalent circuit (SPICE), writes it as a subcircuit
  (`.SUBCKT puzzle_circuit p1 p2 …`) for an AC analysis; its element values may be
  negative, as a reduced model's are, and a simulator's DC operating point may warn.
  When some of the circuit's own roots grow in time the run says so: it still matches
  on the band in an AC analysis but would run away in a transient one. Lumped ports
  only. On a parallel-plate line the circuit gives the line's exact impedance and
  admittance within 4e-7, and the exported netlist in ngspice within 6e-7.
- A **transient** step sends a pulse in from the excited port (one only): `excitation`
  its shape (modulated Gaussian when made; Gaussian, differentiated Gaussian,
  sinusoidal, ramp, smooth step), `excitation_frequency` (Hz) and `excitation_width`
  (s), with `time_step` and `end_time`. Each time step's port voltages and currents
  come back, and the fields at about `frames` of them. Palace steps by its own scheme:
  `time_scheme` is refused. Take a time step of a twentieth of the highest frequency's
  period or less.

A matched parallel-plate line passed the wave on with |S21| 1 to 1e-7 and its phase
within 1.3e-6° of −βl; a pulse arrived l/v later within 0.15 %; a rectangular
waveguide through wave ports passed its TE10 mode on within 2.5e-4 of e^(−jβL), and a
dielectric slab in it reflected as a section of line to within 5e-4, and a dielectric
sheet in a unit cell matched the plane-wave closed form at 0° and 30° within 3e-4 to 8
GHz (the verification page [Electromagnetics](help:verification/electromagnetics)).

### Explicit dynamics

Impact, drops, crashes, short pulses: events over microseconds to milliseconds, on
OpenCourant. Set `end_time` (s, required; 1 ms when made), `frames` (default 20) and
`time_step_scale` (default 0.9). Each step is cheap but tiny, so anything slower than a
few periods of the lowest mode belongs in an implicit transient instead. A suddenly
loaded cantilever matched CalculiX's implicit transient within 0.3 %. A prescribed
displacement needs an amplitude that starts at zero (else it would be an impact, and is
refused); drive an end with a velocity instead where that is meant. Shells give
`membrane_stress`, their mid-surface stress only, not the surface stress of a plate that
bends.

## The physics

- **Solid mechanics**: stress, deflection, reactions; every analysis above. CalculiX,
  Code_Aster, Elmer and FEniCSx; PyNite for frames; OpenCourant for explicit.
- **Heat transfer**: conduction, convection, generation, stationary or transient on the
  four FE solvers. Materials' temperature tables are used by default, which makes it
  nonlinear; the physics setting `temperature_dependent_materials` off uses single
  values. `initial_temperature` starts a transient (default 20 °C).
- **Electrostatics**: potential, field and stored energy, stationary, on Elmer and
  FEniCSx; on Palace too, which adds the capacitance matrix between the faces given a
  potential (each is a terminal; Window → Modes and matrices shows it). Palace takes
  no surface charge.
- **Magnetics and eddy currents**: static coils, time-harmonic and transient eddy
  currents, losses, coil resistance and inductance, on Elmer and FEniCSx. Check the
  mesh against the skin depth (Results → Optimise and check the mesh → Add a skin-depth
  refinement). On Palace instead: the inductance matrix between sheets of current
  (Surface current on a face, its current and the direction it flows across), closing
  circuits of Magnetic insulation faces (perfect conductors), for thin conductors such
  as traces, foils and sheet busbars. Coils as bodies stay on Elmer and FEniCSx.
- **Electric currents**: direct current in conductors (potential and ground on faces),
  on MOOSE, Elmer and FEniCSx, usually with heat transfer and the Joule heating
  coupling. Puzzle works out the current density J = −σ∇V from the potential, and the
  current through each potential and ground face (Terminal current, A: positive into
  the conductor), so the resistance is the voltage over that current.
- **Electromagnetic waves**: resonant cavities and filters at radio and microwave
  frequencies, on Palace (ADR 0111): eigenmodes, lumped ports driven over a
  frequency sweep (S-parameters) or by a pulse in time, and wave ports over a sweep.
  Walls: Perfect electric conductor, Conducting wall (surface impedance: a metal's conductivity, and its
  thickness when it is thinner than a few skin depths; 0 means thick), which gives each
  mode's quality factor, and Absorbing boundary for open space. A face left without one
  is a perfect magnetic wall, as on a symmetry cut that keeps the magnetic field
  normal. Every body needs a relative permittivity; relative permeability (default 1),
  loss tangent and conductivity add their losses. Palace's element order (Settings of
  the study's solver, default 2) decides how many elements a wavelength needs: 4 at
  order 2, 2 at order 3 and up, 40 at order 1 (measured on a waveguide, where those
  bring S21 within about 0.1°). The wavelength in each body is c / (f √(εr μr)), at the
  sweep's highest frequency or the pulse's. The Advisor's Wavelength step says when a
  body's mesh recipe asks for more than that, a solve says so at its
  start from the elements it meshed (and an eigenmode solve once its highest mode is
  found), and Results → Optimise and check the mesh → Size the mesh for the wavelength
  sets each body's size (tightening a size it already has). A structure many
  wavelengths long wants finer still: the phase error adds up along it.
- **Fluid flow**: steady incompressible flow, laminar or RANS (`turbulence_model`
  laminar, k-epsilon or k-omega-SST on the physics), with heat, on Code_Saturne and
  OpenFOAM. The step's `iterations` defaults to 500 on Code_Saturne and 2000 on OpenFOAM.
- **Custom PDE**: your own equation in weak form, one Lagrange unknown, scalar or vector,
  steady or transient, on FEniCSx. Its conditions are Fixed value and Flux into the body.
  Adding it asks for its unknown and its weak form in one form, starting from a Poisson
  equation; its coefficients are added in Properties. It runs only in a trusted project.

Most solvers solve one physics per step. For thermal stress, solve heat first and pass
the temperature into a structural study with Model → Studies → New transfer…. CalculiX
and MOOSE also solve both in one step when the component has the thermal expansion
coupling: give the step no physics, so it solves both. MOOSE, Elmer and FEniCSx also
heat a conductor by the current through it: the physics Electric currents (an electric
potential and a ground on faces, the rest insulated) with heat transfer and the Joule
heating coupling. Elmer needs each material's density for it.

<!-- key: form:couplings -->
## How to solve two physics together (couplings)

1. Select the component.
2. Model → Physics and loads → Couplings… (or right-click the component's Couplings
   folder, which shows once it has two physics).
3. Tick the couplings to solve together: thermal expansion (heat transfer → solid
   mechanics), temperature-dependent elasticity (heat transfer → solid mechanics),
   Joule heating (electric currents → heat transfer). Each says which solvers solve it
   together. A physics a coupling needs is added if the component
   lacks it; give it its loads afterwards.
4. OK makes the change in one step: one undo takes it back.

Temperature-dependent elasticity (MOOSE) reads Young's modulus and Poisson's ratio from
each material's temperature tables at the temperature solved, linear between the table's
points and held beyond its ends; a property without a table keeps its single value.
Structural steel's E table follows EN 1993-1-2 (210 GPa up to 100 °C, 126 GPa at
500 °C). Alone it softens the structure without expanding it; tick thermal expansion as
well for both. It is written for elastic materials under small deflection, and refused
when no material has either table. A temperature passed on by a transfer doesn't soften
anything: every solver uses the single values there.

A new geometry can start coupled: New analysis… offers Thermal and structural, solved
together (heat transfer and solid mechanics with thermal expansion, on CalculiX unless
you pick MOOSE) and Electromagnetic waves (eigenmodes) (air by default, on Palace).

A study must run on a solver that solves every coupling of its component together. The
New study form names those solvers when the one chosen doesn't, and the Advisor's Study
step offers Run it on MOOSE (or the solver that does) as one change. Joule heating with
thermal expansion, and temperature-dependent elasticity, are MOOSE's alone.

In the schematic, a component with two or more physics shows each as a node, with a
socket for each coupling they allow. Drag from the driving physics' socket (heat
transfer's Thermal expansion) to the other's to couple them (heat and structure have
two couplings: a wire adds the first they don't have yet); right-click the coloured
wire, Stop solving them together, to remove it. Couplings that no solver solves
together yet (electromagnetic force, non-isothermal flow) aren't offered: pass the field
on with a transfer instead.

## Options worth knowing

- 2D models (plane stress, plane strain, axisymmetric about Y) run the same analyses on
  the four FE solvers: Model → Symmetry → Model type (3D, 2D planar, axisymmetric)….
- Damping: `rayleigh_alpha` (1/s) and `rayleigh_beta` (s) on dynamic steps, C = αM + βK;
  `damping_ratio` only with the modal method (CalculiX).
- Without an amplitude, a load acts at full value from t = 0. Project → New amplitude…
  ramps it.

## Mistakes to avoid

- A material without density: modal, transient and harmonic steps are refused
  (`incomplete_material`).
- `damping_ratio` with the direct method is refused; two dynamic steps with different
  Rayleigh pairs in one study too.
- Elmer starts a transient from zero acceleration, so after a sudden load its early
  history lags; a smaller time step closes the gap.
- Explicit runs to seconds of physical time take millions of cycles: count them first.
- An axisymmetric model means round loads too: a side load on a shaft needs 3D.

## For agents and scripts

The agent creates studies through [submit](help:mcp:submit), checks them with
[check_study](help:mcp:check_study) and reads [capabilities](help:mcp:capabilities);
[explicit_estimate](help:mcp:explicit_estimate) gives an explicit run's time step and
cost, [magnetic_check](help:mcp:magnetic_check) the skin depth,
[wave_check](help:mcp:wave_check) the mesh against the wavelength. From a terminal,
[puzzle studies](help:cli:studies) lists them and [puzzle run](help:cli:run) solves one.

## See also

- Theory: [Structural dynamics](help:theory/structural-dynamics), [Time integration](help:theory/time-integration), [Explicit dynamics](help:theory/explicit-dynamics), [Buckling](help:theory/buckling), [Electromagnetics](help:theory/electromagnetics), [Electromagnetic waves and ports](help:theory/waves-and-ports), [Physics solved together](help:theory/coupled-physics), [Flow (CFD)](help:theory/cfd).
- [Studies and solvers](help:guides/studies-and-solvers)
- [Loads and supports](help:guides/loads-and-supports)
- [What each solver does](help:reference/capabilities)
- [Solver settings](help:reference/settings)
