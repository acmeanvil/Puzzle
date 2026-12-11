---
title: Radiation transport
section: verification
order: 90
keys: verification:radiation transport
summary: OpenMC on Puzzle's geometry and mesh: the uncollided flux from a point source in an absorber against its closed form, Godiva's k_eff on two libraries against the ICSBEP benchmark, a tokamak plasma's power, tritium production in LA-7310's lithium deuteride sphere against measurement, dpa, helium and hydrogen in iron against the library's cross sections, IRDFF-II dosimetry reactions against quadrature, FENDL-3.2c against TENDL-2025 on one blanket, activation and shutdown dose against closed forms, and the FNG-ITER shutdown dose experiment against measurement.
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
| LA-7310 6LiD sphere, 14.1 MeV source: tritons per Li atom in 7LiH samples | measured, Los Alamos 1978 | FENDL-3.2c | E/C 0.92–1.08 inside 127 mm; 0.95–1.30 at 200, 300 mm | 1.020, 1.041, 1.023; 1.119, 1.216 |
| The same, 6LiH samples | the same | FENDL-3.2c | E/C 1.0–1.35 inside 201 mm; 1.2–1.8 at 300 mm | 1.161, 1.098, 1.250, 1.237; 1.529 |
| Thin iron sphere, 14.1 MeV source at its centre: body dpa, helium, hydrogen | S σ R/V from FENDL-3.2c's MT 444, 206+207, 203–205 | FENDL-3.2c | 0.2 % + 4σ | −6.6e-8, each |
| Solid iron sphere: elements' totals against the body's | its track-length total | FENDL-3.2c | 0.5 % + 4σ | −0.37 %, −0.42 %, −0.42 % |
| Dilute nickel sphere, 14.1 MeV source: Ni-58(n,p) | IRDFF-II's σ(14.1 MeV), 353.1 mb; S σ R/V | IRDFF-II on FENDL-3.2c | 1e-6; 0.2 % + 4σ | 0; −2.7e-8 |
| The same, Watt fission spectrum: Ni-58(n,p), Al-27(n,α), In-115(n,n′)In-115m | the spectrum folded with each table (quadrature) | the same | 0.5 % + 4σ | −0.10 %, −0.21 %, −0.04 % |
| Blanket (Fe-Cr wall, Be, Li2O 60 % Li-6), 14.1 MeV source: FENDL-3.2c against TENDL-2025 | each other | both | TENDL's breeder under 1 % of FENDL's (its Li-6 has no (n,t)) | TBR 0.937 → 0.018 |
| 100 mm Fe-Cr shell alone, the same: heating, dpa, He, H | each other | both | 25 % each | +0.3 %, −12.5 %, −4.3 %, +9.2 % |
| Dilute Fe-56 sphere, an hour at 1e12 n/s of 14.1 MeV: activity at shutdown and an hour on | Mn-56 alone, n σ S R (1 − e^(−λT)) e^(−λt) | FENDL-3.2c, TENDL-2025 FNS chain | 1 % | +0.042 %, +0.056 % |
| The same: decay heat per decay | Mn-56's decay energy | the chain | (printed) | 2.5215 against 2.5226 MeV |
| The same: dose rate in the room an hour on, 6,337 elements | A Σ y h(E) / (4πr²), ICRP-116 AP | the same | 5 % + 4σ each; mean 1 % | mean +0.047 %, spread 1.8 % |
| Three dilute Fe-56 spheres, a tabulated source of 14.0–14.2 MeV in a 0.8 rad cone: activity of the two in it, at shutdown and an hour on | n σ̄ (S/Ω) ∫dV/r² each, σ̄ over the band | FENDL-3.2c, the FNS chain cut 2 deep (67 of 3,820 nuclides) | 1.5 % | −0.13 %, −0.12 % |
| The same: the sphere behind the cone; the two in it against each other | none; ∫dV/r² of each | the same | 1e-4 of the first; 3 % | 0; within 0.3 % |
| The same: H*(10) rate an hour on, one sphere removed, 1,575 elements in the spheres' box alone | A Σ y h10(E) ⟨1/(4πd²)⟩, d from the one left, ICRP-74 | the same | 8 % + 4σ each; mean 2 % | −0.84 % (by error), spread 8.1 % (5 mm voxels) |
| FNG-ITER dose experiment, campaign 1 (SINBAD NEA-1553/55): H*(10) in the counter at 1, 7, 15, 30, 60 days | measured (Geiger-Müller) | ENDF/B-VIII.0, its chain cut 4 deep | C/E 0.75–1.5 | 0.936, 1.093, 1.155, 1.164, 1.196 |
| The same, against Peterson et al.'s cell-based OpenMC R2S on the same model | their Table 5 | the same | 15 % | 1.066, 0.941, 0.873, 0.890, 1.022 |
| FNG-ITER, campaign 2: H*(10) in the NE105 scintillator at 19 times, 1.2 hours to 20 days | measured (UKAEA-CCFE-PR(19)76, Table 5) | the same | C/E 0.6–1.6 | 0.73–0.94, mean 0.838 |
| The same, against UKAEA's OpenMC R2S | their C/E | the same | (printed) | 0.92–1.03 of theirs, mean 0.980 |
| The same: Ni-58(n,p) in the six foils | measured | IRDFF-II on the same | 15 % + 3σ each; mean within 5 % + 3σ of theirs (0.946) | C/E 0.965, 0.836, 0.998, 1.000, 0.840, 0.726 (σ 6–14 %); mean 0.907 ± 0.036 |
| Slab heated by a 14.1 MeV point source: far face's mean temperature | T0 + ∫q x dV/(kA) | FENDL-3.2c | 2 % | +0.20 % (CalculiX) |
| The same, Code_Aster against CalculiX | one mesh | | 1e-3 of the rise | 7.3e-5 |
| The same, thermal growth of the far face | α ∫(T − T0) dV / A | | 1e-3 | +3.5e-8 |
| Mosteller's Doppler-defect pin cell (3.1 % UO2, borated water, mirrored): k at hot zero power, fuel 600 K | MCNP6.2, 1.17705 ± 9 pcm | ENDF/B-VII.1 | 200 pcm + 3σ | 1.17718 ± 29 pcm (+13) |
| The same, hot full power, fuel 900 K | MCNP6.2, 1.16759 ± 9 pcm | the same | 200 pcm + 3σ | 1.16747 ± 26 pcm (−12) |
| The same: fuel temperature coefficient | MCNP6.2, −2.29 ± 0.03 pcm/K | the same | 0.15 pcm/K + 3σ | −2.355 ± 0.094 pcm/K |
| Cardinal: the slab one way (feedback off), far face's mean temperature | T0 + ∫q x dV/(kA) | FENDL-3.2c | 2 % | +0.00 % |
| Cardinal: the same, the temperature fed back (two passes) | the same; the first pass's heating | the same | 2 %; 3 % | +0.00 %; 494.2 → 496.0 W |
| Cardinal: heat, structure and transport together, far face's growth | α ∫(T − T0) dV / A | the same | 1e-3 | +5e-15 |
| Cardinal: Mosteller's pin at 26 W, the fuel's temperature fed back (three passes): k | OpenMC alone at the temperatures Cardinal solved | ENDF/B-VII.1 | 50 pcm + 3σ | 1.16768 ± 80 pcm (−32); fuel 909.6 K |
| The same: fuel temperature coefficient, pass 1 (600 K) to the last | MCNP6.2, −2.29 pcm/K | the same | 0.4 pcm/K + 3σ | −2.273 ± 0.201 pcm/K |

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

