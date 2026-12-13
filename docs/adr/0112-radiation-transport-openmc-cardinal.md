# 0112. Add radiation transport on OpenMC, and neutronics coupled to heat and structure on Cardinal

- Status: **Accepted and built (maintainer, 2026-12-11)**: every step of decision 11
  (0 to 6) built and measured, 2026-12-05 to 2026-12-11, each step's figures in its
  "Step n results" section and summed up in "Where it stands"; the maintainer's answers
  of 2026-12-05 are folded into the decisions and listed at the end; step 0's amendments
  are marked "(step 0)" in the decisions
- Date: 2026-12-05

## Context

The maintainer asked (2026-12-05) for OpenMC and Cardinal to be brought into Puzzle, the
primary use being **fission and fusion devices and what their radiation does to the
structures that contain them**:

- **Fission**: reactor pressure vessels, core barrels and internals, biological shields,
  containment liners, spent-fuel casks.
- **Fusion**: vacuum vessels, first wall and blanket structures, port plugs, magnet
  windings and cases, cryostats, bioshields.

What those structures need from transport is what Puzzle already analyses: heat (nuclear
heating becomes temperature, then stress and fatigue), and the radiation damage that limits
their life (fast fluence, displacements per atom, gas production, activation and the dose
after shutdown). No adapter transports particles today; ADR 0111's MOOSE adapter and the
transfers (ADR 0009) can take a heat source once something computes it.

The nuclear data libraries asked for: **FENDL-3.2c, TENDL and IRDFF-II** for fusion, and
**ENDF/B-VII.1 and ENDF/B-VIII.0** for fission.

**OpenMC** (checked 2026-12-05 from its repository and user guide, v0.16.0 of 2026-08-05,
not yet by a run here):

- Monte Carlo neutron and photon transport, continuous-energy (also multigroup and a
  random-ray solver); MIT licence; MIT, Argonne and contributors, active (last push
  2026-12-02).
- Geometry: constructive solid geometry, or CAD through **DAGMC**: a watertight, imprinted
  and merged surface triangulation (`.h5m`) loaded as `openmc.DAGMCUniverse`, materials
  assigned by name.
- Run modes: k-eigenvalue and fixed source; kinetics parameters (β_eff, Λ by iterated
  fission probability); depletion (`CoupledOperator`, `IndependentOperator`); decay
  sources for shutdown dose rate; weight-window variance reduction.
- Scores: flux, reaction rates by name or MT, `heating` and `heating-local`,
  `damage-energy` (MT 444), `H3-production`, current, pulse height; results per source
  particle with their statistical uncertainty, in an HDF5 statepoint read by
  `openmc.StatePoint`.
- **Unstructured mesh tallies** through libMesh (any 3D element, collision estimator) or
  MOAB (tetrahedra, with DAGMC); mesh results written to VTK, VTU or VTKHDF.
- Runs: conda-forge on Linux and macOS, official Docker images including a DAGMC build
  (`openmc/openmc`); no native Windows (Docker or WSL).

**Cardinal** (checked 2026-12-05 from its repository and documentation):

- A MOOSE application wrapping OpenMC and NekRS; LGPL-2.1; Argonne-led, active (last push
  2026-12-04); one release, v0.1 (2026-07-08, "baseline release … tied to NekRS v23").
- `OpenMCCellAverageProblem`: each MOOSE element is mapped to the OpenMC cell holding its
  centroid; temperature and density are volume-averaged per cell and set in OpenMC;
  tallies (`CellTally`, or a `MeshTally` on the MOOSE mesh itself) come back as fields,
  normalised to a `power` (eigenvalue) or `source_strength` (fixed source) and divided by
  the mapped volume so integrals are kept; Picard iteration with relaxation (constant,
  Robbins–Monro, Dufek–Gudowski) and statistical triggers on k and on tallies.
- OpenMC as the main application or as a sub-application through MultiApps and
  Transfers; the other side MOOSE heat conduction, BISON, thermal hydraulics or NekRS.
- A `MoabSkinner` rebuilds DAGMC geometry each iteration from temperature (and density)
  bins, provided the MOOSE mesh follows the `.h5m`'s material boundaries; a tokamak
  tutorial couples DAGMC geometry, OpenMC heating and heat conduction.
