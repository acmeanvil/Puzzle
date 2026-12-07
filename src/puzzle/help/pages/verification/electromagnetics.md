---
title: Electromagnetics
section: verification
order: 50
keys: verification:electromagnetics
summary: Electrostatic, magnetostatic, time-harmonic and transient magnetic fields in 3D, axisymmetric and planar models, and a cavity's resonant modes, checked against closed forms and the TEAM 7 measurements.
adrs: 0010, 0047, 0048, 0111
---

Electric and magnetic fields run on Elmer and FEniCSx, so every benchmark here is a
pair: the same model on both, each against a closed form, and where a test says so, the
two against each other on one mesh. Losses and forces handed on to CalculiX are
checked at the far end too.

| Benchmark | Reference | Solvers | Test tolerance | Measured |
| --- | --- | --- | --- | --- |
| Two-layer capacitor | series capacitance | Elmer, FEniCSx, Palace | 1e-6 | Palace +6.8e-10 |
| Wire in air, DC | infinite wire | Elmer, FEniCSx | B mean 2 %, energy 2 % | passes |
| Skin effect in a round wire | Bessel solution | Elmer, FEniCSx | R 1.5 %, L 3 %; J 3 % | R 0.2-0.7 %, L 0.4 %, J 2.4 % |
| Winding (stranded coil) | DC values at any frequency | Elmer, FEniCSx | 2 % | R 0.74 %, L 0.5 % |
| Two windings, own phases | N I at its phase | Elmer, FEniCSx | 1e-3, 0.05° | 1e-3, 0.05° |
| Harmonic shoot-out | Elmer against FEniCSx | both | 0.5 %, passive loss 3 % | R 0.05 %, L 0.16 % |
| Step current into a wire | Bessel series | FEniCSx | 1.5 % of uniform J | within 0.5 % |
| Transient shoot-out | Elmer against FEniCSx | both | 1e-4 of uniform J | 1.7e-6 |
| Losses heat a wire | 1D conduction | Elmer to CalculiX | 2 % of the rise | within 2 % |
| Lorentz force between wires | line currents with images | Elmer, FEniCSx (to CalculiX) | 2 %; reaction 3 % | 1.7 %; 1.5 % |
| Closed ring coil | thick solenoid's centre field | Elmer, FEniCSx | 3 % | -2.1 %, -0.9 % |
| Billet in a solenoid (axisymmetric) | Bessel solution | Elmer, FEniCSx | loss 2 %, B 3 % | 0.311 W of 0.31099 W |
| Solid tube (axisymmetric) | Bessel solution | Elmer, FEniCSx | 1 % | loss 0.01 %, R 0.04 % |
| Sphere in an AC field | Landau and Lifshitz §59 | Elmer, FEniCSx | 2 % | 0.0010917 W of 0.0010923 W |
| Planar wire, winding, two-wire line | closed forms per metre | Elmer, FEniCSx | 1 % to 2 % | see the section |
| TEAM Problem 7 | measured Bz | Elmer, FEniCSx | RMS 3.5 % of the largest | 2.6 % and 2.3 % RMS |
| Rectangular cavity: modes, copper walls' Q | closed form; Pozar Eq. 6.46 | Palace | 2e-4; 1e-3 | +0.013 %; +0.017 % |
| Shorted parallel-plate lines: inductance matrix | μ0 h l / w, no mutual | Palace | 1e-8; mutual 1e-9 of L | −1.3e-10; 0 |