**Tritium breeding: LA-7310.** Los Alamos measured tritium made in lithium hydride
samples through a sphere of ⁶LiD (95.6 % ⁶Li, 0.753 g/cm³) shells, radii 22.2 to 300 mm,
around a 14 MeV T(d,n) source (Hemmendinger, Wallace et al., LA-7310, 1978): f(r) = 4πr²
× tritons per Li atom per source neutron, at the 1 mm gaps between shells (50.5, 76.65,
126.5, 200.5 mm) and at the outside, in ⁶LiH and ⁷LiH. Modelled: the shells as the
report gives them, each gap filled by a sample shell (⁶LiH above the equator, ⁷LiH below)
diluted a millionfold so it changes nothing around it, its tritons from its body's
track length (`body_tritium_production`) over its lithium atoms; a 14.1 MeV point
source in a vacuum cavity; no target assembly or room. 2 million histories, about a
minute; each sample's rate to 0.1–0.4 %.

⁷Li makes tritons only above 2.8 MeV, so it follows the source's neutrons: the inner
three agree within 4 %, the measurement's own 6 % random and 3 % normalisation. Further
out the calculation falls short (12 % at 200 mm, 22 % at 300 mm); the report's four
calculations differed by up to 25 % there. The report's best calculation (Calc IV, 1978
data) was 15 to 20 % above this one everywhere, and the report says a 15 % lower ⁷Li
cross section near 14 MeV would fit the measurement, which is what today's evaluations
have. ⁶Li makes most of its tritons below its 240 keV resonance, from neutrons slowed in
the sphere: the calculation is 10 to 25 % short, as the report's own calculation was of
the low-energy captures it measured (²³⁸U(n,γ) 13 to 24 % inside 200 mm); at 300 mm, 53 %
short, the room's thermal neutrons coming back in (the three samples there spread from
24.7 to 33.6). The whole sphere makes 0.791 ± 0.001 tritons per source neutron, the
bodies' totals summing to the model's own tally. `tests/integration/test_openmc_tritium.py`.

