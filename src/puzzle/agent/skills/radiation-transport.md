---
name: radiation-transport
description: OpenMC: neutron and photon transport on the CAD geometry; point and volume sources, fixed source or k-eigenvalue; heating and flux with their errors, k_eff (ADR 0112)
adr: 0112
---
Read this before a study that transports neutrons (and the photons they make): nuclear
heating in a shield or a fusion first wall, the flux through a structure, or whether an
assembly of fissile material is critical. The physics is `radiation_transport`, solved by
OpenMC (solver `openmc`). Read the nuclear-data skill too: every material needs a
composition and a density, and the study a library.

## What runs today

- **Fixed source** (a `stationary` step): `point_source` on a vertex or `volume_source`
  on a body. Values: `spectrum` (a number, by name in the GUI: 0 monoenergetic at `E`,
  1 D-T fusion and 2 D-D fusion broadened at the ion temperature `kT`, 3 Watt U-235
  fission, 4 Maxwell at `kT`), `E` (MeV), `kT` (keV), `strength` (particles per second;
  a volume source's for the whole body). The catalog's default is D-T at 1e18 n/s.
  Several sources share the histories by their strengths.
- **Plasma source** (`plasma_source`, on the void body holding the plasma): a tokamak
  plasma through openmc-plasma-source, about the global z axis. Values: `major_radius`,
  `minor_radius`, `pedestal_radius`, `shafranov_shift` (m), `elongation`,
  `triangularity`, `mode` (1 L, 2 H, 3 A), `fuel` (1 D-T 50:50, 2 D-D), ion densities
  at the centre, pedestal and separatrix (1/m³) with `ion_density_peaking`, ion
  temperatures there (keV) with `ion_temperature_peaking` and `ion_temperature_beta`,
  `start_angle` and `angle` (deg, 360 a whole torus). Its neutron rate comes from its
  profiles, not a strength; the run records its fusion power, rate and volume
  (`openmc.json` `plasma`). Puzzle refuses one whose last closed surface reaches
  outside its body. The catalog's defaults are EU-DEMO-sized.
- **Empty space**: assign the library's **Vacuum (void)** to a plasma chamber, a gap or a
  port. It is a void to OpenMC (no material, no data needed); heat and structure refuse
  it. A volume source can't go in a void (it is placed by its material): use a point or
  plasma source there.
- **k-eigenvalue** (an `eigenvalue` step): `power` (W) scales the heating and flux to
  that power; 0 leaves them per source neutron. No source is needed (fission starts it
  in the fissionable bodies); one given is the first guess.
- **Geometry**: OpenMC tracks on the bodies themselves, faceted (DAGMC): the run reports
  each body's faceted volume against the CAD's (`openmc.json`). Outer faces are vacuum:
  particles leaving never come back. `vacuum_boundary` says so on faces;
  `reflective_boundary` mirrors them (a lattice cell), and must then cover every outer
  face (partial mirrors are refused: OpenMC 0.15.3 loses particles at DAGMC mirrors
  inside a bounding cell, so the DAGMC model is the root). Every body needs a material.
- **Temperatures**: `transport_temperature` on a body (`T`, K) reads its cross sections
  at that temperature (interpolated between the library's 250, 294, 600, 900, 1200 and
  2500 K); 294 K otherwise. **Bound atoms**: `Composition.thermal_scattering`, a list of
  S(α,β) table names (`c_H_in_H2O`, `c_Graphite`, `c_H_in_ZrH`, ...), on the material;
  any water-moderated or graphite system needs it.
  A point source sits on a vertex, so on a face: Puzzle moves it a few micrometres into
  the body (DAGMC loses particles started on a surface); half its particles leave at
  once if it is on the outside.
- **Results**, on the tetrahedral mesh's elements: `nuclear_heating` (W/m³, all
  particles: photons give theirs to electrons and positrons), `neutron_flux` (1/(m²·s)),
  each with `<name>_rel_error` (standard deviation over mean; 1 where nothing scored);
  `k_eff` and `k_eff_std_dev` from an eigenvalue step. Where tritons are made (lithium):
  `tritium_production` (atoms/(m³·s)) per element with its relative error,
  `body_tritium_production` (atoms/s, global, a component per body, track length: right
  in a thin or dilute body where the element field scores almost nothing) with its
  relative error, and with a fixed source `tritium_breeding_ratio` (tritons per source
  neutron; a plasma's: per fusion neutron) ± `tritium_breeding_ratio_std_dev`. Radiation
  damage, per atom of the material there: `dpa_rate` (NRT displacements per atom per
  second, 0.8 T_dam/(2 E_d) from the damage energy), `helium_production` and
  `hydrogen_production` (appm/s), each with its relative error, and each body's average
  `body_dpa_rate`, `body_helium_production`, `body_hydrogen_production` (global, track
  length). The view also shows each per full-power year (365.25 days at full power). E_d
  is the material's `displacement_threshold` (eV), else its elements' (ASTM E521: Fe,
  Cr, Ni 40, W 90, Cu 30, Be and C 31); a material under 95 % covered gets no dpa (0).
  Per-atom element values divide by the straight-sided tet's volume: on a coarse curved
  mesh they read a little high (1.8 % on a 10 mm sphere at 2.5 mm); body averages
  don't. Only tetrahedra: a hexahedral mesh is refused.
- **Dosimetry** (activation foils): a `dosimetry_reaction` feature on a body, its
  `reaction` a number from IRDFF-II's list shipped with Puzzle (132 reactions; 69 is
  Ni-58(n,p); the feature's box names them all). Results, global, a component per
  reaction and body: `dosimetry_rate` (reactions per target atom per second, the body's
  average) with `dosimetry_rate_rel_error`, and `dosimetry_cross_section` (the
  flux-averaged σ, m²: ×1e28 for barns). The rate per target atom doesn't depend on the
  foil's material, but the body needs one (not a void): dilute it a millionfold to leave
  the field as it is. IRDFF-II must be installed (`puzzle nuclear-data install irdff-ii
  --from IRDFF-II_ENDF.zip`, a browser download); its checksum is in the run key.
- **Libraries compared**: run the study on each library (its `nuclear_data`), then
  `puzzle.post.library_compare.compare(fields_a, fields_b)` sets every global result with
  an error side by side; a difference counts only beyond 3x the combined uncertainty.
  `body_nuclear_heating` (W per body) is one of them.
- **TENDL-2025's Li-6 breeds nothing** (no Li-6(n,t) in its file): a run reading Li-6
  from TENDL is warned (`nuclear_data_gap`). Use FENDL-3.2c for breeders; TENDL only as
  a fill (the fusion default), which never replaces FENDL's Li-6.
- **Library**: `Study.nuclear_data` (`{"library": "fendl-3.2c", "fill": "tendl-2025"}`);
  unset, FENDL-3.2c with a fusion source, ENDF/B-VII.1 otherwise. Every element and
  nuclide is checked against it before the run (`nuclear_data_missing` names what is
  missing). Its checksum is in the run's key: reinstalling it makes the run stale.
- **Settings** (`solver_settings_set(study, solvers={"openmc": {...}})`): `particles`
  (per batch, default 100000), `batches` (20), `inactive` (eigenvalue only, 5; fewer than
  the batches), `seed`, `photon_transport` (true; false deposits photon energy where the
  photon is born: faster, wrong in thin or light parts), `facet_angle` (degrees, 1).

## Steps

1. Materials: `material_check` and `nuclear_data(library=..., material=...)` for each
   body's material: a composition, a density, every element in the library.
2. `submit` the physics `radiation_transport` with its sources on the component, a
   study with solver `openmc` and one step (`stationary` or `eigenvalue`), and the
   study's `nuclear_data` when the default isn't the right library.
3. `check_study`, then `submit(command={"command": "run_study", "study": "<name>"})`.
4. Read the result with its error: `result_stats` on `nuclear_heating` and
   `nuclear_heating_rel_error` over the selection you care about; `result_total` of
   `nuclear_heating` over a body is its power (W). For k, `k_eff` ± `k_eff_std_dev`.
   For a breeding blanket, `tritium_breeding_ratio` ± its standard deviation (above 1
   to sustain a D-T plant, with margin for losses and decay), and the bodies' shares
   from `body_tritium_production`. For a first wall, `body_dpa_rate` and the peak of
   `dpa_rate` (with its error) per full-power year, and helium in appm per year: steels'
   limits are counted in both.
5. Too noisy? Report what fraction of the selection is above 10 % relative error; the
   error falls as 1/sqrt(histories): four times the particles halves it.

## Irradiation, activation and shutdown dose

An `irradiation` step (fixed source only) runs OpenMC's R2S: the neutron transport, the
activation of every material on a regular voxel mesh under a history, then at each
cooling time the decay photons transported to a dose rate. Its settings, as text:
`history` (segments "<time> at <share of the sources' strength>", `;` between:
`"2 fpy at 1; 30 d at 0; 1 fpy at 0.8"`; units s, min, h, d, w, y/a/fpy), `cooling`
(times after shutdown, ascending: `"1 h, 1 d, 7 d, 1 y"`; 0 is shutdown itself),
`shutdown_dose` (true), `voxel` (the activation mesh's spacing, 0 for 20 across the
model: the activity is resolved per voxel and material, the dose per voxel), `dose`
(`"effective"`: ICRP-116, AP; `"ambient"`: H*(10), ICRP-74, what dose meters and most
benchmarks quote), `activated` (selections, by comma: the activation mesh spans their
box alone, everything in it activated; empty for the whole model: name the region that
matters on a large model, its voxels can then be fine), `removed` (selections taken out
at shutdown: activated, then void for the cooling, their decay photons gone: a port plug
pulled, an insert swapped for a detector) and `chain_depth` (the chain cut to what the
model's nuclides reach in that many reactions or decays; 0 the whole chain; 4 is plenty
for activation and much faster).
The depletion chain is the study's `nuclear_data.chain`, else by use: the TENDL-2025 FNS
chain beside FENDL (`puzzle nuclear-data install chain-tendl-2025-fns`), ENDF/B-VII.1's
otherwise (`chain-endf-b7.1-pwr`); its checksum is in the run key.

Results are a step per time point (value: seconds from the start): step 1 the usual
fields at full strength; then at each history segment's end and each cooling time the
accumulated `neutron_fluence` (1/m²), `dpa`, `helium` and `hydrogen` (appm), each
element's `activity` (Bq/m³) and `decay_heat` (W/m³) from its own material in its voxel,
`total_activity` (Bq) and `total_decay_heat` (W), and after shutdown `dose_rate` (Sv/h,
the `dose` chosen) with `dose_rate_rel_error`, in voids too (track length). With
`activated`, the per-element activation and dose cover the elements in its box alone.

A source can be tabulated in energy and angle (an accelerator's beam-target neutrons):
`spectrum` 5, `axis_x/y/z` the beam's direction, and the table an HDF5 file of
`energy_bins` (eV), `theta_bins` (radians from the axis) and `yields` (angles × energies)
named by the feature's `extensions: {"openmc": {"source_table": "<path>"}}` (relative to
the project's folder); its content is in the run key. Activation reads cross sections from the transport library only, collapsed with each
region's flux in CCFE-709's 709 groups: chain nuclides it lacks decay but aren't
transmuted further. The neutron transport runs twice
(once for the fields, once inside R2S).

## Into heat and structure

The heating heats a thermal study through a transfer, as eddy-current losses do: a
`Transfer` with `field: "nuclear_heating"`, `role: "load"` and `target_selection` the
body it heats (a heat study's component: OpenMC refuses a component that also has
heat transfer, so the heat and the transport are two components on one geometry; to
solve them together with the temperature fed back, use Cardinal, below). It
becomes a `heat_generation` there, the body's power kept exactly; the temperature then
goes on to a structural study through a temperature transfer, as from any thermal
study. Any of the thermal solvers takes it. The run says how noisy the heat is: the
body total's uncertainty and the share of its elements above 10 % relative error (a
warning past 5 % on the total or half the elements). Conduction smooths element noise,
so a temperature can be good while most elements are noisy; a temperature gradient
or a peak in a small region is what needs more particles.

## Solved together: Cardinal

Solver `cardinal`: one component with `radiation_transport` and `heat_transfer` and the
coupling `neutronics_feedback` (and `solid_mechanics` with `thermal_expansion` to solve
the structure with the heat). One step, `stationary` (a fixed source, scaled by its
strength) or `eigenvalue` (`power` in W required: the heating is scaled to it). OpenMC is
the main application on the tally mesh, MOOSE's heat (and structure) input the
sub-application; each pass the heating goes to the heat and each body's mean temperature
comes back as its cell's. Settings: OpenMC's plus `iterations` (passes, 4),
`relaxation` (1.0; below 1 damps oscillating passes), `temperature_feedback` (true; false:
one pass, one way). Results: MOOSE's fields (temperature; displacement and stress with
the structure), the last pass's `nuclear_heating` and its rel. error, `k_eff` and
`k_eff_std_dev`; `cardinal.json` `by_pass` has each pass's heating, hottest cell, worst
relative error and k. Its features are OpenMC's (no dosimetry) and MOOSE's heat and
structural boundary conditions; give the heat its own materials' conductivity (a gap
body needs a material for both: helium, not the vacuum).