Each test runs on each solver installed (`tests/solvers.py` `over`) and skips the
rest; a shoot-out skips unless both are there. FEniCSx tests marked `needs_petsc` skip
where FEniCSx has no PETSc (Windows' SciPy backend ran out of memory or time on them).
The theory behind them is in [Electromagnetics](help:theory/electromagnetics).

## Two-layer capacitor

Two square electrodes 50 mm on a side hold 2 mm of PTFE and 3 mm of air, each its own
part bonded at the interface, the PTFE's face grounded and the air's at 100 V. The
sides are insulated, so the field is one-dimensional: the potential is linear in each
layer and the capacitance is

$$C = \frac{\varepsilon_0 A}{d_1/\varepsilon_{r1} + d_2/\varepsilon_{r2}}$$

`tests/integration/test_electrostatics.py` `test_two_layer_capacitor` asserts every
node's potential within 1e-6 of 100 V and the capacitance from the stored energy,
$2W/V^2$, within 1e-6, on Elmer and FEniCSx. Linear potentials lie in the elements'
space, so the answer is exact to round-off.

## A wire in air at DC

A copper wire of radius a = 1 mm carries 100 A inside a 5 mm tube of air, 10 mm long,
the air's ends and outer face magnetically insulated. The field is that of an infinite
wire with its return on the tube:

$$|B| = \frac{\mu_0 I}{2\pi r}$$

outside the wire, $\mu_0 I r/(2\pi a^2)$ inside, and the stored energy

$$W = \frac{\mu_0 I^2 L}{4\pi}\left(\frac{1}{4} + \ln\frac{R}{a}\right)$$

`tests/integration/test_magnetostatics.py` `test_wire_field` checks the air away from
the terminals, the wire's surface and the outer wall: the mean error of |B| below 2 %,
the largest below 12 %, the energy within 2 %, and B along the circle (more than 0.9 of
|B|). The wide nodal limits are the elements': lowest-order edge elements give B
constant per element, and a nodal B is an average. CLAUDE.md records FEniCSx giving
the same discrete answer as Elmer on the same mesh.

## Skin effect, windings and two conductors

`tests/integration/test_eddy_currents.py`: a copper wire of radius a = 1 mm in a 4 mm
tube of air, 3 mm long, the air insulated on its ends and outside.

**A massive conductor** carrying 10 A peak at 1 kHz and 20 kHz
(`test_skin_effect_in_a_round_wire`, `needs_petsc`). With $k = (1 - j)/\delta$ and
$\delta = \sqrt{2/(\omega\mu_0\sigma)}$, the internal impedance per length is

$$Z' = \frac{k J_0(ka)}{2\pi a\sigma J_1(ka)}$$

so $R = \mathrm{Re}(Z')L$ and $L_{coil} = (\mathrm{Im}(Z')/\omega + \mu_0\ln(R/a)/2\pi)L$.
The test asserts R and L within 3 %, the Joule loss within 1 % of $I^2R/2$, and |J|
across the wire against the Bessel profile within 3 % on average, the surface carrying
at least 1.5 times the core's density. ADR 0047: R within 0.2 % at a/δ = 0.48 and
0.7 % at a/δ = 2.1, L within 0.4 %, |J| within 2.4 % on average, the same on both.

**A winding** of 5 turns at fill 0.6, at 0 Hz and 5 kHz
(`test_a_winding_keeps_its_current_uniform`). Its current stays uniform, so at any
frequency

$$R = \frac{N^2 L}{\sigma f\pi a^2}$$

and $L_{coil} = N^2\mu_0 L(1/4 + \ln(R/a))/2\pi$, asserted within 2 %; the density's
spread below 0.2 % of its mean; B in the gap within 3 % of the wire's. ADR 0047: R
within 0.74 % (the meshed section is a little smaller), L within 0.5 %.

**Two windings** side by side at 2 kHz, 10 A at 0° and 6 A at 90°
(`test_two_windings_each_carry_their_own_current`): the current through each section
within 1e-3 of its own and its phase within 0.05°, as ADR 0047 records.

## Shoot-outs and parallel runs

- `test_shootout_elmer_and_fenicsx`: one mesh, a driven wire beside a passive copper
  wire at 10 kHz. Loss, energy, resistance and inductance must agree within 2 %
  (`relative_value` metrics), and the passive wire's loss within 3 %. ADR 0047: losses
  and energy equal to 7 digits, R 0.05 %, L 0.16 %.
- `test_transient_shootout_elmer_and_fenicsx`: a step current, backward Euler on one
  coarse mesh; the current densities at each step within 1 % of the uniform density.
  ADR 0047: equal to 1e-6.
- `test_elmer_in_parallel_gives_the_same_answer` (Elmer, two cores or more): a
  transient and a harmonic run on MPI equal one process's to 1e-4 of the uniform
  density, and R to 1e-4. This checks the partitioned run, not physics.

Elmer runs magnetic transients by backward Euler only; its BDF2 measured wrong on this
system (ADR 0047), so the shoot-out compares backward Euler.

## A step current into the wire

`test_a_step_current_diffuses_into_the_wire` (FEniCSx): a step current I from t = 0.
With $\tau = \mu_0\sigma a^2$ and $J_1(\beta_n) = 0$,