**Damage and gas in iron.** A 10 mm sphere of natural iron diluted a millionfold, a
14.1 MeV point source at its centre: each neutron crosses it once without colliding, a
track length per source neutron of the radius, so the body's average per atom is
S σ R / V exactly, for each reaction. σ comes from FENDL-3.2c's own files at 14.1 MeV,
the iron isotopes weighted as OpenMC expands the element: damage energy (MT 444)
257 000 eV b, which at E_d = 40 eV is an NRT displacement cross section of 2562 b;
helium (MT 206 + 207) 45.9 mb; hydrogen (MT 203–205) 187 mb. All three come out within
1e-7: the units, the per-atom division, the NRT factor and the threshold. The same
sphere at full density, its threshold set on the material: each element's dpa, helium
and hydrogen times its atoms, summed, is 0.4 % under the body's track-length total, the
share of track in the sliver between the faceted sphere and its straight-sided tets
(which hold 1.8 % less volume, so element values per atom on a coarse curved mesh read
that much high). `tests/integration/test_openmc_damage.py`.

**Dosimetry.** IRDFF-II's reactions are responses, not transported: each σ(E) weights
the neutron track length in a body (OpenMC's energy-function filter), giving the rate per
target atom an activation foil measures. Puzzle reads the ENDF file itself (a unit test
holds it to step 0's openmc.data reading: Ni-58(n,p) 364.0 mb at 14 MeV, 133 points, 7
steps) and moves the second energy of each step up by one part in 10⁹, since OpenMC
0.15.3 crashes on a repeated energy. A 10 mm sphere of nickel diluted a millionfold
around a point source: the flux in it is the source's spectrum and its track length the
radius. At 14.1 MeV the flux-averaged Ni-58(n,p) cross section is the table's 353.1 mb to
seven digits, the rate S σ R/V to 3e-8. In a Watt fission spectrum (OpenMC's U-235
parameters) three reactions with steps in their tables, one to a product state (MF10),
agree with a quadrature of the same spectrum and table within their statistics: 108.3,
0.705 and 186.1 mb (for scale, IRDFF-II's own U-235 values are about 108, 0.70 and 190
mb). `tests/integration/test_openmc_dosimetry.py`.

**FENDL-3.2c against TENDL-2025.** One model run on each library, every result with an
error set side by side (`post.library_compare`), a difference called significant only
beyond three times the two runs' combined uncertainty. Every composition is written in
nuclides (Fe-54 to 58, Cr-52, Be-9, Li-6, Li-7, O-16) so both read the same ones; TENDL
installed per nuclide (eight through NJOY in 4 minutes). On a blanket about a 14.1 MeV
source (a 10 mm Fe-Cr wall, 50 mm of beryllium, 300 mm of Li₂O at 60 % Li-6) FENDL
breeds 0.937 tritons per source neutron and TENDL 0.018: **TENDL-2025's Li-6 has no
Li-6(n,t) reaction** (its resonances are elastic and capture only, no MT 105 anywhere in
the file; TALYS, which makes TENDL, isn't meant for so light a nucleus), so its breeder
makes nothing, and its heating falls 61 %. FENDL-3.2c takes Li-6 from ENDF/B. A study
reading Li-6 from TENDL-2025 is warned when its run starts; TENDL as a fill (the default
for fusion) never supplies Li-6, which FENDL has. Beryllium differs too: on TENDL the
multiplier's heating doubles and its tritons are 2.2 times FENDL's. On the first wall
alone, 100 mm of Fe-Cr: heating +0.3 %, dpa −12.5 %, helium −4.3 %, hydrogen +9.2 %,
all significant at statistics of 0.1 %: dpa differs most, the damage energies of the
two evaluations. `tests/integration/test_openmc_libraries.py`.

**Activation and shutdown dose.** An *irradiation* step runs OpenMC's rigorous two-step
(R2S) method: a neutron transport for each voxel and material's flux and reaction rates,
the activation under the history and cooling (CRAM, the depletion chain), and decay
photons from the activated materials transported at each cooling time. A 10 mm sphere
of Fe-56 diluted a thousandfold sits in a vacuum room 400 mm across, a 14.1 MeV point
source of 10¹² n/s at its centre, for an hour, then cools an hour. Fe-56(n,p) makes
Mn-56 (2.58 h), all but about 10⁻³ of the activity; every neutron crosses the dilute
sphere once, so Mn-56 is made at n σ S R, σ from FENDL-3.2c's own file, and its activity
is n σ S R (1 − e^(−λT)) e^(−λt): +0.042 % at shutdown, +0.056 % an hour on (the rest
the other products). The decay heat per decay is 2.5215 MeV against Mn-56's 2.5226. The
decay photons leave the sphere unscattered, so the effective dose rate in the room is
A Σ y h(E) / (4πr²), averaged over each voxel, with Mn-56's lines and ICRP-116's
coefficients read from OpenMC's data by a script of the test's own: over 6,337 elements
at least 100 mm out, +0.047 % on average with a spread of 1.8 %. Each element's activity
is its own material's in its voxel; summed with the elements' volumes it falls 11.6 %
short of the total, of which 10.9 % is the coarse tets holding less than the sphere.
`tests/integration/test_openmc_activation.py`.

**An irradiation's options.** Three spheres of Fe-56 diluted a thousandfold (10 mm) in a
vacuum room, a source tabulated in energy and angle (spectrum 5): neutrons of 14.0–14.2
MeV, uniform in cos θ within 0.8 rad of +y and none elsewhere. Two spheres sit in the
cone, one behind it. The activation mesh spans the spheres' box alone (*activated*), one
of the two in the cone is *removed* at shutdown, the chain is cut two steps deep (67 of
3,820 nuclides) and the dose is H*(10). A sphere in the cone makes n σ̄ (S/Ω) ∫dV/r²
Mn-56 per second, Ω the cone's solid angle: the total is −0.13 % from it at shutdown and
−0.12 % an hour on; the sphere behind the cone has none; the elements outside the box
have no activation or dose, the whole model its fluence. With one sphere removed the
dose is the other's alone, A Σ y h10(E) times the mean of 1/(4πd²) over each voxel's points, d to the
sphere's centre, ICRP-74's H*(10) typed into the test's own script:
−0.84 % weighted by the elements' errors (5 mm voxels, 6–8 % each).
`tests/integration/test_openmc_irradiation_options.py`.

**FNG-ITER, campaign 1.** The measured benchmark: in 2000 the Frascati Neutron Generator
irradiated a metre-wide block of stainless steel and water-equivalent Perspex, a mock-up
of ITER's vacuum vessel, in four pulses over three days (18 hours of beam), then a
Geiger-Müller counter in a cavity behind 22.5 cm of it read the dose rate for two months.
The model is Peterson et al.'s (Nucl. Fusion 64 (2024) 056011), converted from SINBAD's
MCNP input and published with their research data (Zenodo 10660030, CC-BY 4.0): Puzzle's
test rebuilds its 301 CSG cells as STEP solids (the cells sum to the block's 891,648.648
cm³ exactly; two are empty in the MCNP model), takes its D-T source tabulated in energy
and angle along the beam, activates the 65 cells about the cavity they activated on 2 cm
voxels (35,718 regions), removes the steel insert pulled out for the counter, and reads
H*(10) in the counter's sphere. The dose is 0.94–1.20 of the measured from 1 to 60 days
(theirs 0.88–1.32; MCR2S's, in Eade et al.'s 2019 comparison, 1.13–1.48), and within 13 %
of theirs at every time: the overprediction at long cooling that every analysis of this
campaign finds. The six Ni-58(n,p) foils come out 0.907 ± 0.036 of the measured on
average (theirs 0.946 on the same library; the foils are a fraction of a cm³, so 10⁷
neutrons leave them at 6–14 %). The counter's 1 mm aluminium shell is left out (about
1 %). SINBAD's inputs and data aren't freely redistributed, so none of it is in Puzzle:
the test reads the deposit's `r2s` folder from `PUZZLE_FNG_DATA` (download
`research_data.tar.xz` from doi.org/10.5281/zenodo.10660030 and extract `r2s/`), and needs
`endf-b-viii.0`, `chain-endf-b8.0-pwr` and `irdff-ii`; it runs about two and a half hours.

