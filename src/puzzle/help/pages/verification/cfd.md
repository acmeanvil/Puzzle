---
title: Flow
section: verification
order: 70
keys: verification:cfd
summary: Laminar, heated and turbulent channel flow, their 2D and axisymmetric forms, the shoot-outs of Code_Saturne, OpenFOAM and MOOSE, Darcy flow in a porous column and its consolidation, start-up flow and a liquid column on an elastic bar, against Poiseuille, the energy balance, Nu = 8.235, Dean's correlations, diffusion series, Terzaghi and an end-loaded bar's modes.
adrs: 0011, 0012, 0016, 0048, 0090, 0111
---

Flow is checked on channels, where the answer is known: plane Poiseuille flow, the heat
balance and developed profile between uniformly heated plates, and Dean's correlations
for turbulent channels. Every benchmark runs on both of the main CFD solvers,
Code_Saturne and OpenFOAM, which also run as a shoot-out pair on one mesh. MOOSE (ADR
0111) runs the laminar ones: the channel, the pipe on hexahedra and the heated channel,
and a shoot-out against OpenFOAM, and the turbulent channel with k-ε. All are steady but the temperature front, a time march on Code_Saturne, and MOOSE's start-up flow and liquid column on an elastic bar (fluid–structure interaction).

| Benchmark | Reference | Solvers | Test tolerance | Measured |
| --- | --- | --- | --- | --- |
| Laminar channel | plane Poiseuille | Code_Saturne, OpenFOAM, MOOSE | peak 1 %, profile 1 %, dp/dx 2 % | peak −0.23 % and −0.21 %; dp/dx −0.95 %; MOOSE peak −0.23 %, dp/dx −0.95 % |
| Laminar shoot-out | each other, one mesh | Code_Saturne and OpenFOAM | velocity L2 1 %, peak 0.5 %, pressure L2 2 % | 0.16 %, 0.05 %, 0.13 % |
| Laminar shoot-out | each other, one mesh | MOOSE and OpenFOAM | 0.35 %, 0.02 %, 0.28 % | 0.31 %, 0.017 %, 0.25 % |
| Heated channel | energy balance; Nu = 8.235 | Code_Saturne, OpenFOAM, MOOSE | 1 %; 2 % of the profile | −0.5 %; 0.03 % and 0.02 %; MOOSE −0.5 %, 0.02 % |
| Turbulent channel, Re 1e5 | Dean (1978) | Code_Saturne, OpenFOAM; k-ε and k-ω SST | dp/dx 10 %, Uc/U 3 % | −3.2 % to −8.2 %; −0.3 % to −2.6 % |
| Turbulent channel, Re 1e5 | Dean (1978) | MOOSE; k-ε | dp/dx 2 %, Uc/U 3 % | −1.66 %; −1.82 % |
| Turbulent viscosity, Re 1e5 | the log law's mean, κ u_τ δ / 6 | Code_Saturne, OpenFOAM, MOOSE; k-ε and k-ω SST | 30 % | −9.8 % to +22.7 % |
| Laminar pipe on hexahedra | Hagen–Poiseuille | Code_Saturne, OpenFOAM, MOOSE | dp/dz 4 %, profile 4 % | −2.0 %, −1.7 %, −2.5 %; 1.9 %, 1.8 %, 2.0 % |
| Outlet pressure level | the outlet's 100 and −50 Pa | Code_Saturne, OpenFOAM | 1 mPa | exact |
| Turbulent heated plates, Re 2e4 | energy balance | OpenFOAM, Code_Saturne; k-ε and k-ω SST | 1 % | −0.07 %, −0.06 %; +0.10 %, −0.07 % |
| 2D plane Poiseuille | plane Poiseuille | OpenFOAM, Code_Saturne | as 3D | peak −0.10 %, −0.21 % |
| 2D axisymmetric pipe | Hagen–Poiseuille | OpenFOAM, Code_Saturne | peak 1 %, profile 1 %, dp/dy 2 % | peak −0.25 %, −0.18 % |
| 2D heated plates | energy balance; Nu = 8.235 | OpenFOAM, Code_Saturne | 1 %; 2 % | +0.23 %, +0.22 %; 0.19 %, 0.09 % |
| Temperature front, transient | Ogata and Banks (1961) | Code_Saturne | 1 % of the rise | 0.53 %, 0.50 % |
| Porous column, steady | p linear, Darcy's law | MOOSE | 1e-6 of p0; velocity 1e-6 | 7.4e-10 Pa; nine digits |
| Porous column, inflow | p(0) = q μ L / k | MOOSE | 1e-6 | exact |
| Porous column, drained | the diffusion series | MOOSE | 0.3 % of p0 | 0.272 % at 5 ms to 0.053 % at 20 ms |
| Consolidation, drained | u = q m L | MOOSE | 1e-6 | nine digits |
| Terzaghi consolidation | Terzaghi (Verruijt 2013) | MOOSE | p 0.4 % of q, settlement 0.4 %, total stress 0.12 % | 0.33 %, −0.31 %, 0.099 % at 2 s |
| Start-up of plane Poiseuille flow | the series solution | MOOSE | 0.3 % of the steady peak | 0.27 % |
| Liquid column on an elastic bar, steady | p0 L / E | MOOSE (fluid–structure interaction) | 1e-6 | exact |
| Liquid column on an elastic bar, in time | the bar with an end mass, series | MOOSE (fluid–structure interaction) | 0.7 % of the static shortening | 0.60 % |