$$J(r,t) = \frac{I}{\pi a^2}\left(1 - \sum_n \frac{J_0(\beta_n r/a)}{J_2(\beta_n)}e^{-\beta_n^2 t/\tau}\right)$$

BDF2 at Δt = τ/200, outputs at 0.1, 0.2 and 0.3 τ. In the wire's middle third (near
the terminals the current enters evenly), the mean density of the core (r < 0.4 a) and
of the skin (r > 0.7 a) must be within 1.5 % of the uniform density of the series (4 %
until 2026-11-15). ADR 0047: within 0.5 %.

## Losses and forces handed on

- `test_losses_heat_the_wire` (needs Elmer and CalculiX): Elmer's 1 kHz losses with
  2 kA (a/δ = 0.48, nearly uniform) become heat generation in a CalculiX study of the
  wire alone, its ends at T0. Against $T = T_0 + \bar{q}z(L - z)/(2k)$, with q̄ the loss
  over the volume, every node within 2 % of the rise, as ADR 0047 records.
- `test_lorentz_forces_push_the_wires_apart` (Elmer, FEniCSx): two windings, 10 A each
  way at 50 Hz. The time-averaged force on one wire, half the peak line-current force
  with the images in the insulated outer cylinder, within 2 %, the sideways component
  below 1 % of it. Handed to a CalculiX study of the wire held at one end (when
  CalculiX is installed), the reaction is within 3 % of the total and below it: the
  load on the held face's own nodes goes straight into the support. ADR 0047: the
  force within 1.7 % and the reaction within 1.5 %, on both solvers.

## A closed ring coil

`tests/integration/test_closed_coil.py` `test_a_closed_ring_coil` (Elmer, FEniCSx with
`needs_petsc`; static and 50 Hz): a winding with no terminal faces, radii 10 and 14 mm,
6 mm high, 100 turns of 1 A, in a cylinder of air insulated far away. Its field at the
centre, along the axis, is

$$B(0) = \mu_0 J b\ln\frac{R_2 + \sqrt{R_2^2 + b^2}}{R_1 + \sqrt{R_1^2 + b^2}}$$

with $J = NI/((R_2 - R_1)2b)$. The test asserts the mean Bz within 2.5 mm of the
centre within 3 % and the coil's largest |J| within 5 % of J. ADR 0047: -0.9 % on
FEniCSx and -2.1 % on Elmer, whose CoilSolver measures the section 1.2 % larger.

## Axisymmetric eddy currents

`tests/integration/test_eddy_axisymmetric.py`, Elmer and FEniCSx:

- **A billet in a long solenoid** (`test_induction_heating_of_a_long_billet`): a copper
  billet of radius 10 mm inside a winding of 10 turns of 10 A at 500 Hz, the model a
  5 mm slice with natural edges, so the solenoid is infinitely long and
  $H_0 = NI/h$ inside. In the billet $J_\phi = H_0 k J_1(kr)/J_0(ka)$ and the loss is
  $\frac{1}{2}\int |J|^2/\sigma\,2\pi r h\,dr$. Asserted: the billet's loss within
  2 %, the centre's B, $\mu_0 H_0/|J_0(ka)|$, within 3 %, and B in the gap within 1 %
  of $\mu_0 H_0$. ADR 0047: at a/δ = 3.4, 0.311 W against 0.31099 W and the centre's B
  within 0.2 %, on both.
- **A solid tube** carrying 100 A round it (`test_a_solid_ring_carries_its_current`):
  in the wall $H = aI_0(\kappa r) + bK_0(\kappa r)$, $\kappa = (1 + j)/\delta$, H = I/h
  inside and 0 outside; the impedance from Faraday's law at the outer radius. Loss, R
  and L within 1 %, B in the bore within 1 % of $\mu_0 I/h$. ADR 0047: loss within
  0.01 %, R within 0.04 %, L to three digits, on both.
- **A conducting sphere** of radius 10 mm in a uniform 1 mT field at 200 Hz
  (`test_a_conducting_sphere_in_an_ac_field`), from its polarisability

$$\alpha = -\frac{3}{8\pi}\left(1 - \frac{3}{(ka)^2} + \frac{3\cot(ka)}{ka}\right)$$

  with $k = (1 + j)/\delta$ and $P = (\omega\mu_0/2)4\pi|\mathrm{Im}\,\alpha|H_0^2(4/3)\pi a^3$,
  asserted within 2 %. ADR 0047: 0.0010917 W against 0.0010923 W at a/δ = 2.1, on
  both.

