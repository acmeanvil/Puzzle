---
title: Level set
section: verification
order: 76
keys: verification:level-set
summary: MOOSE's conservative level set carried by a typed velocity and by a flow study's: a translated disc, Olsson's vortex reversed, and dye pushed down a channel against what flows in.
adrs: 0111
---

A level set must carry its interface where the velocity says, keep the phase's volume
when the velocity keeps volume, and take a solved flow's velocity as readily as a typed
one. The benchmarks check that on MOOSE (ADR 0111) with Olsson and Kreiss's
conservative level set, Crank–Nicolson in time, the interface thickness the mesh's mean
edge length. All use slabs one element thick of first-order tetrahedra, so a disc
stands for a cylinder (`tests/level_set_cases.py`). `tests/integration/test_level_set.py`.

| Benchmark | Reference | Test tolerance | Measured |
| --- | --- | --- | --- |
| Translated disc | centroid at $x_0 + U t$ | 0.2 µm; volume 0.08 % | 0.166 µm; 0.07 % |
| Olsson's vortex | back to the start at T | centroid 6 µm; shape 7.3 µm; volume 2.9 % | 5.8 µm; 7.18 µm; −2.81 % |
| Dye in a channel | $V_0 + U H w t$; front at $1.5 U$ | volume 0.75 %; front 2.5 % | +0.68 %; −2.3 % |

## A translated disc

`test_a_typed_velocity_carries_a_disc`: a disc of radius 0.4 mm moved at 1 mm/s for
1 s, tetrahedra of 50 µm, Δt 0.02 s. Its centroid must be at $x_0 + U t$ and its volume
and the content ∫φ dV must stay as they started.

Measured (2026-12-11): the centroid within 0.166 µm of $U t$ (0.3 % of an element) and
0.081 µm across; the volume within 0.07 % of the first step's (that is −0.38 % of
πR² times the thickness, the meshed disc's facets); the content to 4.4e-5.

## Olsson's vortex

`test_olssons_vortex_brings_the_disc_back`: LeVeque's reversing swirl in a 1 mm square,

$$u = -U \sin^2(\pi x) \sin(2 \pi y) \cos(\pi t / T), \quad v = U \sin(2 \pi x) \sin^2(\pi y) \cos(\pi t / T)$$

(x, y in mm), U = 1 mm/s, T = 2 s: a disc of radius 0.15 mm at (0.5, 0.75) mm is drawn
into a thin spiral filament and, the flow reversing, comes back at T. Tetrahedra of
1/64 mm, Δt 0.01 s. The shape error is the area between where φ > ½ and the disc,
divided by the disc's perimeter (a length).

Measured (2026-12-11): the centroid back at (−1.9, −5.5) µm; the shape error
7.18 µm, under half an element (4.38 µm at the start, the meshed disc's own); the
volume −2.81 % of the disc's at T, lost in the filament's thinnest part; the content
constant to 1.1e-4 throughout. Under Crank–Nicolson the typed velocity is taken at
each step's midpoint; taken at its end, the disc came back 9.4 µm short (Δt v₀).

## Dye pushed by a flow study

`test_a_flow_studys_velocity_pushes_dye_down_a_channel`: water enters a channel 10 mm
long and 2 mm high at 1 mm/s (Re 2), solved steady by MOOSE's finite-volume
Navier–Stokes; its velocity is transferred to a level set that starts in the first
millimetre and is held at 1 on the inlet. The dye grows by what flows in, $V_0 + U H w t$
(w the thickness), and its front on the centreline runs at Poiseuille's peak, 1.5 U.
Tetrahedra of 0.1 mm, Δt 0.025 s to 4 s.

Measured (2026-12-11): the volume within +0.68 % of $V_0 + U H w t$, the content
−0.17 %; the front from 1 to 4 s at 1.4658 mm/s, −2.3 % of 1.5 U, where the
transferred velocity is +0.29 %: the tip, ever sharper as the parabola stretches, is
rounded by the reinitialisation.

## Sources

- E. Olsson and G. Kreiss, "A conservative level set method for two phase flow",
  *Journal of Computational Physics* 210 (2005) 225-246.
- E. Olsson, G. Kreiss and S. Zahedi, "A conservative level set method for two phase
  flow II", *Journal of Computational Physics* 225 (2007) 785-807: the reinitialisation
  and the vortex test.
- R. J. LeVeque, "High-resolution conservative algorithms for advection in
  incompressible flow", *SIAM Journal on Numerical Analysis* 33 (1996) 627-665: the
  reversing swirl.