The methods are described in [Flow](help:theory/cfd); setting up a flow study is in
[Analyses](help:guides/analyses). A test whose solver isn't installed is skipped, not
passed.

## Laminar channel

Water ($\rho$ = 998.2 kg/m³, $\mu$ = 1.002e-3 Pa·s) enters a channel h = 10 mm high and
100 mm long at a uniform U = 1 mm/s, so Re = 10 on the gap. The side faces are symmetry
planes, which makes the flow two-dimensional, and it develops within a few millimetres
into plane Poiseuille flow:

$$u(y) = \frac{6 U y (h - y)}{h^2}$$

$$\frac{dp}{dx} = -\frac{12 \mu U}{h^2}$$

so the centreline speed is 1.5 U and the gradient −0.1202 Pa/m. The project is
`benchmarks/channel_flow` (structured hexahedra, 0.5 mm, 37,989 cells).

`tests/integration/test_channel_flow.py` `test_poiseuille_profile_and_pressure_gradient`
runs it on Code_Saturne and OpenFOAM and reads cell values at their centres: the peak
velocity at x = 70 mm within 1 % of 1.5 U, the profile there within 1 % (relative L2),
and the pressure gradient between x = 50 and 80 mm within 2 %. Measured (the benchmark's
README, ADR 0016):

| Quantity | Code_Saturne 9.2 | OpenFOAM v2412 | Theory |
| --- | --- | --- | --- |
| Peak velocity ÷ U | 1.4966 (−0.23 %) | 1.4969 (−0.21 %) | 1.5 |
| Profile at 70 mm, L2 | 0.21 % | | parabola |
| dp/dx, 50 to 80 mm | −0.1191 Pa/m (−0.95 %) | | −0.1202 Pa/m |

The repo records OpenFOAM's peak velocity only; its profile and gradient pass the same
tolerances. MOOSE's finite-volume Navier–Stokes, solved by Newton in three iterations,
gives Code_Saturne's figures to the digit: peak −0.226 %, profile 0.210 %, dp/dx
−0.947 % (2026-12-09).

`test_hagen_poiseuille_on_hexahedra` (ADR 0090 OF-2): water at 1 mm/s in a 10 mm bore,
50 mm long, on the butterfly hexahedra of a cylinder (1 mm cells), against
Hagen–Poiseuille, $u = 2U(1 - r^2/R^2)$ and $dp/dz = -8 \mu U / R^2$, each within 4 %
(five cells across the radius). Those cells are not parallelepipeds: OpenFOAM's volume
centres stood up to 2.1e-5 m from the node averages Puzzle matched them to, and the
results could not be read; Puzzle now computes the centres as OpenFOAM does (to 8e-14 m).
Measured 2026-11-17: dp/dz −1.7 % (OpenFOAM), −2.0 % (Code_Saturne); the profile 1.8 %
and 1.9 % (L2). MOOSE (2026-12-09): dp/dz −2.5 %, the profile 2.0 %.

## Shoot-out