## Planar eddy currents

`tests/integration/test_eddy_planar.py`, A_z on Elmer and FEniCSx, every total per
metre of depth. A copper wire of radius a = 5 mm carries 100 A in an air disc of radius
50 mm, A = 0 on the rim.

- `test_a_round_wire_at_dc`: B at a/2 and 4a within 2 % of the wire's field, the
  energy per metre $\mu_0 I^2(1/4 + \ln(R/a))/4\pi$ within 1 %, the resistance
  $1/(\sigma\pi a^2)$ within 1 %, the density within 2 % of uniform.
- `test_a_stranded_winding_at_dc`: 4 turns of I/4; B at 4a within 2 %, the inductance
  $N^2\mu_0(1/4 + \ln(R/a))/2\pi$ within 1 %.
- `test_the_ac_resistance_of_a_round_wire`: at a/δ = 2.5, R within 2 % of the Bessel
  internal impedance, L within 1 %, the loss within 1 % of $RI^2/2$; and the skin-depth
  check passes the 0.3 mm elements (below δ/3).
- `test_the_inductance_of_a_two_wire_line`: go and return 30 mm apart in a 0.5 m disc
  at 1 Hz. The loop inductance per metre, less the images in the rim,

$$L = \frac{\mu_0}{\pi}\left(\ln\frac{d}{a} + \frac{1}{4} - \ln\frac{R^2 + h^2}{R^2 - h^2}\right)$$

  with h = d/2, within 1 % from the coils' voltages and from the energy; the Lorentz
  force pushes the wires apart.
- `test_elmer_and_fenicsx_agree_on_one_mesh`: the line's loss, energy and inductance
  within 2e-3 of each other.

ADR 0048 records Elmer and FEniCSx equal on these, against the closed forms:

| Case (a = 5 mm, 100 A) | Exact | Elmer = FEniCSx |
| --- | --- | --- |
| DC energy per metre | 2.5526 mJ/m | 2.5491 |
| DC resistance | 2.1952e-4 Ω/m | 2.1966e-4 |
| AC R/R_dc at a/δ = 2.5 | 1.5050 | 1.5067 |
| Winding inductance | 8.1683 µH/m | 8.1572 |

## TEAM Problem 7

`tests/integration/test_team7.py` `test_team7_bz_along_a1_b1` (Elmer, FEniCSx): an
aluminium plate 294 x 294 x 19 mm (σ = 35.26 MS/m) with a 108 mm square hole off
centre, under a racetrack winding of 2742 turns carrying 1 A at 50 Hz, modelled as a
closed stranded coil in a box of air. Bz is read along A1-B1 (y = 72 mm, z = 34 mm,
x from 0 to 288 mm) at the 17 measured points, as tabulated in NGSolve's TEAM 7
notebook, and conjugated, since the measurements use the opposite time convention.

The test asserts the RMS difference below 6 % of the largest measured |Bz| and the
largest real-part difference below 12 % of it. CLAUDE.md records 2.2 % RMS. It skips
on machines with less than 24 GB of memory: FEniCSx peaked at 18.4 GB, and GitHub's
16 GB runners ran out. Only 50 Hz is tested; 200 Hz is on ADR 0072's list of
benchmarks never run.

## A rectangular cavity's modes

Electromagnetic waves (ADR 0111) run on Palace. `tests/integration/test_palace.py`
takes an air-filled box a × b × d = 100 × 50 × 80 mm (the generic air, εr = 1.0006),
meshed at 12 mm, Palace's elements of order 2. With perfectly conducting walls its
modes are

$$f = \frac{c}{2\sqrt{\varepsilon_r \mu_r}} \sqrt{(m/a)^2 + (n/b)^2 + (p/d)^2}$$

with at least two indices above zero. The first six are held to 2e-4: measured
(2026-12-04) +0.0023 % for TE101 (2.398847 GHz against 2.398791) to +0.0134 %, and
TE101's E_y within 5.5e-3 of its shape sin(πx/a) sin(πz/d). With copper walls
(σ = 5.8e7 S/m) as a surface impedance, TE101's quality factor against Pozar's
Eq. 6.46,

$$Q_c = \frac{(k a d)^3 b \eta}{2 \pi^2 R_s} \frac{1}{2 a^3 b + 2 b d^3 + a^3 d + a d^3}$$