## Benchmarks

`tests/integration/test_openmc_fusion.py`: a D-T plasma in a torus of vacuum inside a
steel wall: the run's source rate is the plasma's, times 17.59 MeV its fusion power;
the wall's two halves take the same heat within statistics.

`tests/integration/test_openmc_damage.py`: a dilute iron sphere about a 14.1 MeV
source: body dpa, helium and hydrogen equal to FENDL-3.2c's own cross sections
(2562 b NRT at E_d 40 eV, 45.9 mb, 187 mb) to 1e-7; in solid iron the elements' totals
within 0.4 % of the body's.

`tests/integration/test_openmc_activation.py`: a dilute Fe-56 sphere irradiated an
hour by 14.1 MeV neutrons: Mn-56's activity +0.04 % at shutdown and +0.06 % an hour on
from n σ S R (1 − e^(−λT)) e^(−λt), 2.5215 MeV per decay against Mn-56's 2.5226; the
dose rate in 6,337 room elements +0.05 % on average (spread 1.8 %) from
A Σ y h / (4πr²).

`tests/integration/test_openmc_libraries.py`: FENDL-3.2c against TENDL-2025 on a
blanket (TBR 0.937 against 0.018: TENDL's Li-6 gap) and on a Fe-Cr wall (heating
+0.3 %, dpa −12.5 %, helium −4.3 %, hydrogen +9.2 %).