- **No binary, package or published image**: v0.1 has no assets and removed its
  unmaintained Dockerfile; the repository has Apptainer build scripts. It is built from
  source with its own MOOSE, libMesh, PETSc, OpenMC and NekRS submodules
  (`ENABLE_NEK=false` is needed with MOOSE's conda environment); Linux; the executable
  is `cardinal-opt`, run as `mpiexec -np N cardinal-opt -i input.i`; data from
  `OPENMC_CROSS_SECTIONS`.

**openmc-plasma-source** (checked 2026-12-05: `fusion-energy/openmc-plasma-source`, MIT,
v0.9.1 of 2026-10-09, last push 2026-11-10): builds an `openmc` source object from the
parameters that describe a plasma (a tokamak's shape and profiles; ring and point
sources).

**The nuclear data** (checked 2026-12-05 from `openmc-data-storage/openmc_data`, the
scripts that make and fetch OpenMC's HDF5 libraries, and `openmc-dev/data`):

| Library | Role here | What exists for OpenMC |
| --- | --- | --- |
| FENDL-3.2c (IAEA) | Fusion transport, the reference library for fusion neutronics; 3.2c the current release | `generate_fendl.py` (default release 3.2c; also 3.2b, 3.2a, 3.2): neutron ENDF from the IAEA processed by NJOY to HDF5; photo-atomic data in the same release |
| TENDL (2025, 2023) | Nuclides and reactions FENDL lacks; activation; high energies | `generate_tendl.py` (2025 default, 2023; ENDF, 3.1 GB compressed, 13.9 GB unpacked for 2025); depletion chains incl. a fusion-spectrum one, `chain_tendl_2025_endf80_fns.xml` |
| IRDFF-II (IAEA) | Dosimetry: activation-foil and detector reaction rates, spectrum checks | **No converter**: a dosimetry library is response cross sections, not a transport library |
| ENDF/B-VII.1 | Fission transport, thermal scattering, depletion | Ready HDF5 library (`urls_h5.py`, hosted by Argonne; NNDC, 250–2500 K, the one Cardinal's download script fetches); depletion chains `chain_endfb71_pwr.xml` and `_sfr.xml` |
| ENDF/B-VIII.0 | Fission transport beside VII.1, for comparison | Ready HDF5 library (`urls_h5.py`, hosted by Argonne); depletion chains `chain_endf_b8.0_pwr.xml` and `_sfr.xml` |

The IAEA's own pages answered only a browser check here, so release contents, sizes and
licence terms of FENDL-3.2c and IRDFF-II are to be read in step 0. (Read in step 0: "Step 0
results" and decision 2.)

Constraints, as for ADR 0111: installers do not grow (ADR 0068 decision 10, ADR 0111
decision 2); neither program runs natively on Windows; an adapter claims a capability
only when its benchmark passes (ADR 0006); results are tied to their inputs by hash
(ADR 0090 package 1), so the nuclear data must be part of a run's key.

## Step 0 results (2026-12-05)

Measured here, Windows with Docker Desktop, 14 cores to Docker. Every chain step 0 names
ran; the figures below replace "checked from its repository" where they differ.

**Images**

| | OpenMC (official, by digest `7dc2e350…`) | Cardinal (`containers/cardinal`, built here) |
| --- | --- | --- |
| OpenMC | 0.15.3 (27e38e8) | commit 66359e5 (reports "0.0.0": shallow clone, no tags) |
| DAGMC / libMesh in OpenMC | yes / yes | yes / yes |
| Python in the image | openmc, numpy, scipy, h5py, mpi4py; **no** pymoab module (MOAB built in `/root/MOAB`, not installed), **no** openmc-plasma-source, openmc_data, gmsh | openmc API (same commit), openmc-plasma-source 0.9.1 |
| NJOY | `/usr/local/bin/njoy` | not needed |
| Baked-in data | NNDC ENDF/B-VII.1 at **294 K only** (`/root/nndc_hdf5`) | none (mounted) |
| Size on disk | 8.38 GB | 13.9 GB (4.06 GB compressed) |
| MOOSE modules | — | fluid and solid properties, heat transfer, Navier–Stokes, ray tracing, reactor, **solid mechanics**, stochastic tools, subchannel, thermal hydraulics |
| Build time | — | libMesh 325 s, WASP 15 s, Cardinal with OpenMC, DAGMC, MOAB and the modules 684 s (14 jobs), image export 154 s; PETSc 677 s (built alone, with its downloads) |

**Libraries**

| Library | Got by | Size | On disk | Contents | Temperatures | Terms |
| --- | --- | --- | --- | --- | --- | --- |
| ENDF/B-VII.1 | script (anl.box.com) | 1.58 GiB, 36 s | 5.81 GB, 65 s to unpack | 423 n, 21 thermal, 100 photon, 423 WMP | 250–2500 K (6) | US DOE evaluation, open |
| ENDF/B-VIII.0 | script (anl.box.com) | 3.38 GB | 12.73 GB | 556 n, 34 thermal, 100 photon, no WMP | 250–2500 K (6) | open |
| FENDL-3.2c | **browser only** (IAEA Cloudflare check) | n ENDF 265 MB, photo-atomic 4.3 MB | 2.21 GB HDF5 | 192 n, 61 photo-atomic (with ENDF/B-VIII.0 relaxation) | 250–2500 K (6) | IAEA terms of use |
| TENDL-2025 | script (tendl.imperial.ac.uk) | 3.52 GB tarball; per-nuclide files too | — | ENDF, NJOY needed | as processed | CC-BY-4.0 |
| IRDFF-II | **browser only** | 33.4 MB | one ENDF file | 70 materials (MF3 145, MF10 31, MF33 80) | 293.6 K | IAEA terms of use |

NJOY on one TENDL-2025 nuclide (Fe-56, one core): 106 s at one temperature, 199 s at six.
FENDL-3.2c, all 192 neutron files at six temperatures and 61 photon files on 6 workers:
2 h 10 min wall, 12.8 CPU-hours (mean 241 s per nuclide; Gd-155 37 min, U-235 28 min),
2.21 GB, none failed. The steel block on FENDL-3.2c against ENDF/B-VII.1: neutron heating
equal to 0.1 %, total heating 3.9 % higher (gamma chain; FENDL's iron and photon data are
ENDF/B-VIII.0's).

**Chains**

| Chain | Result |
| --- | --- |
| Steel block, Puzzle's side: B-rep → DAGMC | 6 surfaces, 540 triangles, watertight (`check_watertight` 0/144 unmatched edges), faceted volume error −1e−16 |
| Steel block, OpenMC: heating on Puzzle's tet mesh (libMesh reading Puzzle's Exodus) | 4,950 elements, same order as the Exodus file, volumes equal to 5e−15; mesh tally = whole-block tally to 5e−13; 126,010 eV per source neutron = 2,019 W at 1e17 n/s; 15 s for 2e6 histories |
| Plasma source (openmc-plasma-source 0.9.1, a DEMO-like parameter set) | births inside R0 ± a and \|Z\| < κa; plasma volume 3 % under the elliptic torus (triangularity); mean energy 14.03 MeV, σ 0.92 MeV; neutron rate × 17.59 MeV = 5,377 MW against the 5,340 MW reported |
| IRDFF-II Ni-58(n,p) through the energy-function filter, Cf-252 spectrum | OpenMC 118.52 mb ± 0.09 %, direct fold 118.51 mb, IRDFF-II's own value 117.31 mb ± 1.89 % (a Maxwellian stood in for the evaluated spectrum) |
| Cardinal tutorials `lwr_solid`, `dagmc` (regression settings) | both identical to their gold CSVs (MOOSE CSVDiff) |
| Steel block through Cardinal, from Puzzle's files | 3 Picard iterations in 44 s; iteration 1 (294 K) 2,027.7 W, +0.44 % on route A (≈1σ); convective energy balance exact |
| Route A against route B, 1e7 histories each, independent seeds, each run's own σ | totals 0.23 % apart; per element z mean 0.008, std 1.015, 95.3 % within 2σ and 99.74 % within 3σ (Gaussian 95.5, 99.73) |
| conda-forge OpenMC 0.16.0 (linux-64), MOAB mesh tally | Puzzle's Exodus → legacy VTK → `mbconvert` → `.h5m`; mesh = block tally to 7e−14; 2,017.9 W against 2,018.9 W from libMesh on 0.15.3 |

## Step 2 results (2026-12-08)

Route A in Puzzle: the model (`radiation_transport`, point and volume sources, the
`eigenvalue` step, `Study.nuclear_data`), B-rep to DAGMC (`mesh/dagmc.py`), and the
`openmc` adapter, run from Puzzle's image everywhere (the maintainer's choice: DAGMC needs
pymoab, the mesh tally libMesh). What building it found, beyond step 0:

- **OpenMC 0.15.3's libMesh tally takes linear tetrahedra only, and no unused nodes**: on
  a tet10 mesh it scored nothing; with the corner nodes as tet4 but the mid-side nodes
  left in the Exodus file it read every element flat. The tally mesh is each
  tetrahedron by its four corners, nodes renumbered from 1; a curved tet10's bin is its
  straight-sided tet, whose volume OpenMC divides by. Other volume elements are refused.
- **OpenMC multiplies fixed-source tallies by the sources' summed strength**: the job
  passes each source's share and applies the rate itself.
- **A point source is a vertex, so on a face**, where DAGMC loses the particles it
  starts heading out ("no intersection found", the run stopped at its lost-particle
  limit). It is moved 1e-5 of the model's size (at least 1 µm) into a body it touches,
  checked inside by winding number; those particles leave at once, as they would have.
- The fixed-source benchmark the record named (an absorbing sphere's uncollided flux)
  is made in continuous energy: boron-10 at 0.0253 eV absorbs about 2000 times more than
  it scatters, and its 1/v absorption is unchanged by thermal motion. A point source sits
  at a cube's corner (a vertex: the source must be one), and the track length per shell
  of elements is compared, since element by element the collision estimator's own error
  estimates were too noisy at few counts to weigh a fit (they biased it by 3 to 10 %).
- The library's installed checksum is in every radiation-transport study's run key
  (`nuclear_data.choice.run_key`); no other study's key changed.

| Benchmark (`tests/integration/test_openmc_benchmarks.py`) | Reference | Measured |
| --- | --- | --- |
| B-10 absorber, 0.0253 eV point source at a corner, track length per shell 0.5–3 cm | S e^(−Σr)/(4πr²), Σ = N σ(2200 m/s), ENDF/B-VII.1 | −0.02 %, −0.28 %, +0.87 %, +0.06 % (σ 0.2–0.4 %) |
| Godiva (HEU-MET-FAST-001), 2.0e6 active histories | 1.0000 ± 0.0010 | ENDF/B-VII.1 0.99999 ± 0.00046; ENDF/B-VIII.0 0.99888 ± 0.00049 |

Plumbing (`tests/integration/test_openmc.py`): a steel block's heating summed over the
mesh equal to OpenMC's own total for the body (the same collision estimates), and the
W/m³ integrated equal to its power. Not done in step 2: a reflective boundary, the
heating energy balance and route A against step 0's Cardinal block (both need a source
off the geometry or the leakage tallied), and the native route (MOAB's HDF5 written by
Puzzle).

## Step 3 results (2026-12-08)

`transfer.heat_from_losses` takes `nuclear_heating` as it takes a loss density: nodal,
mapped, scaled so the target body keeps the power OpenMC deposited in it (the same body
by name at the source, else every element's), a `heat_generation` there. The transfer
reports the heating's noise (`transfer.nuclear_noise`): the body total's relative error,
the elements' combined as independent, and the share of its elements above 10 %; a
warning past 5 % on the total or half the elements. The Advisor's own check (decision 6)
is still to come. The transport and the heat are two components on one geometry: an
adapter refuses a component carrying a physics it doesn't solve.

| Check (`tests/integration/test_nuclear_heating_transfer.py`) | Reference | Measured |
| --- | --- | --- |
| Steel slab 50 x 200 x 200 mm, 14.1 MeV point source at a far corner (494 W): far face's mean temperature, cold face at T0, the rest insulated | T0 + ∫q x dV/(kA), exact for any q | +0.20 % on CalculiX |
| Code_Aster against CalculiX, one mesh | | 5.1e-4 K, 7.3e-5 of the rise |
| CalculiX's temperature into a structural study, the cold face held along x, two corners against rigid motion | far face's mean displacement α ∫ΔT dV / A (∫σxx dV = 0) | +3.5e-8 |

The run's own report on the heating: its total uncertain by 0.11 %, 91 % of the elements
above 10 %; the temperature still within 0.2 %, conduction smoothing the noise.

## Step 4 results (2026-12-09)

Fusion on route A, in five parts.

- **The plasma and empty space.** A `plasma_source` feature on a body
  (openmc-plasma-source's tokamak, its parameters in SI, about the global z axis; refused
  when its last closed surface leaves the body) in the library's **Vacuum (void)**
  material, DAGMC's `mat:void`. Building it found two faceting faults, both fixed: nested
  bodies (a torus's chamber and wall share a centre) are matched back by centre and
  volume together, and a body with a cavity is oriented shell by shell.
- **Tritium.** `H3-production` on the mesh, per body (track length) and over the whole
  model: `tritium_production`, `body_tritium_production` and `tritium_breeding_ratio`
  with its standard deviation. The statepoint renames the score `(n,Xt)`, so scores are
  read by position.
- **Damage and gas.** Damage energy (MT 444) and helium and hydrogen production per atom
  of each element's material: `dpa_rate` (NRT, 0.8 T/(2 E_d)), `helium_production`,
  `hydrogen_production` (appm/s; shown per full-power year too) and body averages. E_d is
  a new material property, `displacement_threshold`, else ASTM E521's by element.
- **Dosimetry.** A `dosimetry_reaction` feature, its reaction a number in the IRDFF-II
  list Puzzle ships (132 reactions, MF3 and MF10). Puzzle reads the ENDF file itself and
  moves the second energy of each step up by 1e-9 for OpenMC's energy-function filter
  (decision 2's workaround); `dosimetry_rate` per target atom and the flux-averaged
  cross section; IRDFF-II's checksum joins the run key.
- **Libraries side by side.** `post.library_compare` sets two runs' results with errors
  side by side, significant beyond 3σ combined; `body_nuclear_heating` per body. The
  full feature (a study's library as a list, run as choices, difference fields in the
  view) is not built yet: two studies and the comparison stand in.

| Benchmark | Reference | Measured |
| --- | --- | --- |
| D-T plasma in a vacuum torus, steel wall (`test_openmc_fusion.py`) | rate × 17.59 MeV = fusion power; the wall's halves equal | 67.49 MW; 19.00 / 18.92 MW; 0.15 % stray in the chamber's elements |
| LA-7310 ⁶LiD sphere, 14.1 MeV, tritons per Li atom (`test_openmc_tritium.py`) | measured, Los Alamos 1978 | ⁷Li E/C 1.02–1.04 inside 127 mm, 1.12 and 1.22 outside; ⁶Li 1.10–1.25, 1.53 at 300 mm |
| Dilute iron sphere, 14.1 MeV: dpa, He, H (`test_openmc_damage.py`) | S σ R/V from FENDL-3.2c's own files | −6.6e-8 each; solid iron's elements −0.4 % of the body's total |
| Dilute nickel sphere: Ni-58(n,p) at 14.1 MeV; three reactions in a Watt spectrum (`test_openmc_dosimetry.py`) | IRDFF-II's table; quadrature of the same | 353.1 mb to 1e-7; −0.10 %, −0.21 %, −0.04 % |
| Blanket and Fe-Cr wall, FENDL-3.2c against TENDL-2025 (`test_openmc_libraries.py`) | each other | TBR 0.937 against 0.018; wall heating +0.3 %, dpa −12.5 %, He −4.3 %, H +9.2 % |

LA-7310's ⁷Li agrees inside the measurement's 6 % random and 3 % normalisation where its
source neutrons dominate; outside, and for ⁶Li (whose tritons come from neutrons below
its 240 keV resonance), the calculation falls short as the report's own did on the
low-energy captures it measured (its ²³⁸U(n,γ) E/C 1.13 to 1.24), the room's thermal
neutrons adding at 300 mm. The report's best 1978 calculation sat 15 to 20 % above this
one for ⁷Li, as it said a 15 % lower cross section near 14 MeV would fix.

**TENDL-2025's Li-6 has no Li-6(n,t) reaction**: its resolved resonances (MF2, LRF 2)
carry neutron and capture widths only and MF3 has no MT 105, so a breeder on TENDL alone
breeds nothing (TBR 0.018 against FENDL's 0.937). It is the data, not the processing.
`nuclear_data.choice.KNOWN_GAPS` warns any run reading Li-6 from TENDL-2025; as a fill
(this record's fusion default) TENDL never supplies Li-6, which FENDL-3.2c has from
ENDF/B. Its Be-9 differs from FENDL's too (the multiplier's heating doubled).

## Step 5 results (2026-12-10)

Irradiation histories, activation and shutdown dose on route A, through OpenMC 0.15.3's
own `R2SManager` (no newer OpenMC needed).

- **One step, not two** (amends decision 5, the maintainer's choice of 2026-12-09): an
  **`irradiation`** step carries the history, the cooling times and a `shutdown_dose`
  switch, as R2S runs them in one go; there is no separate `shutdown_dose` step. Step
  settings hold scalars, so the history and cooling are text (`puzzle.irradiation`):
  "2 fpy at 1; 30 d at 0" (segments, a time at a share of the sources' strength) and
  "1 h, 1 d, 7 d" (after shutdown).
- **Depletion chains are installed like libraries** (`role="chain"`): openmc_data's
  `chain_tendl_2025_endf80_fns.xml` (fusion activation: TENDL-2025 reactions, isomer
  branching collapsed with the IAEA CoNDERC FNS spectrum; 3,820 nuclides, 33 MB) and
  ENDF/B-VII.1 and VIII.0 PWR chains, by script from openmc_data's repository (MIT)
  pinned to one commit, checked for a `<depletion_chain>` root. A study's chain is its
  own (`NuclearDataChoice.chain`) or by use; its checksum joins the run key.
- **Activation on a regular voxel mesh** over the model (a `voxel` setting, 20 across by
  default; each (voxel, material)'s volume by ray tracing, some 20 rays across a voxel),
  since OpenMC's material-volume ray tracing and track-length tallies don't run on
  Puzzle's unstructured tets; the results go back to the elements by centroid, each
  element's activity and decay heat from its own material in its voxel. Building it
  found that a selection of several bodies is several OpenMC materials (one per DAGMC
  volume): each mesh block is now placed in its volume by winding number.
- **Shutdown dose** in Sv/h: the decay photons' track length on the voxels weighted by
  ICRP-116's effective dose (AP) through an energy-function filter, so voids get their
  dose. A voxel's decay photons are kept only where its material is, so a thin wall in a
  coarse voxel needs OpenMC's source rejection limit lowered (to 1e-6).
- **Results** are a step per time point (decision 6's storage): accumulated
  `neutron_fluence`, `dpa`, `helium`, `hydrogen`, then `activity`, `decay_heat`,
  `dose_rate` with its error, `total_activity` and `total_decay_heat`.
- Activation reads cross sections from the transport library alone (FENDL-3.2c): chain
  nuclides it lacks decay but aren't transmuted further. The neutron transport runs
  twice, for the fields and inside R2S.

| Benchmark (`tests/integration/test_openmc_activation.py`) | Reference | Measured |
| --- | --- | --- |
| Dilute Fe-56 sphere, 1 h at 1e12 n/s of 14.1 MeV: activity at shutdown, 1 h on | Mn-56 alone, n σ S R (1 − e^(−λT)) e^(−λt), σ from FENDL-3.2c | +0.042 %, +0.056 % |
| Decay heat per decay | Mn-56's decay energy (chain) | 2.5215 against 2.5226 MeV |
| Dose rate an hour on, 6,337 room elements ≥ 100 mm out | A Σ y h(E) / (4πr²), ICRP-116 AP, each voxel's average | mean +0.047 %, spread 1.8 % |

### What FNG-ITER needed (2026-12-10)

The measured benchmark named for this step, the FNG-ITER shutdown dose experiment
(SINBAD NEA-1553/55), became possible with Peterson et al.'s research data (Nucl. Fusion
64 (2024) 056011; Zenodo 10660030, CC-BY 4.0): their OpenMC models converted from
SINBAD's MCNP input, the D-T source tabulated in energy and angle, and the campaigns'
histories. Matching the experiment took four options (the maintainer's choice of
2026-12-10), each general:

- **A tabulated source**: spectrum 5, an HDF5 table of `energy_bins`, `theta_bins` and
  `yields` (an accelerator's beam-target neutrons) about the source's `axis_x/y/z`, named
  by the feature's `extensions.openmc.source_table` (no file values in features yet),
  copied into the run, its content in the run key; one OpenMC source per angle band.
- **`dose`**: "effective" (ICRP-116, AP, the default) or "ambient" (H*(10), ICRP-74 table
  A.21), what a dose meter reads and the benchmarks quote.
- **`activated`** selections: the activation mesh spans their box alone, so its voxels
  can be fine where it matters; the per-element activation and dose cover that box.
- **`removed`** selections: activated, then void for the cooling (a port plug pulled, an
  insert swapped for a detector): a second `.h5m` with them void is R2S's photon model,
  which drops the decay photons of every (voxel, material) gone from it.
- **`chain_depth`**: the chain cut (`Chain.reduce`) to what the model's nuclides reach in
  that many steps; 0 keeps it whole.

R2S's reaction rates now come from each region's flux in CCFE-709's groups, the cross
sections collapsed with it (`reaction_rate_mode="flux"`): step 5's "direct" tallies every
chain nuclide's reactions in every region, past 100 GB (and many hours of transport) at
FNG-ITER's 30,000 regions. OpenMC 0.15.3's flux mode collapses each region in a session
of its own, reloading the library each time (days); the collapse is linear in the flux,
so `openmc_job.fast_collapse` finds each (nuclide, reaction)'s rate for a unit flux in
each group once, by the same `collapse_rate`, and every region's is a dot product with
its spectrum. The step's benchmarks are unchanged to the digits printed.

| Benchmark (`tests/integration/test_openmc_irradiation_options.py`) | Reference | Measured |
| --- | --- | --- |
| Three dilute Fe-56 spheres, a tabulated 14.0–14.2 MeV source in a 0.8 rad cone, the chain cut 2 deep: activity of the two in it | n σ̄ (S/Ω) ∫dV/r² each | −0.13 %, −0.12 % an hour on; the one behind the cone 0 |
| H*(10) an hour on, one of them removed, the mesh round the spheres alone | the other's A Σ y h10(E) ⟨1/(4πd²)⟩ | −0.84 % (by error), spread 8.1 % |

FNG-ITER campaign 1 (`tests/integration/test_openmc_fng_iter.py`, run with
`PUZZLE_FNG_DATA` set, about two and a half hours): their 301 CSG cells as STEP solids (summing to
the block's volume exactly), the tabulated source, the 65 cells about the cavity
activated on 2 cm voxels (35,718 regions) with ENDF/B-VIII.0 and its chain cut four deep
(606 of 3,820 nuclides), the steel insert removed, H*(10) in the counter:

| Cooling | 1 d | 7 d | 15 d | 30 d | 60 d |
| --- | --- | --- | --- | --- | --- |
| Puzzle, Sv/h | 2.302e-6 | 7.638e-7 | 5.717e-7 | 4.840e-7 | 3.780e-7 |
| C/E (measured) | 0.936 | 1.093 | 1.155 | 1.164 | 1.196 |
| Peterson et al.'s C/E | 0.878 | 1.162 | 1.323 | 1.308 | 1.171 |
| Puzzle / Peterson | 1.066 | 0.941 | 0.873 | 0.890 | 1.022 |

The Ni-58(n,p) foils: 0.907 ± 0.036 of the measured on average (theirs 0.946, the same
library; 6–14 % each at 10⁷ neutrons).

Campaign 2 (the same test file, about seven hours) reuses all of it with its own history
(five pulses over two days, their `r2s.py`'s neutrons per pulse) and detector (the NE105
scintillator, a 46 mm cylinder, 76.17 cm³ meshed of 76.45), H*(10) at 19 times from 1.2 h
to 20 d:

| Cooling | 1.2 h | 3.2 h | 6.8 h | 12.7 h | 25.2 h | 2.5 d | 8.2 d | 19.8 d |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C/E (measured) | 0.732 | 0.784 | 0.811 | 0.822 | 0.828 | 0.878 | 0.937 | 0.886 |
| UKAEA's OpenMC C/E | 0.717 | 0.769 | 0.799 | 0.826 | 0.848 | 0.899 | 0.997 | 0.954 |
| Puzzle / UKAEA | 1.021 | 1.020 | 1.015 | 0.995 | 0.976 | 0.977 | 0.940 | 0.929 |

(eight of the 19; all 19: C/E 0.73–0.94, mean 0.838; Puzzle / UKAEA 0.92–1.03, mean
0.980, the same drift from slightly above to below a cell-based R2S with cooling as
campaign 1 against Peterson's). UKAEA-CCFE-PR(19)76's Table 1 lists these pulses at 2/3
of `r2s.py`'s rates; at those Puzzle's C/E would be 0.49–0.63, a third below every
published analysis including UKAEA's own OpenMC, so the table's rates and their
calculation can't both hold, and the test uses `r2s.py`'s (and prints both).

The 19 decay-photon runs exposed a leak in OpenMC 0.15.3's R2S: in one process each
cooling time keeps about 5.6 GB at 35,750 regions, and the run died of memory at the
14th. `openmc_job.py` now runs the neutron and activation steps in the job's process
(`photon_time_indices=[]`), then the photon transport in batches of four cooling times,
each a fresh `openmc_job.py --photons=…` process that reloads the R2S results
(`R2SManager.load_results`) and the photon mesh's material volumes from the first batch;
the step 5 benchmarks give the same numbers to the digits printed.

## Step 6 results (2026-12-10)

**Route A first: what a reactor needs.** Three things went into route A, each general:

- **`reflective_boundary`** is written: DAGMC's `boundary:Reflecting` group from the
  selection's faces (`mesh/dagmc.py` matches the mesher's faces to the facets' surfaces by
  centre and area; `dagmc_h5m_job.py --reflecting`). OpenMC 0.15.3 loses particles at a
  reflecting DAGMC surface when the DAGMC universe sits inside the bounding box's cell
  (`bounded_universe`), so a mirrored model is the DAGMC universe as the root, and the
  mirror must cover every outer face (partial mirrors are refused; a vacuum face beside a
  mirror would need the nested universe).
- **`transport_temperature`** on a body (K): the materials' `temperature`, OpenMC's
  `temperature = {"method": "interpolation"}` between the library's temperatures (250 to
  2500 K), 294 K where none is given.
- **`Composition.thermal_scattering`**: S(α,β) tables by OpenMC's names
  (`add_s_alpha_beta`); an empty list leaves a material's hash as it was.

Mosteller's Doppler-defect benchmark (LA-UR-07-1000 Appendix A: a 3.1 % UO2 pin cell in
borated water at 600 K, every face a mirror; `tests/integration/test_openmc_doppler.py`,
100,000 × 100 active batches each, about an hour), on ENDF/B-VII.1, against MCNP6.2 on
the same library (Brown, LA-UR-19-24824 Table 1):

| | Puzzle (OpenMC 0.15.3) | MCNP6.2 | Difference |
| --- | --- | --- | --- |
| k, hot zero power (fuel 600 K) | 1.17718 ± 29 pcm | 1.17705 ± 9 pcm | +13 pcm |
| k, hot full power (fuel 900 K) | 1.16747 ± 26 pcm | 1.16759 ± 9 pcm | −12 pcm |
| Fuel temperature coefficient | −2.355 ± 0.094 pcm/K | −2.29 ± 0.03 pcm/K | 0.7σ |

**Cardinal: a solver of its own** (decision 8 amended). `cardinal` subclasses the
`openmc` adapter: OpenMC is the main application (`OpenMCCellAverageProblem` on route A's
tally mesh, `scaling = 100`, every block's temperature coupled, `cell_level` 1, or 0 when
mirrors make the DAGMC universe the root, `initial_properties = xml`), its model the XML
that route A's own `openmc_job.py --xml` writes in Cardinal's image at the run's start
(the `.h5m` built beforehand in OpenMC's image: Cardinal's Python has no pymoab), the
heating a `MeshTally` (`heating`, or `heating_local` without photons) normalised to the
step's `power` (eigenvalue, required) or the sources' strength. The heat is
`moose.inputfile`'s own input, untouched, as a `FullSolveMultiApp` at each time step's end,
its command line adding the `heat_source` variable, a `CoupledForce` on the temperature
and its integral, which the transfer conserves (`MultiAppGeneralFieldShapeEvaluationTransfer`
both ways). Each time step is a pass. With `solid_mechanics` and `thermal_expansion` the
sub-application is MOOSE's thermo-mechanical input: the structure solved with the heat
each pass. Settings: OpenMC's, `iterations` (4), `relaxation` (1; constant relaxation
below), `temperature_feedback` (off: one pass, one way). Results: MOOSE's fields, the last
pass's `nuclear_heating` and its relative error on Puzzle's elements (matched by centroid:
Cardinal renumbers), `k_eff` and its standard deviation, and `cardinal.json`'s pass-by-pass
totals. The skinner wasn't needed: each body is one DAGMC cell at its mean temperature,
which is what a lumped fuel temperature is; a body hot on one side and cold on the other
needs the skinner or a finer body split (not done).

| Benchmark (`tests/integration/test_cardinal.py`) | Reference | Measured |
| --- | --- | --- |
| Step 3's shield slab, one way (feedback off): far face's mean temperature | T0 + ∫q x dV/(kA), q as Cardinal tallied it | 7.0525 K against 7.0525 K (+0.00 %), 70 s |
| The same, feedback on, two passes | the one-way run's statistics | 494.2 W at 294 K, then 496.0 W at the solved 297.6 K; far face +0.00 % |
| The same with the structure (thermal expansion), cold face and two faces on rollers: far face's mean displacement | α ∫(T − T0) dV / A | 2.7001 µm against 2.7001 µm (+5e-15), 122 s |
| Mosteller's pin cell at 26 W (10 cm tall), feedback on, three passes of 40k × 60: k at the temperatures Cardinal solved | route A (OpenMC alone) with every body at Cardinal's cell temperature | 1.16768 ± 80 pcm against 1.16800 ± 31 pcm (−32 pcm); fuel 909.6 K, gap 683.9 K, clad 606.7 K, water 602.4 K |
| The same: fuel temperature coefficient from pass 1 (all at 600 K) to the last | Mosteller's MCNP6.2, −2.29 pcm/K | −2.273 ± 0.201 pcm/K over the fuel's 310 K rise; pass 1's k 1.17789 against route A's 1.17735 at 600 K; 2 h 36 min |

Cardinal first ran DAGMC without Double-Down (Embree): 1,250–1,325 particles a second
(active) on four threads, a fifth of route A's CSG speed on the same pin, 31 minutes a
pass, and the pin test took 2 h 36 min. With Double-Down built into Puzzle's image
(2026-12-12, the same results to every digit printed, as the seed is the same):
5,756–6,592 particles a second, 6–8 minutes a pass, Cardinal now as fast as route A on
this pin; the whole file, its four tests, takes 1 h 41 min, most of it route A's two
reference pins.

Not in this step: a vertex selection in a MOOSE input (Puzzle's mesh export writes no
point elements, so MOOSE gets an empty node set; the slab's supports are rollers on faces
instead); the skinner; density feedback (no fluid density as a function of temperature).

## Where it stands (2026-12-11)

Each step of decision 11, what it claims and where it is checked:

| Step | Built | Checked against |
| --- | --- | --- |
| 0 | Cardinal's image, OpenMC's DAGMC image and conda-forge's build, the five libraries, B-rep to DAGMC to Puzzle's tally mesh | measurements, "Step 0 results" |
| 1 | nuclear data installed and listed per user, compositions, the `openmc` environment and both images | unit tests; the Nuclear data panel |
| 2 | route A, fixed source and eigenvalue | the uncollided flux's closed form; Godiva on ENDF/B-VII.1 and VIII.0 |
| 3 | nuclear heating into heat and structure by transfer | a slab's closed forms; CalculiX against Code_Aster |
| 4 | the plasma source, TBR, dpa and gas, IRDFF-II, FENDL against TENDL | published TBR; foils; the libraries side by side |
| 5 | irradiation histories, activation, shutdown dose (R2S) | closed forms (Mn-56, Fe-56 spheres); FNG-ITER campaigns 1 and 2, measured |
| 6 | mirrors, temperatures, S(α,β) on route A; Cardinal with heat and structure | Mosteller's Doppler pin (MCNP6.2); the slab's closed forms through Cardinal; the pin with feedback |

The integration tests are `tests/integration/test_openmc*.py` and `test_cardinal.py`
(run with Docker and the libraries; FNG-ITER also with `PUZZLE_FNG_DATA`), and the
verification page, Radiation transport, lists each with its tolerance.

Found while building and left for later, each its own piece of work:

- ~~**Double-Down in Cardinal's image**~~: built 2026-12-12 (MOAB's `MOAB_LIBRARIES` split
  into arguments for CMake 3.28); Cardinal's DAGMC about 5× faster, as fast as route A
  on the hot pin (step 6).
- **Vertex selections in MOOSE's inputs**: the mesh export writes element blocks only, so
  a point support is an empty node set (shared with ADR 0111's MOOSE work).
- **`PUZZLE_CARDINAL_PATH`**: a user's own Cardinal build isn't wired; Puzzle's image only.
- **The skinner**: a body's temperature in Cardinal is its mean; a body hot on one side
  needs the skinner or a finer split.
- **OpenMC 0.16**: the photon-without-relaxation crash is fixed there; route A's 0.15.3
  works round it, and its R2S photon loop leaks (worked round by batches, step 5's
  campaign 2).

## Decision

### 1. Two routes, one physics

A new physics, **`radiation_transport`**, in `model/catalog.py`, solved two ways:

| Route | Adapter | What it is for |
| --- | --- | --- |
| A | `openmc` | Transport alone: heating, flux, fluence, damage, gas, tritium, dose; one way into heat and structure through transfers |
| B | `moose` on Cardinal | Transport and heat (then structure) solved together with temperature and density fed back, when that feedback changes the answer |

Route A covers most containment work (shields, vessels, magnets, where temperature barely
moves the cross sections). Route B is for fission fuel and hot structures where it does.
Cardinal's image is built first (decision 8, step 0), since it is the longest lead item
and its contents decide route B's reach.

Both are separate programs, neither linked nor modified, so Puzzle's GPL-3.0-or-later is
unaffected; `puzzle.licences` names OpenMC (MIT), Cardinal (LGPL-2.1),
openmc-plasma-source (MIT), DAGMC and MOAB, and each nuclear data library with its terms.

### 2. Nuclear data as a resource

Nuclear data is several gigabytes per library and belongs to the user's machine, not a
project:

- **Libraries** live under `<user data dir>/nuclear-data/<library>-<release>/` with their
  `cross_sections.xml`, made by `puzzle nuclear-data install fendl-3.2c | tendl-2025 |
  endf-b-vii.1 | endf-b-viii.0 | irdff-ii` (downloads a ready HDF5 library where one
  exists, ENDF/B-VII.1 and VIII.0; otherwise runs `openmc_data`'s scripts, FENDL and
  TENDL through NJOY, in OpenMC's environment or container; resumable; checksums kept),
  and listed by `puzzle nuclear-data list`. Settings > Solvers gets a Nuclear data row
  (installed, size, where, Install…, Remove).

  **(step 0)** The IAEA's site answers scripts with a Cloudflare browser check, so FENDL and
  IRDFF-II cannot be downloaded by Puzzle (nor by `openmc_data`'s `generate_fendl.py`, which
  fetches from it). For these two, `install` takes the files the user downloaded:
  `puzzle nuclear-data install fendl-3.2c --from <neutron-endf.zip> <atom-endf.zip>` and
  `install irdff-ii --from <IRDFF-II_ENDF.zip>`; Settings > Nuclear data opens the IAEA page,
  names the files to fetch (FENDL: the ENDF column's Neutron and Photo-atomic zips only;
  IRDFF-II: "dosimetry cross sections in pointwise ENDF-6 format") and accepts them by drop
  or picker. The zips' checksums are recorded; the library's checksum in the run key is of
  the processed HDF5. ENDF/B-VII.1, ENDF/B-VIII.0 and TENDL download by script as planned.
- **A study names its library**, never a path: `Study.nuclear_data = {"library":
  "fendl-3.2c", "fill": "tendl-2025"}`. `fill` supplies only nuclides the primary lacks;
  every nuclide used, and from which library, is written to the run's record. The
  library's name, release and checksum are part of the run key, so changing library makes
  results stale (ADR 0033).

  **(step 0)** The whole TENDL-2025 library is 3.52 GB of ENDF and, at NJOY's measured 241
  s per nuclide at six temperatures (FENDL's mean), some 13 h on 14 cores; so a fill
  library is processed **per nuclide, when a study first needs it**, from TENDL's
  per-nuclide files
  (`tendl_2025/neutron_files/<El>/<El><AAA>/lib/endf/n-<El><AAA>.tendl`), kept in the
  library's folder and listed by `puzzle nuclear-data list`. `install tendl-2025 --all`
  remains for those who want it, with its time stated before it starts.
- **Defaults by use**: a fusion study (a D-T or D-D source) FENDL-3.2c with TENDL-2025
  fill; a fission study (an eigenvalue step, or fissile material) ENDF/B-VII.1. Mixing a
  fission study's primary library with a fill is refused unless asked for, since
  criticality benchmarks are library-specific.
- **Libraries side by side**: a study's library may be a list, run as choices the way a
  study's materials are (ADR 0018): the same model on ENDF/B-VII.1 and ENDF/B-VIII.0 (or
  FENDL-3.2c and TENDL-2025), each its own run, compared in one table and as difference
  fields with the combined statistical uncertainty, so a difference is called significant
  only beyond it.
- **Temperatures**: libraries are processed at a set of temperatures (ENDF/B-VII.1's
  HDF5 at 250–2500 K); a study's material temperatures outside the processed set are
  refused, or interpolated if the library allows, said in the run's messages.

  **(step 0)** Both ENDF/B HDF5 downloads carry 250, 294, 600, 900, 1200 and 2500 K. The
  OpenMC image's baked-in NNDC library has 294 K only and is never used. IRDFF-II is at
  293.6 K only (fine for threshold reactions; capture reactions in hot fields are flagged).
  FENDL ships no atomic relaxation data, and photon libraries built without it crash OpenMC
  in photon transport (a segfault in the first batch, no message); its photo-atomic files are
  ENDF/B-VIII.0's, so they are processed with ENDF/B-VIII.0's atomic-relaxation sub-library
  (NNDC, 2.9 MB, by script), which `install fendl-3.2c` fetches. Elements are expanded
  against the library in use (VII.1 has natural carbon, FENDL C-12 and C-13).
  ENDF/B-VIII.0's download has no windowed-multipole data, VII.1's has.
- **Depletion chains** go with their library: `chain_endfb71_pwr.xml` / `_sfr.xml` and
  `chain_endf_b8.0_pwr.xml` / `_sfr.xml` for fission, `chain_tendl_2025_endf80_fns.xml`
  for fusion activation.
- **IRDFF-II is not transported.** Its cross sections are response functions: a
  `dosimetry_reaction` tally (a reaction such as `Ni-58(n,p)Co-58`, from a list read from
  the library) is the flux tallied with an energy-function filter built from IRDFF-II's
  cross section, giving reaction rates per atom and activities after an irradiation
  history. **(step 0)** Both confirmed: Ni-58(n,p) through the filter matches a direct
  fold to 0.01 % and IRDFF-II's own Cf-252 value within its uncertainty. Two workarounds
  are kept in `post/dosimetry.py`: IRDFF-II's file is not valid UTF-8 (one Windows-1252
  byte in a comment), so it is read from a copy with non-ASCII bytes replaced one for one;
  and OpenMC's `EnergyFunctionFilter` crashes, without a message, on a table that repeats
  an energy (ENDF steps do; Ni-58(n,p) has 7), so the second point of each repeated pair
  is moved up by one part in 10⁹, keeping the step. The crash, still present in 0.16.0, is
  reported to OpenMC (issue drafted 2026-12-06). The reaction list covers MF3 and MF10
  (reactions to a product state). The fold-it-ourselves fallback is not needed.
- **Terms (step 0).** FENDL-3.2c and IRDFF-II come under the IAEA website's terms of use
  (FENDL's repository says so; text kept with the installed library): download, copying
  and use in research and in commercial and non-commercial products are allowed with the
  IAEA acknowledged as the source and no endorsement implied; data in IAEA databases is
  "provided free of charge for educational and informational use"; third-party data in
  them is the user's concern; anything beyond the terms needs a signed waiver.
  Redistribution is not clearly granted, so **Puzzle never redistributes IAEA libraries**:
  not in images, installers or public caches; CI fetches like a user or uses a private
  cache; a published processed FENDL waits for the NDS's signed word. TENDL is CC-BY-4.0
  (attribution). `puzzle.licences`, each run's record and the Settings row name the
  library, release and source ("IAEA Nuclear Data Section"), cite IRDFF-II's reference
  (Trkov et al., Nucl. Data Sheets 163 (2020) 1–108), and show the as-is disclaimer;
  nothing says or implies IAEA endorsement.

### 3. Materials: compositions

`registry.py` gains a composition: by element or nuclide, in atom or weight fractions,
with density (already a property) and, for fuels, enrichment. `needs_for` makes it
required for `radiation_transport`; the material builder gets a Composition tab.
The generic library (`generic.toml`) gets compositions for its steels (with impurities that
matter for activation: Co, Nb, Ta, Ag in fusion-grade steels, stated as such), copper,
tungsten, beryllium, lithium-lead, FLiBe, water, concrete (ordinary, magnetite,
borated), boron carbide, UO₂ at stated enrichments, and the fusion structural grades
(EUROFER97, SS316L(N)-IG) where published compositions exist. A material without a
composition is refused with the material named.

### 4. Geometry: Puzzle's parts become DAGMC, the tally mesh is Puzzle's mesh

- **Transport geometry**: each part's B-rep is surface-meshed through Gmsh's OCC kernel
  after fragmenting (shared faces once), tagged by part and material, written as a DAGMC
  `.h5m` (`mesh/dagmc.py`; MOAB through `pymoab` in OpenMC's environment), and checked
  watertight before a run (a leaking model is refused, the faces named). The facet
  tolerance is a mesh setting, with the volume lost or gained reported against the B-rep.
  Units: Puzzle stores metres, OpenMC works in centimetres; the conversion is made in the
  writer and the reader alone.

  **(step 0)** Facets are oriented by geometry, not by Gmsh's boundary signs (three of the
  test box's six faces came out inward with them): a point just off each face's first
  triangle along its normal must lie outside the volume.
- **Surroundings**: a graveyard (vacuum boundary) is added round the model; the space
  between parts is a named void or filled with a chosen material (air, vacuum, water).
- **Tally mesh**: Puzzle's own volume mesh, tetrahedra, as an unstructured mesh tally
  (libMesh reading Puzzle's own Exodus II file: step 0 proved it, elements in the file's
  order and volumes equal to 5e−15; collision estimator only, as libMesh tallies
  require), so results land on the elements every other study uses. A regular Cartesian
  mesh tally is offered too for quick looks and plots.

  **(step 0)** conda-forge's OpenMC has no libMesh on any platform, so in the native
  environment the tally mesh goes through MOAB: conda-forge's MOAB has no NetCDF (it
  can't read Exodus) and no pymoab, but reads legacy VTK, so Puzzle writes its tet mesh as
  VTK (or MOAB's HDF5 layout directly) and tallies with
  `UnstructuredMesh(library="moab", length_multiplier=100)`; proved on the block
  (2,017.9 W against libMesh's 2,018.9 W). The DAGMC writer likewise doesn't rely on
  pymoab natively. The official image keeps the libMesh route.
- Constructive solid geometry is not exposed in the model (Puzzle is CAD-based); lattices
  from Clay (ADR 0100) are DAGMC like any other geometry.

### 5. Physics, features, steps

- **Features** (`catalog.py`, so the add menus follow):
  - sources: `point_source`, `volume_source` (on a body), `surface_source` (on faces);
    energy by a spectrum (monoenergetic, Watt fission, Maxwell, a table, a fusion
    spectrum: D-T 14.1 MeV or D-D 2.45 MeV with a plasma temperature), strength in
    particles per second;
  - `plasma_source`: a tokamak plasma through **openmc-plasma-source** (MIT), pinned in
    OpenMC's environment and image; the feature's values are the package's parameters
    (major and minor radius, elongation, triangularity, Shafranov shift, ion density and
    temperature profiles and their pedestal values, fuel, angular extent), in Puzzle's
    units and converted by the writer; its ring and point sources too; the source drawn
    in the view from the same parameters; refused with the package missing;

    **(step 0)** The official image does not carry it (nor pymoab's Python module); Puzzle's
    thin layer adds openmc-plasma-source 0.9.1 and installs MOAB's built pymoab. Its source
    was checked against its parameters: births inside the plasma, volume within 3 % of the
    elliptic torus, the neutron rate consistent with the fusion power reported.
  - boundaries: `vacuum_boundary` (the default for outer faces), `reflective_boundary`,
    `periodic_boundary` (sector models; the angle given, matching a plasma source's
    angular extent);
  - `tally_region` (a body selection results are wanted on, when not the whole model).
- **Steps**, mapped onto existing kinds where they fit:
  - `stationary` with `mode = fixed_source` → OpenMC fixed source (fusion; shields with a
    known source);
  - `modal` is not reused; a new step kind **`eigenvalue`** → OpenMC k-eigenvalue
    (settings: batches, inactive batches, particles; normalised by a `power` setting);
  - **`irradiation`**: a history (power or source strength against time: full-power
    years, pulses and dwells) on which fluence, dpa, gas, activation and shutdown dose
    are integrated; with depletion on, OpenMC's depletion operators run it;
  - **`shutdown_dose`**: after an irradiation, decay times; photon sources from the
    activated materials (OpenMC's decay sources), then a photon transport to dose.
- **Settings shared** through `settings_schema()`: particles, batches, inactive batches,
  seed, photon transport on or off, survival biasing, weight windows (from a previous
  run's flux, FW-CADIS through the random-ray solver where step 0 shows it usable),
  triggers (relative error targets); pass-through by OpenMC setting name (`openmc/expert.py`,
  placed or refused, never dropped).

### 6. Results, with their statistics

Fields on Puzzle's mesh (element values, `location="element"`), each with a companion
relative error (`<name>_rel_error`), and global values with their standard deviation:

| Result | Unit | From |
| --- | --- | --- |
| `nuclear_heating` (neutron, photon, total) | W/m³ | `heating` / `heating-local` × source rate (or power normalisation) |
| `neutron_flux`, `photon_flux`; `fast_flux` (> 0.1 MeV and > 1 MeV) | 1/(m²·s) | flux with energy filters |
| `fast_fluence` | 1/m² | flux integrated over the irradiation |
| `dpa_rate`, `dpa` | 1/s, dimensionless | `damage-energy` with the NRT model and each material's displacement threshold (a material property, with literature defaults: Fe 40 eV, W 90 eV, Cu 30 eV, stated as defaults) |
| `helium_production`, `hydrogen_production` | appm (over the irradiation) | (n,Xα), (n,Xp) reaction rates |
| `tritium_production`; `tritium_breeding_ratio` (global) | 1/(m³·s); dimensionless | `H3-production` |
| `absorbed_dose` (e.g. magnet insulation), `dose_rate` (biological, after shutdown) | Gy, Sv/h | heating per mass; flux-to-dose coefficients |
| `activity`, `decay_heat` | Bq/m³, W/m³ | depletion and decay |
| `dosimetry_reaction` | reactions/s per atom; Bq | IRDFF-II responses (decision 2) |
| `k_eff`, `beta_eff`, `generation_time` (global) | dimensionless, s | eigenvalue step |

- Heating normalisation: fixed source by the source strength, eigenvalue by the `power`
  setting through the total heating (as Cardinal does); the integral is checked against
  the source energy or the power and reported.

  **(step 0)** With photon transport on, photons give their energy to electrons and
  positrons, which deposit it: a heating tally filtered to neutrons and photons missed two
  thirds of it in the steel block (photons scored 8 eV per source neutron of 126,010). Total
  heating is tallied without a particle filter (or with all four), and the per-particle
  split, when shown, includes electrons and positrons.
- **Statistics are part of the result**: a field's relative error is shown beside it
  (probes, the range in Properties, ADR 0032); the Advisor (ADR 0040) flags elements in a
  selection whose relative error is above 10 % and suggests more particles or weight
  windows; convergence studies (ADR 0066) gain "particles" as a level besides mesh size.

  **(step 0)** On the block's 10 mm tets, 2e6 histories left 4,742 of 4,950 elements above 10 %
  (median 19 %) while the whole-block total was at 0.4 %. The Advisor's 10 % flag would fire
  nearly everywhere on fine meshes; it therefore reports what fraction of the selection is
  over, and the particles (or the weight windows) needed, from the run's own error scaling,
  rather than flagging element by element.
- Fluence, dpa, gas, activation and dose follow from the irradiation history; their
  storage is a step per time point (value = time), as transient results are.

### 7. Into heat and structure: transfers (route A)

- `nuclear_heating` → `heat_generation` on a thermal study's bodies, total kept, as
  `transfer.heat_from_losses` does for eddy-current losses (`transfer.heat_from_nuclear`);
  the thermal study then runs on any of the five thermal solvers, and its temperature
  goes on to a structural study through the existing temperature transfer, to stress,
  fatigue (ADR 0026) and the design checks.
- The transfer carries the heating's relative error as a field, and the Advisor says
  where the heat source is too noisy to trust a thermal gradient.
- Damage results (fluence, dpa, helium) are not loads; they are read by result tools and
  operators (ADR 0062) against limits a user sets (a dpa limit per material, a fluence
  limit for a magnet insulator), as verdicts.

### 8. Cardinal: the same model, solved together (route B)

- A component carrying `radiation_transport` and `heat_transfer` with a new coupling,
  **`neutronics_feedback`** (in `Component.couplings`, ADR 0111's Couplings form and
  wires), is written as **one Cardinal input**: MOOSE heat conduction as the main
  application from the `moose` adapter's existing writer (`inputfile.py`), OpenMC as a
  sub-application with `OpenMCCellAverageProblem`, a `MeshTally` on Puzzle's mesh for the
  heat source, temperature (and density, where a fluid's density is given as a function
  of temperature) fed back per cell, the DAGMC model from decision 4 with the skinner
  when temperatures span more than one processed temperature, relaxation and triggers as
  settings. Solid mechanics joins in the main application where Cardinal's build has the
  module (step 0), so heat, stress and transport converge together.
- This **amends ADR 0111 section 8**, which left out MultiApps and custom MOOSE
  applications: Cardinal is the one custom MOOSE application taken on, and MultiApps are
  written for it only.
- **Runtime: Puzzle builds Cardinal's image, starting now** (the maintainer, 2026-12-05):
  `containers/cardinal`, from Cardinal v0.1 with OpenMC and DAGMC on and NekRS off, and
  openmc-plasma-source pinned as in route A's image; built locally in step 0 and then by
  `solvers.yml`, cached by its folder's hash; published to a registry later, on the
  maintainer's word, with Palace's and MOOSE's; on Windows Puzzle's WSL machine;
  `PUZZLE_CARDINAL_PATH` stays for a user's own build. Its MOOSE is Cardinal's submodule,
  not the `idaholab/moose` image: a single-physics heat shoot-out between the two keeps
  them honest.

  **(step 0)** Built here (figures in "Step 0 results"); the Dockerfile needed
  `libtirpc-dev` (libMesh's XDR on Ubuntu 24.04), the `contrib/nuclear_data` submodule
  (Cardinal's make stops without it when OpenMC is on) and
  `CPLUS_INCLUDE_PATH=/usr/include/eigen3` (MOAB's installed headers include Eigen, which
  DAGMC isn't given). **One OpenMC version for both routes is not what Cardinal v0.1
  allows**: it builds its own submodule (commit 66359e5), the official image is 0.15.3.
  Route A's image therefore stays the official one by digest, the two versions are
  recorded in every run, and route B's verification includes route A's case on the same
  model (step 0's block: 0.44 % apart, ≈1σ). The image's version line is fixed to name
  OpenMC's version (tags fetched, or `SETUPTOOLS_SCM_PRETEND_VERSION`), not "0.0.0".
  Before publishing: a multi-stage build keeping only what runs (14.6 GB now), and
  ~~Double-Down with Embree~~ (built 2026-12-12: about 5× on the hot pin, step 6).
- **What the writer does (step 0)**, from the steel block run from Puzzle's files:
  - `scaling = 100` on `OpenMCCellAverageProblem`: Puzzle's metre mesh is used as is, the
    heat source comes out in W/m³, the MOOSE solve stays SI.
  - `allow_renumbering = true` (replicated mesh), results mapped back to Puzzle's ids by
    centroid: Puzzle numbers boundary triangles before tetrahedra (tets 249–5198 in the
    block), and Cardinal's `MeshTally` on the [Mesh] pairs bins with elements by index from
    0, failing with a misleading "units" message otherwise.
  - Exterior sidesets generated (`SideSetsAroundSubdomainGenerator`) where boundary
    conditions need faces Puzzle's Exodus file doesn't name (it writes named face groups
    only).
  - `cell_level` set from where the DAGMC universe sits (1 inside the graveyard box).
  - `.i` files written with LF line endings: MOOSE refuses CRLF.
  - A wall-clock timeout on every run: after an error Cardinal can hang in
    `malloc(): corrupted top size` instead of exiting.
  - The energy check reads the convective boundary integral (exact in the block), not
    k∇T·n from linear elements (9 % low on the block's 10 mm tets).
- ~~The `moose` adapter picks `cardinal-opt` for a study with `neutronics_feedback` and
  the stock image otherwise; Capabilities are claimed per executable.~~ **Amended in step
  6**: Cardinal is a solver of its own, `cardinal` (an `OpenMCAdapter` subclass), and
  OpenMC is the main application, not a sub-application: the tally mesh, the DAGMC
  model and the normalisation are route A's, written by route A's own code, and MOOSE's
  heat (and structure) input is `moose.inputfile`'s, unchanged, run as a
  `FullSolveMultiApp` with the heating added on its command line. Capabilities are
  claimed by the `cardinal` adapter alone; the `moose` adapter never runs `cardinal-opt`.
- NekRS (fluid flow in Cardinal) is not part of this ADR.

### 9. Runtimes for OpenMC (route A)

- Linux and macOS: a pixi environment `openmc` from conda-forge (with DAGMC if the
  conda-forge build carries it, else the container), as the other native solvers, with
  openmc-plasma-source pinned in it.

  **(step 0)** conda-forge has OpenMC 0.16.0 for linux-64, osx-64 and osx-arm64, each in
  DAGMC builds (MOAB-linked) with nompi, MPICH and OpenMPI variants, and no libMesh build;
  none for Windows. The environment pins a `dagmc_*` build (installed in 9 s, 896 MB on
  linux-64). Route A natively is therefore 0.16.0, the image 0.15.3: both recorded per run.
- Windows, and anywhere the environment is missing: the official image with DAGMC,
  pinned by digest, in `jobs.runtime.PUBLISHED_IMAGES`, with a thin layer of Puzzle's
  adding openmc-plasma-source (and `openmc_data` for installing libraries) if the image
  lacks them; Puzzle's WSL machine without Docker.

  **(step 0)** The image by digest `7dc2e35019dd…` is OpenMC 0.15.3 with DAGMC and libMesh,
  8.38 GB; the 0.16.0 named in Context is not yet in an official image. Puzzle's layer adds
  openmc-plasma-source, pymoab (built, not installed, in the image) and `openmc_data`.
- Remote hosts and the job runner (ADR 0021, 0067): a native install or Apptainer;
  nuclear data is expected on the host at a configured path and checked by checksum
  before a run, never copied per run.
- Parallel runs: MPI ranks and OpenMP threads from Settings (ADR 0053); OpenMC copies the
  geometry on every rank, so memory per rank is estimated before a run and warned about.
- Long jobs started from Puzzle (library installs, image builds, Cardinal runs) are started
  outside the calling process's job object on Windows: in step 0, children of an agent
  session were cancelled when the session ended (a Cardinal build at 14 s, a download at
  0.5 of 3.4 GB). Downloads resume (`curl -C -`).
- Nothing is added to the installers.

### 10. Infrastructure every adapter brings

- `Capabilities` for `openmc` and for Cardinal; the written-or-refused matrix (ADR 0090
  package 5) covers the new features.
- Progress (ADR 0054): batches done, k and its uncertainty per batch, tally relative
  errors against their triggers, particles per second; Cardinal's Picard iterations and
  each one's change in heating and temperature; `solver_logs.classify` markers.
- Checks before a run: compositions present, the library installed and holding every
  nuclide (or filled), temperatures processed, DAGMC watertight, source inside the model,
  memory per rank.
- Element library (ADR 0082): a note that transport has no elements; the tally mesh is
  the mesh.
- Exports (ADR 0043): results to VTKHDF with their errors; the OpenMC model (XML and
  `.h5m`) exported for use outside Puzzle.
- Operators (ADR 0062, 0071): tallies as fields and series; recipes for TBR, peak dpa in
  a selection, the fluence at end of life, heating integrated per part, a library
  comparison's differences against their uncertainty.
- Agent (ADR 0057): skills `radiation-transport` (sources, libraries, tallies, statistics,
  normalisation, mistakes: forgetting photon heating, a source outside the model,
  tallies left on 1 % of particles) and `nuclear-data`; MCP tools `nuclear_data` (list,
  check a study's nuclides), `radiation_results` (k, TBR, peaks with their errors) in
  `agent/toolsets.py`; `analysis_new` learns "Fusion device: heating and damage in the
  structures" and "Fission: vessel fluence and heating"; an agent's installs of nuclear
  data count against its budget as downloads, at least `act_in_budget`.
- Help (ADR 0083): a guide (radiation transport for structures), theory notes (Monte
  Carlo statistics; heating, dpa and gas production; normalisation; nuclear data
  libraries and when to use which), the generated reference, a verification page each
  for OpenMC and Cardinal.
- CI: `solvers.yml` jobs `openmc` and `cardinal` (a small library subset cached for the
  benchmarks), failing when the solver is missing.
- GUI: Model → Physics → Radiation transport; sources and boundaries through
  `load_form.add_load` with symbols in the view (a point, the plasma's shape for the
  plasma source); the Composition tab in the material builder; Settings > Solvers rows for
  OpenMC, Cardinal and Nuclear data; results show a field and, on a toggle, its relative
  error; a Radiation results panel (k, TBR, peaks per part with errors, a spectrum plot
  at a probe, library comparisons side by side).

### 11. Order of work, and what is claimed when

0. **Measure first**, the figures written into this record:
   - **Cardinal's image first**: build `containers/cardinal` here (time, size, the
     modules inside, solid mechanics or not, the OpenMC version it carries), run its
     tokamak or pincell tutorial, then one coupled case written from Puzzle's side;
   - OpenMC's DAGMC image (size, version, openmc-plasma-source present or not),
     conda-forge's build on Linux and macOS (DAGMC or not);
   - each library installed here (FENDL-3.2c, TENDL-2025, ENDF/B-VII.1, ENDF/B-VIII.0,
     IRDFF-II): size, time, temperatures; FENDL-3.2c and IRDFF-II's contents and terms
     read from the IAEA;
   - one steel block with a 14.1 MeV point source written from Puzzle's side: B-rep to
     DAGMC (watertight, volume error), heating tallied on Puzzle's tetrahedral mesh by
     libMesh or MOAB, read back by element, units and normalisation checked;
   - an openmc-plasma-source tokamak source sampled and its birth positions and energies
     checked against its parameters;
   - an IRDFF-II reaction rate (Ni-58(n,p)) through the energy-function filter.
   If a chain fails, this ADR is amended before anything else is built.

   Step 0's last items, closed 2026-12-06: conda-forge's OpenMC measured (decision 9; its
   tally route, decision 4); PETSc's build time, 677 s; the `EnergyFunctionFilter` crash
   drafted as an issue for OpenMC, and the photon-without-relaxation crash found fixed in
   0.16.0 (still present in route A's 0.15.3 image); the block through Cardinal at 1e7
   histories with Cardinal's standard deviations, agreeing with route A element by element
   ("Step 0 results"). Step 0 is complete.
1. Nuclear data install and listing; compositions; the `openmc` environment and image,
   Cardinal's image in `solvers.yml`; Settings rows; CI jobs.
2. Route A fixed source: the uncollided flux from a point source in a purely absorbing
   sphere (closed form), heating energy balance; then eigenvalue: Godiva (ICSBEP
   HEU-MET-FAST-001) k_eff on ENDF/B-VII.1 and ENDF/B-VIII.0 against its benchmark value
   within the stated uncertainty, the two libraries compared side by side.
3. Heating into heat and structure: a shield slab heated by a point source, its
   temperature and thermal stress through the transfers, the thermal chain on CalculiX
   and Code_Aster agreeing.
4. Fusion: the plasma source, TBR in a spherical lithium blanket against a published
   result, dpa and helium in a steel first wall, IRDFF-II reaction rates; FENDL-3.2c
   against TENDL-2025 on the same model, the differences reported.
5. Irradiation histories, activation and shutdown dose (depletion chains per library).
6. Cardinal: the one-way answer of step 3 recovered with feedback off, then a fuel pin
   whose temperature moves k (Doppler) against its published coefficient; heat, structure
   and transport together if the solid mechanics module is present.
Skills, guides and verification pages are completed with each step, not after.

### 12. Not in this ADR

NekRS and fluid flow in Cardinal; constructive solid geometry in the model; multigroup
deterministic solvers (FEMFFUSION, OpenMC's random ray as a solver of its own); charged
particles beyond what OpenMC transports; GPUs; ENDF/B-VIII.1, JEFF and JENDL (a library
entry each, later); irradiated material properties fed back to the structural model
(embrittlement shifts, swelling, creep); licensing-grade criticality safety. Each is a
later decision.

## Consequences

- Fission and fusion structures get their main loads and life limits in the tool that
  already does their thermal, structural and fatigue work, from the same CAD and mesh.
- A new kind of result: every transport field has an uncertainty, which probes, the
  Advisor, convergence studies and transfers must carry; a converged mesh is not a
  converged answer.
- Several gigabytes of nuclear data per library on each machine and remote host, kept
  out of projects and installers, and part of every run's key; five libraries asked for
  at the start.
- No shoot-out partner for continuous-energy transport; trust rests on closed forms,
  ICSBEP and published fusion benchmarks, and on library-against-library comparisons
  (ENDF/B-VII.1 against VIII.0, FENDL-3.2c against TENDL-2025), which become a feature.
- Two images Puzzle maintains beyond OpenMC's own (Cardinal now, as Palace and MOOSE's
  thin layer), a second MOOSE version to keep agreeing with the first, and OpenMC and
  openmc-plasma-source pinned alike in both routes.
- DAGMC conversion becomes a geometry check users meet: faceting tolerance and
  watertightness, reported before a run rather than as lost particles during it.
- Monte Carlo runs are long; the job runner, remote hosts and warm containers (ADR 0067,
  0021, 0072) matter more, and budgets for agents must count particle histories as
  solver time.
- **(step 0)** Two of the five libraries (FENDL-3.2c, IRDFF-II) can't be fetched by script:
  users download them in a browser and hand them to Puzzle, and Puzzle may not pass them on.
- **(step 0)** Images are large: OpenMC's 8.4 GB, Cardinal's 13.9 GB before trimming, plus
  5.8–12.7 GB per processed library.
- **(step 0)** Two OpenMC versions in use (route A 0.15.3, Cardinal's 66359e5), checked
  against each other on the same model rather than assumed equal.

## Alternatives considered

- **OpenMC only, no Cardinal**: covers most containment work through one-way transfers;
  rejected as the whole answer because fission fuel and hot structures need feedback,
  but it is route A.
- **Cardinal only**: one program for both, but an image Puzzle must build and keep, Linux
  only, and coupling overhead for problems that need none.
- **Coupling OpenMC to the existing thermal solvers by Picard iteration in Puzzle**
  (transfers back and forth): no new image, but Puzzle would reimplement Cardinal's
  mapping, relaxation and triggers; worth revisiting if Cardinal's build proves too
  costly.
- **FEMFFUSION** (deterministic diffusion/SPN, GPL-3.0 by its README with no LICENSE
  file, Linux only, homogenised multigroup constants supplied by the user): a reactor-core
  tool, not one for structures; a possible deterministic partner later, fed by OpenMC's
  multigroup cross sections.
- **MCNP, Serpent, Geant4**: MCNP and Serpent are under export or licence control that
  Puzzle cannot ship against; Geant4 is a toolkit needing a compiled application per
  problem.
- **Transport on Puzzle's tetrahedra directly** (no DAGMC): libMesh-based geometry is not
  OpenMC's tracking geometry; DAGMC is the supported CAD route.
- **A plasma source written by Puzzle**: openmc-plasma-source already does it under MIT
  and is maintained; writing our own would repeat it.
- **FENDL-3.2b as the fusion default**: comparability with earlier published work, but
  3.2c is the current release; 3.2b stays installable for comparisons.

## Answered (2026-12-05, maintainer)

1. **Fusion library**: FENDL-3.2c, the current release, is the default; TENDL-2025 fills
   what it lacks.
2. **Fission libraries**: both ENDF/B-VII.1 and ENDF/B-VIII.0, installable side by side;
   VII.1 the default; a study can run on both and compare them (decision 2).
3. **Cardinal**: Puzzle builds its image, starting now (decision 8, step 0 first);
   publishing waits for the maintainer's word.
4. **Plasma source**: openmc-plasma-source (decision 5).
5. **TENDL as a fill**: processed one nuclide at a time, when a study first needs it; the
   full library is an explicit install with its time stated (decision 2).
6. **The Advisor on noisy fields**: reports the fraction of a selection whose relative
   error is over 10 %, with the particles or weight windows needed, not element by element
   (decision 6).
7. **OpenMC versions**: start with two, the official image's for route A and Cardinal's own
   for route B, recorded in every run and checked against each other on the same model;
   building route A from Cardinal's OpenMC commit is the fallback if they drift (decision 8).
