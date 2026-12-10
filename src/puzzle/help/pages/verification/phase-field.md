---
title: Phase field
section: verification
order: 75
keys: verification:phase-field
summary: MOOSE's phase field against the sharp-interface limits: Allen–Cahn shrinking a cylinder by its curvature, and a Cahn–Hilliard droplet settling at the Gibbs–Thomson potential with its content conserved.
adrs: 0111
---

A phase field's interface is diffuse, but as its width δ shrinks against the shapes it
bounds, it must behave as a sharp interface with energy σ. The benchmarks check that
limit on MOOSE (ADR 0111), with the model given as Puzzle asks for it: δ = 50 µm,
σ = 1 J/m². Both use `tests/phase_field_cases.py`: a slab 0.7 mm square and one element
thick whose corner is a quarter disc of radius R0 = 0.5 mm, the disc starting at phase 1
and the rest at 0, tetrahedra of δ/6. The slab's faces pass nothing, so the quarter
stands for a whole cylinder. `tests/integration/test_phase_field.py`.

| Benchmark | Reference | Test tolerance | Measured |
| --- | --- | --- | --- |
| Allen–Cahn cylinder | $R^2 = R_0^2 - 2 m \sigma t$ | rate 1 %, energy 0.2 % | +0.89 %, −0.016 % to +0.14 % |
| Cahn–Hilliard droplet | Gibbs–Thomson, $\mu = \sigma / R$ | 0.5 %; content 1e-12 | +0.45 %; 6e-14 |

## Allen–Cahn: curvature-driven motion

`test_allen_cahn_shrinks_a_cylinder_by_its_curvature`: an order parameter's interface
moves toward its centre of curvature at $v = m \sigma / R$ (m the interface mobility,
1e-9 m⁴/(J·s)), so a cylinder shrinks as

$$R^2 = R_0^2 - 2 m \sigma t$$

whatever its starting radius, and its free energy is σ times its area. R is taken from
the phase content, $\pi R^2 / 4 = \int \phi \, dA$. BDF2 at 1 s to 80 s, the slope of
R² fitted from 10 s, after the sharp start has relaxed into the tanh profile.

Measured (2026-12-10): dR²/dt 0.89 % fast as R fell from 0.502 to 0.305 mm; the free
energy within −0.016 % to +0.14 % of σ times the area; it fell at every step. On MOOSE's
own hexahedra the rate was 2.3 % fast at δ/4 and 0.49 % at δ/8: the mesh's error,
falling as h².

## Cahn–Hilliard: the Gibbs–Thomson potential

`test_cahn_hilliard_settles_at_the_gibbs_thomson_potential`: a conserved concentration
(diffusivity 1e-8 m²/s) settles into equilibrium, where the chemical potential is the
same everywhere and, the phases being 1 apart,

$$\mu = \frac{\sigma}{R}$$

The matrix and the droplet each hold μ / f″ of the other phase (f″ = 2W at 0 and 1), so
the droplet's area is the phase content less the whole slab's share of that. BDF2 at
2 s to 200 s.

Measured (2026-12-10): μ = 2005.3 J/m³ against σ/R = 1996.4 J/m³ (+0.45 %), its spread
over the model 0.12 % of it at 200 s; the phase content constant to 6e-14; the free
energy never rose.

## Sources

- S. M. Allen and J. W. Cahn, "A microscopic theory for antiphase boundary motion and
  its application to antiphase domain coarsening", *Acta Metallurgica* 27 (1979)
  1085-1095: curvature-driven motion.
- J. W. Cahn and J. E. Hilliard, "Free energy of a nonuniform system. I. Interfacial
  free energy", *Journal of Chemical Physics* 28 (1958) 258-267: the interface's
  energy and profile.