The benchmark study lists OpenFOAM as Code_Saturne's shoot-out partner (ADR 0011, 0016):
both run on one hexahedral mesh and their cell values are compared directly, by the
study's own metrics: velocity relative L2 within 1 %, its largest value within 0.5 %,
pressure relative L2 within 2 %.
`tests/integration/test_cfd_shootout.py` `test_channel_flow_shootout` checks both runs
share one mesh and every metric passes; it needs both solvers and is skipped otherwise.
ADR 0016 records velocity L2 0.16 %, peak 0.05 %, pressure L2 0.13 %.

`test_moose_joins_the_channel_shootout` (ADR 0111) runs MOOSE against OpenFOAM on the
same mesh by the same metrics, and holds them just above what was measured on
2026-12-09: velocity L2 0.313 % (under 0.35 %), its largest value 0.017 % (0.02 %),
pressure L2 0.254 % (0.28 %).

`test_both_solvers_keep_the_outlet_pressure` (ADR 0090 CS-1): the laminar channel in
2D with its outlet at 100 Pa, then −50 Pa; the outlet column's mean pressure must be
the outlet's within 1 mPa (a sixth of the channel's drop) on both solvers. Code_Saturne
had returned 0 to 0.003 Pa for 100 Pa and stopped on −50 Pa. Measured 2026-11-17:
100.000 and −50.000 Pa on both.

## Heated channel

Air at 15 mm/s and 20 °C between plates h = 10 mm apart, 100 mm long, each plate adding
q = 10 W/m² (Re = 10), the side faces symmetry planes, 0.5 mm hexahedra, time-marched
to steady with a 2 s pseudo time step. Where the flow is fully developed the axial
gradient is uniform, axial conduction into and out of a slice cancels, and the bulk
(velocity-weighted) temperature rises at exactly

$$\frac{dT_b}{dx} = \frac{2 q}{\rho c_p U h}$$

With $\eta = y/h$, Poiseuille flow under a uniform wall flux has the developed profile
(Nu = 8.235 on the hydraulic diameter 2h; Shah and London)

$$T(\eta) - T(1/2) = \frac{12 q h}{k} \left( \frac{\eta^3}{6} - \frac{\eta^4}{12} - \frac{\eta}{12} + \frac{5}{192} \right)$$

`tests/integration/test_heated_channel.py` `test_heated_channel` (Code_Saturne,
OpenFOAM) holds the bulk gradient between 40 and 80 mm to 1 % of the energy balance and
the profile at 60 mm to 2 % of its wall-to-centre range. Near the inlet heat conducts
back out through the fixed-temperature inlet (the Péclet number is about 7), and near
the outlet's zero-gradient condition the balance does not hold, so those are left out.
ADR 0016 records the bulk gradient 109.5 K/m (Code_Saturne) and 109.53 K/m (OpenFOAM)
against 110.08 K/m (−0.5 %), and the profile error 0.03 % and 0.02 %. MOOSE runs it
without the pseudo time step, by Newton (2026-12-09): 109.53 K/m (−0.498 %), the profile
0.02 %. Its inlet is a fixed velocity along the inlet's normal beside the fixed
temperature, as on the others: MOOSE refuses a fixed temperature beside its flux inlet.

## Turbulent channel

Water at a mean 5 m/s in a 20 mm channel 1 m long (Re = 1e5 on the full height), side
faces symmetry planes, 2 mm cells putting the first cells at $y^+$ ≈ 200, where wall
functions belong. Dean's correlations for plane channels:

$$C_f = 0.073 Re^{-1/4}$$

$$\frac{dp}{dx} = -\frac{C_f \rho U^2}{H}$$

$$\frac{U_c}{U} = 1.28 Re^{-0.0116}$$

`tests/integration/test_turbulent_channel.py` `test_turbulent_channel` runs k-ε and
k-ω SST with wall functions on Code_Saturne and OpenFOAM (and k-ε on MOOSE), and holds the pressure
gradient between 0.6 and 0.9 m to 10 % and the centreline ratio at 0.85 m to 3 %.
Measured (the test's docstring, ADR 0016):

| Model | Code_Saturne 9.2: dp/dx, Uc/U | OpenFOAM v2412: dp/dx, Uc/U |
| --- | --- | --- |
| k-ε | −7.0 %, −0.3 % | −6.5 %, −1.6 % |
| k-ω SST | −3.2 %, −1.9 % | −8.2 %, −2.6 % |

The two codes' wall functions and k-ε variants differ (Code_Saturne's is the
linear-production one), which is why they differ from each other by a few per cent. At
Re = 13,300 ($Re_\tau$ ≈ 390, air) both under-predicted the friction by 13-16 % on 2 mm
and 1.25 mm meshes alike: wall functions need a developed log layer, so the benchmark is
run at Re = 1e5.