with R_s = √(ωμ0/2σ): 17208.3 against 17205.3 (+0.017 %), held to 1e-3.

## Shorted parallel-plate lines: inductance from surface currents

Palace's magnetostatics (ADR 0111) is driven by sheets of current, not coil bodies:
`tests/integration/test_palace_inductance.py` takes two parallel-plate lines, plates
h = 1 mm apart and w = 5 mm wide, 20 and 30 mm long, 10 mm apart, the field between
the plates the only region (the generic air, μr = 1), meshed at 1 mm with Palace's
elements of order 2. Plates and the far ends are magnetic insulation (Palace's perfect
conductor), the sides are left to the natural boundary, and each open end carries a
surface current from one plate to the other: 3 A and 2 A. The field is then exactly
uniform, B = μ0 I / w, and

$$L = \frac{\mu_0 h l}{w}, \qquad W = \frac{1}{2} I^T M I$$

with no mutual inductance between lines that share no field. Measured (2026-12-05):
both inductances −1.3e-10 from the closed form (5.026548 and 7.539822 nH; held to
1e-8), the mutual 0 (held below 1e-9 of L), the energy and B_y's median equal to the
closed form's to seven digits. A shorted coax driven by Palace's radial sheet diverged,
so a radial direction isn't written.

## A parallel-plate line through lumped ports: S-parameters and a pulse

Palace's driven and transient solves (ADR 0111 step 5) are checked on one line,
`tests/integration/test_palace_ports.py`: plates h = 1 mm apart and w = 5 mm wide,
l = 30 mm long, filled with the generic air (εr = 1.0006), meshed at 1 mm with Palace's
elements of order 2. The plates are perfect conductors and the open sides are left to
Palace's natural boundary, a perfect magnetic wall, so the line carries an exact TEM
wave with no fringing:

$$Z_0 = \eta \frac{h}{w}, \qquad \eta = \sqrt{\mu_0 / \varepsilon_0 \varepsilon_r}, \qquad \beta = \frac{2 \pi f \sqrt{\varepsilon_r}}{c}$$

A lumped port across each end, plate to plate, closed by R = Z0 (75.32 Ω):

- Matched, at 2, 5 and 8 GHz: S11 = 0 and S21 = exp(−jβl). Measured (2026-12-06):
  |S11| −129 to −164 dB (held below −120 dB), |S21| 0 dB within 7e-8 dB (held to
  1e-7 in magnitude), its phase within 1.3e-6° of −βl (held to 1e-3°), and the input
  impedance within 7e-7 of Z0 (held to 1e-5).
- Shorted (a perfect conductor at the far end): S11 = −exp(−2jβl). Measured |S11|
  0 dB within 4e-8 dB, its phase within 8.5e-6° (held as above).
- Both ports excited: the whole matrix, reciprocal (S12 = S21 within 1e-5), and a
  Touchstone file of it.
- A modulated Gaussian pulse (5 GHz, 0.1 ns) on the matched line, 2 ps steps to 1 ns:
  the far port's voltage equals the near one's delayed by l√εr/c within 1.5e-3 of its
  peak (held to 2e-3).
- Eigenmodes with the far end shorted and the near port a resistor R (ports in an
  eigenmode study load the modes, nothing driven). The round trip Γ(−1)exp(−2jkl) = 1,
  Γ = (R − Z0)/(R + Z0), has exact complex roots, with v = c/√εr:

$$R > Z_0: \quad f_n = \frac{(2n-1) v}{4 l}, \quad Q_n = \frac{\pi (n - 1/2)}{\ln(1/\Gamma)}; \qquad R < Z_0: \quad f_n = \frac{n v}{2 l}, \quad Q_n = \frac{\pi n}{\ln(1/|\Gamma|)}$$

  Measured at R = 5000 Ω (quarter waves, Q 52 to 261) and 1 Ω (half waves, Q 118 to
  355), three modes each: f within 2.3e-7 (held to 5e-7), Q within 4.6e-5 (held to
  1e-4) and the port's external Q within 2.8e-6 (held to 5e-6). The walls are perfect,
  so the port's Q is the whole Q.
- The equivalent circuit Palace synthesises from an adaptive sweep (tolerance 1e-6, 29
  frequencies from 1 to 8 GHz), its ports' resistors taken out and its internal nodes
  eliminated, against the line itself. Shorted at the far end, Z_in = jZ0 tan βl;
  open at both ends to their ports,