**FNG-ITER, campaign 2.** A second irradiation of the same block in 2000, five pulses
over two days, read by a tissue-equivalent plastic scintillator (NE105, a 46 mm cylinder)
in the cavity at 19 times from 1.2 hours to 20 days. The same model with that history and
detector gives 0.73–0.94 of the measured dose (mean 0.84), within 8 % of UKAEA's OpenMC
analysis at every time (0.92–1.03 of it): a little above it right after shutdown and a
little below at long cooling, as campaign 1 sits against Peterson et al.'s. It runs about
seven hours. `tests/integration/test_openmc_fng_iter.py`.

**Doppler.** Mosteller's benchmark (LA-UR-07-1000, Appendix A) is a PWR pin cell, 3.1 %
enriched UO2 in pure zirconium cladding with a void gap, in water with 1400 ppm
boron at 600 K, every face a mirror (an infinite lattice), at hot zero power (the fuel at
600 K) and hot full power (900 K, its radius grown by thermal expansion). It exercises
three things a reactor model needs: mirrors (*Reflective boundary* on every outer face),
each body's cross sections at its temperature (*Temperature (cross sections at)*), and
water's hydrogen bound (`c_H_in_H2O` on the water's composition). Both k values are within
13 pcm of MCNP6.2 on the same library (Brown, LA-UR-19-24824: 1.17705 and 1.16759) and the
fuel temperature coefficient is −2.355 ± 0.094 pcm/K against its −2.29 (the 44 solutions
Mosteller gathered averaged −2.30). `tests/integration/test_openmc_doppler.py`, about an
hour.