MOOSE (ADR 0111) runs k-ε on its segregated finite-volume form, solved by SIMPLE with
equilibrium wall functions, held to 2 % on the gradient. Measured 2026-12-09 at the
test's 1500 iterations (16 minutes): dp/dx −1.66 %, Uc/U −1.82 %; at 3000, −1.35 % and
−1.37 %.

The same runs check the turbulent viscosity (ADR 0090 CS-2: Code_Saturne 9.2 names it
`TurbVisc`, which was never read): its mean over the section at 0.85 m against the log
law with the stress linear across the half height δ, $\nu_t = \kappa u_\tau y (1 - y/\delta)$,
whose mean is $\kappa u_\tau \delta / 6$ ($u_\tau$ from Dean's friction), within 30 %:
the models' own $\nu_t$ differ near the centre, where the log law is a mixing length's
guess. Measured 2026-11-17: Code_Saturne k-ε −9.8 %, SST +16.9 %; OpenFOAM k-ε −0.2 %,
SST +22.7 %; 2026-12-09 MOOSE k-ε +15.7 % (+5.0 % at 3000 iterations: its turbulent
viscosity is still settling at 1500).

## Turbulent heated plates

Air at 30 m/s between plates h = 10 mm apart, 100 mm long (Re = 2e4), both walls
adding q = 1000 W/m², a 2D planar region on 0.5 mm quadrilaterals ($y^+$ ≈ 30 at the
first cell), k-ε and k-ω SST with wall functions, 2000 iterations. Whatever the
profiles, the bulk temperature rises at $2 q / (\rho c_p U h)$.
`tests/integration/test_turbulent_heated_channel.py`
`test_turbulent_heated_plates_balance_energy` takes the bulk over 20 mm bands of cells
about x = 40 and 80 mm (each cell weighted by u times its area) and holds the slope
between them to 1 % of the balance (ADR 0090 OF-1). Measured 2026-11-17, slope over the
balance:

| Model | OpenFOAM v2412 | Code_Saturne 9.2 |
| --- | --- | --- |
| k-ε | 0.9993 | 1.0010 |
| k-ω SST | 0.9994 | 0.9993 |

OpenFOAM's temperature is a passive scalar with diffusivity $\nu/Pr + \nu_t/Pr_t$, and
under wall functions $\nu_t$ is not zero on the wall face; with the wall gradient set to
$q/k$ the same case gave 1.56 (k-ε) and 1.47 (SST) times the balance, so the gradient is
now $q / (k + \rho c_p \nu_t / Pr_t)$ face by face (`exprMixed`).

## 2D and axisymmetric flow

A 2D model is solved as its mesh extruded one cell thick by the adapter: planar faces
`empty` on OpenFOAM and symmetry on Code_Saturne, an axisymmetric model as a 5° wedge
(ADR 0048). `tests/integration/test_cfd_2d.py`, on OpenFOAM and Code_Saturne:

- `test_plane_poiseuille`: the laminar channel as a 2D region (10 mm gap, 50 mm long,
  Re 10) with the 3D benchmark's tolerances, peak and profile 1 %, dp/dx 2 %, and no
  velocity across the layer (under 1e-6 U).
- `test_hagen_poiseuille_axisymmetric`: a pipe R = 5 mm, 50 mm long, axisymmetric about
  Y, the same water and speed:

$$u(r) = 2 U \left( 1 - \frac{r^2}{R^2} \right)$$

$$\frac{dp}{dy} = -\frac{8 \mu U}{R^2}$$

  peak 2 U within 1 %, profile 1 %, gradient 2 %.
- `test_heated_plates_2d`: the heated channel in 2D, bulk gradient 1 % and profile 2 %.

Measured (ADR 0048):

| Case | Exact | OpenFOAM | Code_Saturne |
| --- | --- | --- | --- |
| Plane Poiseuille, peak u/U | 1.5 | −0.10 % | −0.21 % |
| Plane Poiseuille, dp/dx | −0.12024 Pa/m | −0.34 % | −0.45 % |
| Hagen–Poiseuille, peak u/U | 2.0 | −0.25 % | −0.18 % |
| Hagen–Poiseuille, dp/dy | −0.32064 Pa/m | +0.22 % | +0.17 % |
| Heated plates, bulk dT/dx | 110.081 K/m | +0.23 % | +0.22 % |
| Heated plates, Nu 8.235 profile | | 0.19 % | 0.09 % |

Code_Saturne's steady algorithm runs away on a wedge, so without a pseudo time step it
time-marches at 0.5 h/U there.

## A temperature front in plug flow

`tests/integration/test_cfd_transient.py` `test_a_temperature_front_in_plug_flow`
(Code_Saturne; OpenFOAM's adapter runs steady flow only): a 2D channel 200 mm long and
10 mm wide whose walls are symmetry planes, so the flow is uniform at U = 5 mm/s. Air
starts at 20 °C and the inlet is held at 30 °C from t = 0. Along the channel the
temperature then follows Ogata and Banks' solution on a half-line, with
$\alpha = k / (\rho c_p)$ and $s = 2 \sqrt{\alpha t}$:

$$\frac{T - T_0}{T_1 - T_0} = \frac{1}{2} \left( \mathrm{erfc} \frac{x - U t}{s} + e^{U x / \alpha} \mathrm{erfc} \frac{x + U t}{s} \right)$$

Cells are 1 mm, steps 50 ms (Courant 0.25), first order in time, and results come back
at 0, 10 and 20 s, one step per output time. The test checks the start (the physics'
initial temperature, to EnSight's single precision), the velocity (U to 1e-3) and the
temperature everywhere within 1 % of the rise.

Measured (Code_Saturne 9.2, 2026-11-15): the largest error 0.53 % of the rise at 10 s
and 0.50 % at 20 s.

## Porous flow in a column

`tests/integration/test_porous_flow.py` (MOOSE's PorousFlow, ADR 0111): a column 1 m
long and 0.1 m square, its sides impermeable, water (μ 1.002e-3 Pa·s, K_f 2.2 GPa) in a
medium of permeability 1e-12 m² and porosity 0.2, 20 mm hexahedra.

- `test_a_steady_column_is_linear`: p0 = 100 kPa at one end and 0 at the other, so p is
  linear and the Darcy velocity k p0 / (μ L) along the column, both exact for linear
  elements. Measured: the worst node 7.4e-10 Pa, the velocity to nine digits.
- `test_a_flux_into_the_column_raises_its_pressure`: a Darcy flux q = 1e-5 m/s in at
  one end, 0 at the other: p(0) = q μ L / k = 10020 Pa. Measured: exact.
- `test_a_drained_column_follows_the_series`: the column at p0 drained at one end from
  t = 0, the pressure diffusing at c = k K_f / (φ μ):
  $p = p_0 \frac{4}{\pi} \sum_n \frac{1}{2n+1} \sin\frac{(2n+1)\pi x}{2L} e^{-(2n+1)^2 \pi^2 c t / 4L^2}$.
  Backward Euler at 0.1 ms. Measured (2026-12-09): 0.272 %, 0.130 %, 0.075 % and
  0.053 % of p0 at 5, 10, 15 and 20 ms; the test holds 0.3 %.

## Consolidation

`tests/integration/test_consolidation.py` (MOOSE, the poroelasticity coupling): the same
column made a soil (E 10 MPa, ν 0.25, Biot coefficient 1), on rollers along its sides and
far end, all impermeable, loaded by q = 100 kPa on its near end, which drains. With
$m = 1/(K + 4G/3)$ the confined compressibility and $S = \phi/K_f$ the storativity, the
water first takes $p_0 = q m/(S + m)$, then drains at $c = (k/\mu)/(S + m)$, about
0.012 m²/s, by the same series as the drained column, while the end settles from
$u_0 = q m L S/(S + m)$ to $q m L$ by Terzaghi's degree of consolidation
$U = 1 - \frac{8}{\pi^2} \sum_n \frac{1}{(2n+1)^2} e^{-(2n+1)^2 \pi^2 c t / 4L^2}$.

- `test_a_drained_soil_settles_by_its_load`: steady, p = 0 and the settlement q m L.
  Measured: nine digits.
- `test_terzaghi_consolidation`: 0.05 s steps to 40 s. Measured (2026-12-09): the
  pressure within 0.33 % of q at 2 s and 0.03 % at 40 s, the settlement −0.31 % at 2 s
  and −0.025 % at 40 s, and the total stress σ′ − p within 0.099 % of −q five elements
  in from the drain (at the drain an element's stress holds its mean pressure: 3.6 % off
  at 2 s). The test holds 0.4 %, 0.4 % and 0.12 %.

## Flow in time and fluid–structure interaction

`tests/integration/test_fsi.py` (MOOSE's finite-element Navier–Stokes, ADR 0111).

`test_plane_poiseuille_flow_starts_up_as_the_series`: a liquid (ρ 1000 kg/m³, μ 1 Pa·s)
at rest between walls h = 0.1 m apart is driven from t = 0 by a pressure drop
G = 100 Pa/m (pressure outlets at both ends, symmetry across):

$$u(y, t) = \frac{G y (h - y)}{2 \mu} - \sum_{n \, odd} \frac{4 G h^2}{\mu \pi^3 n^3} \sin\frac{n \pi y}{h} e^{-n^2 \pi^2 \nu t / h^2}$$

On 5 mm hexahedra with BDF2 at 10 ms, measured (2026-12-10): 0.203 %, 0.225 % and
0.266 % of the steady peak at 0.1, 0.3 and 1 s; the test holds 0.3 %.

The piston: an elastic bar 1 m long (E 1 MPa, ν 0, ρ 1000 kg/m³, 0.1 m square, on
rollers) held at its far end pushes on a 1 m column of liquid (ρ 1000 kg/m³, μ 1 mPa·s)
whose other end is an outlet at p0 = 1 kPa. Steady
(`test_a_steady_liquid_presses_the_bar_by_its_outlet_pressure`), the bar shortens by
p0 L / E and the liquid's pressure is p0 throughout: measured to 1e-6. Put on at once
(`test_the_liquid_column_is_an_added_mass_on_the_bar`), the liquid moves as one slug,
an end mass M = ρ_f L A on the bar. With $\beta_n L \tan \beta_n L = \rho_s A L / M$,
$\omega_n = \beta_n \sqrt{E/\rho_s}$ and modal masses $m_n$, the interface moves by

$$u(t) = -p_0 A \sum_n \frac{\sin^2 \beta_n L}{m_n \omega_n^2} (1 - \cos \omega_n t)$$

whose first period is 0.231 s (0.199 s without the liquid). On 50 mm hexahedra with
BDF2 at 1 ms to 0.3 s, measured (2026-12-10): within 0.60 % of the static shortening
throughout; the test holds 0.7 %. MOOSE's Newmark form of the interface condition drove
the liquid at twice the bar's speed (a period of 0.30 s), so the bar's velocity is a
variable of its own and the interface a penalty on the velocities' jump.

## Sources

- A. Ogata and R. B. Banks, *A Solution of the Differential Equation of Longitudinal
  Dispersion in Porous Media*, U.S. Geological Survey Professional Paper 411-A, 1961.
- R. K. Shah and A. L. London, *Laminar Flow Forced Convection in Ducts*, Academic
  Press, 1978: plane Poiseuille flow, Nu = 8.235 between plates with uniform heat flux.
- A. Verruijt, *Theory and Problems of Poroelasticity*, Delft University of Technology,
  2013, section 2.2: Terzaghi's problem.
- R. B. Dean, "Reynolds number dependence of skin friction and other bulk flow
  variables in two-dimensional rectangular duct flow", *Journal of Fluids Engineering*
  100 (1978) 215-223.
- B. E. Launder and D. B. Spalding, "The numerical computation of turbulent flows",
  *Computer Methods in Applied Mechanics and Engineering* 3 (1974) 269-289: k-ε and
  wall functions.
- F. R. Menter, "Two-equation eddy-viscosity turbulence models for engineering
  applications", *AIAA Journal* 32 (1994) 1598-1605: k-ω SST.
