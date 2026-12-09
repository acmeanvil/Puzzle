---
title: Radiation transport
section: verification
order: 90
keys: verification:radiation transport
summary: OpenMC on Puzzle's geometry and mesh: the uncollided flux from a point source in an absorber against its closed form, and Godiva's k_eff on two libraries against the ICSBEP benchmark.
adrs: 0112
---

Radiation transport runs on OpenMC, tracking on the bodies themselves (faceted for
DAGMC) and tallying on Puzzle's tetrahedra. Monte Carlo answers carry their own
statistical error, so each check allows for it as well as a fixed tolerance.

| Benchmark | Reference | Library | Test tolerance | Measured |
| --- | --- | --- | --- | --- |
| Thermal point source at a corner of a B-10 absorber | S e^(−Σr)/(4πr²), track length per shell | ENDF/B-VII.1 | 1 % + 3σ per shell | −0.02 %, −0.28 %, +0.87 %, +0.06 % (σ 0.2–0.4 %) |
| Godiva, HEU-MET-FAST-001 | k_eff 1.0000 ± 0.0010 (ICSBEP) | ENDF/B-VII.1 | 3σ, the benchmark's and the run's | 0.99999 ± 0.00046 |
| Godiva | the same | ENDF/B-VIII.0 | the same | 0.99888 ± 0.00049 |
| D-T plasma (R0 3 m, a 1 m) in a vacuum torus inside a steel wall | its rate × 17.59 MeV = its fusion power; the wall's halves equal | FENDL-3.2c | 1 %; 4σ + 1 % | 67.49 MW; 19.00 / 18.92 MW |
| Slab heated by a 14.1 MeV point source: far face's mean temperature | T0 + ∫q x dV/(kA) | FENDL-3.2c | 2 % | +0.20 % (CalculiX) |
| The same, Code_Aster against CalculiX | one mesh | | 1e-3 of the rise | 7.3e-5 |
| The same, thermal growth of the far face | α ∫(T − T0) dV / A | | 1e-3 | +3.5e-8 |

**The absorber.** A 4 cm cube of boron-10 thinned to 2.16 kg/m³ (Σ about 0.5 /cm), a
0.0253 eV point source of 10¹² n/s at a corner. B-10 absorbs some 3840 b at that energy
against about 2 b of scattering, so the flux is the uncollided one to about 5e-4, and in
a convex body in vacuum nothing comes back. Absorption goes as 1/v, so the nuclei's
thermal motion leaves the rate unchanged and Σ is N σ at 2200 m/s. The flux times each
element's volume, summed over the elements in a shell about the source (0.5–1, 1–1.5,
1.5–2, 2–3 cm), is set against the closed form integrated over the same elements. That
checks the source's place, its strength, the per-volume and cm-to-m conversions, and the
exponential's Σ from shell to shell. Element by element, the collision estimator's own
error estimates are too noisy at a few counts to weigh a fit, so the shells are summed.

**Godiva.** A bare sphere of highly enriched uranium, radius 8.7407 cm, with the
benchmark's atom densities, faceted at 1° (volume within 1e-4). 2.0 million active
histories on each library; the two differ by 112 ± 67 pcm.

**Heat and structure.** A steel slab 50 mm thick, 200 × 200 mm across, held at T0 on
one face and insulated elsewhere, a 14.1 MeV point source of 10¹⁶ n/s at a corner of the
far face (494 W deposited). The heat crossing a plane is the power deposited beyond it,
so for any shape of heating the far face's mean temperature is T0 + ∫q x dV/(kA) exactly,
q as OpenMC tallied it; mapping it to the nodes keeps the total and shifts that moment a
little. On to the structure: the cold face held along x only and two corners stopping
the rigid motions leave no force at the supports along the face, so ∫σxx dV = 0 and the
far face moves out by α∫ΔT dV/A on average, exactly in the discrete solution too.
`tests/integration/test_nuclear_heating_transfer.py`.

**A plasma.** A small D-T tokamak plasma (openmc-plasma-source) in a torus of vacuum
inside a 0.2 m steel wall: the run takes the plasma's own neutron rate (2.40e19 n/s) as
its source rate, which times 17.59 MeV per D-T neutron is the plasma's fusion power; the
two halves of the wall either side of y = 0 take the same heat, so the plasma is where
its parameters put it, about the z axis. 0.15 % of the heat lands in chamber elements
along the wall, where the mesh's straight-sided tets and the wall's facets differ.
`tests/integration/test_openmc_fusion.py`.

`tests/integration/test_openmc_benchmarks.py`. `tests/integration/test_openmc.py` checks
the plumbing: a steel block's heating summed over the mesh equals OpenMC's own total
for the body, and integrated it equals the body's power. Both skip without OpenMC's
image or the libraries (`PUZZLE_NUCLEAR_DATA` names where they are). See
[Radiation transport](help:guides/radiation-transport).