**Cardinal.** The same slab, solved on Cardinal in one run, OpenMC and MOOSE together:
with the feedback off its far face is step 3's closed form on the heating Cardinal
tallied, to the digits printed; with it on, the second pass runs at the temperatures the
heat solve found (3.6 K above the first) and the heating moves by its statistics alone
(iron's resonances barely broaden over a few kelvin). With solid mechanics joined by
thermal expansion, the far face grows by exactly α∫(T − T0) dV/A (the slab's cold face held
along x, its faces y = 0 and z = 0 on rollers: each ∫σ dV is then zero).
Mosteller's pin at 26 W in a 10 cm slice, the fuel's conduction solved by MOOSE and its
temperature fed back to OpenMC: the first pass runs at 600 K, the next at the fuel's
909.6 K mean (clad and water stay near 600 K), and k falls by Doppler alone, 1.17789 to
1.16768, a coefficient of −2.273 ± 0.201 pcm/K against the benchmark's −2.29. OpenMC
alone, with each body set to the temperature Cardinal solved, gives k within 32 pcm.
`tests/integration/test_cardinal.py`.

`tests/integration/test_openmc_benchmarks.py`. `tests/integration/test_openmc.py` checks
the plumbing: a steel block's heating summed over the mesh equals OpenMC's own total
for the body, and integrated it equals the body's power. Both skip without OpenMC's
image or the libraries (`PUZZLE_NUCLEAR_DATA` names where they are). See
[Radiation transport](help:guides/radiation-transport).