$$Y_{11} = Y_{22} = \frac{-j \cot \beta l}{Z_0}, \qquad Y_{12} = Y_{21} = \frac{j \csc \beta l}{Z_0}$$

  Measured: 15 and 24 nodes; the admittance within 3.9e-7 and 3.7e-7 of the line's
  (held to 1e-6), away from the half and quarter waves where Y or Z passes through
  zero; the SPICE netlist read back within 1.5e-12 of the circuit (held to 5e-12). Run
  once in ngspice 41 (an AC analysis, 1 A into port 1), the netlist's Z11 and Z21 came
  within 1e-9 to 6e-7 of the line's from 1.5 to 8.5 GHz.

## A rectangular waveguide through wave ports

Wave ports (ADR 0111 step 5) are checked on a WR-90 guide,
`tests/integration/test_palace_wave_ports.py`: a = 22.86 mm wide, b = 10.16 mm high,
L = 40 mm long, perfectly conducting walls, the generic air inside (εr = 1.0006, so
the TE10 mode cuts off at 6.56 GHz), a wave port on each end with its direction across
the short side, meshed at 2.5 mm with elements of order 2, at 8, 10 and 12 GHz. The
TE10 mode in a material of εr has

$$\beta = \sqrt{k^2 - (\pi / a)^2}, \qquad k = \frac{2 \pi f \sqrt{\varepsilon_r}}{c}, \qquad Z_{TE} = \frac{\omega \mu_0}{\beta}, \qquad Z_{PV} = \frac{2 b}{a} Z_{TE}$$

Z_PV being V²/2P with V the voltage across the middle of the guide.

- Empty: S11 = 0, S21 = exp(−jβL). Measured (2026-12-06): |S11| at most 2.7e-5 (held
  below 5e-5), S21 within 2.5e-4 of exp(−jβL) (5.9e-5 at 8 GHz, growing with the
  frequency as the mesh gets coarser per wavelength; held to 3e-4), the port impedance
  within 6.4e-7 of Z_PV at both ends (held to 1e-6) and the input impedance within
  5.3e-5 of it (held to 1e-4).
- Reference planes moved in by 5 mm at each end (Offset), no direction given: S21 =
  exp(−jβ(L − 2 × 5 mm)) within 2.5e-4 (held to 3e-4), and no impedance reported.