`tests/integration/test_openmc_dosimetry.py`: a dilute nickel sphere about a point
source: Ni-58(n,p) at 14.1 MeV equal to IRDFF-II's 353.1 mb (rate to 3e-8); in a Watt
fission spectrum Ni-58(n,p) 108.3 mb, Al-27(n,α) 0.705 mb, In-115(n,n')In-115m 186.1 mb,
each within its statistics of a quadrature of the same table.

`tests/integration/test_openmc_tritium.py`: LA-7310's 6LiD sphere about a 14 MeV
source (Los Alamos, 1978), tritons in dilute 6LiH and 7LiH samples at five radii
against the measured 4πr² × tritons per Li atom; see the verification page.

`tests/integration/test_openmc_benchmarks.py`: the uncollided flux from a thermal point
source in a B-10 absorber, track length per shell within 0.9 % of S e^(-Σr)/(4πr²);
Godiva (ICSBEP HEU-MET-FAST-001) k_eff 0.99999 ± 0.00046 on ENDF/B-VII.1 and 0.99888 ±
0.00049 on ENDF/B-VIII.0 against 1.0000 ± 0.0010.
`tests/integration/test_nuclear_heating_transfer.py`: a 14.1 MeV point source heats a
steel slab held cold on one face; its far face's mean temperature within 0.2 % of the
exact T0 + ∫q x dV/(kA), Code_Aster within 7e-5 of the rise of CalculiX, and the thermal
growth of the far face within 4e-8 of α∫ΔT dV/A.

`tests/integration/test_openmc_doppler.py`: Mosteller's Doppler-defect pin cell (UO2
3.1 %, borated water, all faces mirrors) on ENDF/B-VII.1: k 1.17718 ± 29 pcm at hot zero
power and 1.16747 ± 26 pcm at full power against MCNP6.2's 1.17705 and 1.16759, the fuel
temperature coefficient −2.355 ± 0.094 pcm/K against −2.29 ± 0.03.

`tests/integration/test_cardinal.py`: step 3's slab on Cardinal, one way (+0.00 % of the
closed form), with feedback (two passes, the same), and with the structure by thermal
expansion (the far face's growth +5e-15 of α∫ΔT dV/A); Mosteller's pin at 26 W with the
fuel temperature fed back: fuel 909.6 K, k 1.16768 ± 80 pcm against OpenMC alone at
those temperatures 1.16800 ± 31 pcm, FTC −2.273 ± 0.201 pcm/K against −2.29. Cardinal's
DAGMC runs on Double-Down (Embree): about 6,000 particles a second on four threads,
as fast as OpenMC alone on that pin (without it, a fifth of that).

## Mistakes

- Reading a peak without its error: on fine meshes most elements are noisy while the
  body's total is good to a fraction of a percent; quote totals and errors.
- A fusion study on ENDF/B or a fission one on FENDL: the defaults are right unless
  the user asks.
- A breeding blanket on TENDL-2025 alone: its Li-6 has no (n,t); TBR reads near zero.
- Photon transport off for heating in steel or anything thin: the photons carry much
  of the heat away from where they are born.
- Too few inactive batches in an eigenvalue run: the fission source must settle first.
- A light-water or graphite system without its thermal scattering table, or a hot fuel
  without its `transport_temperature`: k is wrong by far more than its statistics.
- A point source meant to be in empty space: it must be a vertex of a body; model the
  space around (air or a void material) and put the source on a vertex there.