- A slab of εr = 2.2 across the guide from 15 to 25 mm, both ports excited: three
  sections of line whose impedances are their Z_TE. With the slab's ABCD matrix
  (θ = β₂d, d the slab's length, Z₁ the air's and Z₂ the slab's Z_TE)

$$S_{11} = \frac{A + B / Z_1 - C Z_1 - D}{\Delta} e^{-2 j \beta_1 z_0}, \qquad S_{21} = \frac{2}{\Delta} e^{-j \beta_1 (L - d)}, \qquad \Delta = A + B / Z_1 + C Z_1 + D$$

  with A = D = cos θ, B = j Z₂ sin θ, C = j sin θ / Z₂ and z₀ = 15 mm where the slab
  starts. Measured: |S11| 0.5958, 0.2023 and 0.1644 against 0.5957, 0.2022 and
  0.1642; S11 within 2.3e-4, S21 within 5.0e-4 and S22 within 3.5e-4 of the closed
  form (held to 3e-4, 6e-4 and 4e-4), S12 = S21, and a Touchstone file of the matrix.
- Higher modes, at 15 and 16 GHz, where TE10, TE20 and TE01 all propagate (cut-offs
  6.56, 13.1 and 14.8 GHz). TE_mn has β² = k² − (mπ/a)² − (nπ/b)² and an effective
  index β/k0; Palace counts a port's modes from the one nearest its target index, by
  default just above the air's. TE20 (index 0.49 and 0.57), picked as Mode 2 or by a
  target index of 0.5: |S11| at most 2.6e-4 (held to 3e-4), S21 within 1.8e-3 of
  exp(−jβ₂₀L) (held to 2e-3), the same answers either way. TE01 (index 0.18 and 0.39),
  by a target index of 0.2, its direction across the long side: |S11| 1.7e-3 and S21
  within 7.9e-3 at 15 GHz, just above its cut-off, where the mesh's error in β is
  magnified (held to 2e-3 and 9e-3), 3.6e-4 and 4.5e-3 at 16 GHz. TE10's S21 would be
  0.74 to 1.96 off.
- The adaptive sweep: the slab at 41 frequencies, 8 to 12 GHz every 100 MHz, with an
  adaptive tolerance of 1e-6. Palace solved the full model 13 times for port 1's
  excitation and 6 for port 2's (82 without it), both converged. Every frequency is as
  close to the ABCD solution as a full solve (S11 2.3e-4, S21 5.0e-4, S22 3.5e-4 at
  worst, held as above), and at 8.7, 9.6 and 11.1 GHz, between its samples, S agrees
  with full solves on the same mesh within 7.0e-9 (held to 3e-8). 45 s against 143 s for
  the full sweep, the container's start included.

## A dielectric sheet through Floquet ports

Floquet ports (ADR 0111) are checked on a unit cell, `tests/integration/
test_palace_floquet.py`: 10 x 10 mm across, 40 mm along z, periodic in x and y (two
periodic pairs), a Floquet port on each end and a slab of εr = 4 from z = 15 to 25 mm
filling the cell: an infinite sheet in the generic air (εr = 1.0006). A plane wave at θ
from the normal has the same k_t = k sin θ in every layer, k_z,i = √(εr,i k0² − k_t²),
and wave impedances in the ratio of 1/k_z (TE) or k_z/εr (TM), so the sheet is a section
of line:

$$g = \frac{Z_s - Z_a}{Z_s + Z_a}, \qquad p = e^{-j k_{z,s} d}, \qquad r = \frac{g (1 - p^2)}{1 - g^2 p^2}, \qquad t = \frac{(1 - g^2) p}{1 - g^2 p^2}$$

and at the ports S11 = r e^{−2jk_{z,a}z₀}, S21 = t e^{−jk_{z,a}(L − d)}. Below c/a (30 GHz)
only the specular order propagates. Palace's TE vector is k_t × n with n each port's own
normal, so seen from the far port a TE wave's S21 is −t (TM's is t). Normal incidence is
written 1e-7 rad off the normal: at k_t = 0 Palace takes TE from round-off in each
port's normal, and the two ends of the cell came out 90° apart. Meshed at 2.5 mm, order
2, at 5, 8 and 12 GHz. Measured (2026-12-06):

- Normal incidence, both ports excited: S11 within 4.8e-5 and 1.7e-4 at 5 and 8 GHz, S21
  within 4.2e-5 and 3.2e-4 (held to 3e-4 and 5e-4), both 1.9e-3 at 12 GHz, five
  order-2 elements per wavelength in the sheet (held to 2e-3 and 3e-3); S22 equal to
  S11 and S12 to S21.
- 30°, TE and TM: within 4e-5 at 5 GHz, 3e-4 at 8 GHz and 1.6e-3 at 12 GHz (held to
  4e-4, 5e-4 and 2e-3), the angle holding over the sweep; the power in the specular
  orders 1 to five digits (held to 1e-4); the cross-polarized order below 6e-5 (held
  to 1e-3).

## See also

- [Electromagnetics theory](help:theory/electromagnetics)
- [Analyses](help:guides/analyses)
- [Heat transfer and transfers](help:verification/heat) for heat generation and
  imported Lorentz clouds.

## Sources

- D. M. Pozar, *Microwave Engineering*, 4th edition, Wiley, 2012, §6.3: the
  rectangular cavity's resonant frequencies and its Q from conductor loss (Eq. 6.46);
  §3.3 the rectangular waveguide's TE10 mode; §4.4 ABCD matrices and their
  S-parameters.

- K. Fujiwara and T. Nakata, "Results for benchmark problem 7 (asymmetrical conductor
  with a hole)", *COMPEL* 9 (1990) 137-154; the problem statement at
  https://www.compumag.org/wp/wp-content/uploads/2018/06/problem7.pdf.
- L. D. Landau and E. M. Lifshitz, *Electrodynamics of Continuous Media*, 2nd edition,
  Pergamon, 1984, §59: the conducting sphere in a periodic field.
- R. L. Stoll, *The Analysis of Eddy Currents*, Clarendon Press, 1974: skin effect in
  round wires, tubes and billets.
- D. B. Montgomery, *Solenoid Magnet Design*, Wiley, 1969: the central field of a
  thick uniform-current solenoid.
