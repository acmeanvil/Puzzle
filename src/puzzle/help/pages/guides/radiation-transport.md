---
title: Radiation transport
section: guide
order: 99
keys: topic:radiation transport, topic:nuclear data, topic:composition
summary: Neutron and photon transport on OpenMC (sources, fixed source or k-eigenvalue, heating and flux with their errors, k_eff), the nuclear data libraries it reads (FENDL, TENDL, ENDF/B, IRDFF), and what materials need: a composition and a density.
adrs: 0112
---

Radiation transport (OpenMC alone, or coupled to heat and structure through Cardinal)
answers what a fission or fusion device's radiation does to the structures that contain
it: nuclear heating, fluence, damage, gas and activation. It needs two things the other
analyses don't: **nuclear data**, the cross sections of every nuclide in the model, and a
**composition** for every material.

## Nuclear data libraries

A library is gigabytes of data, so it belongs to your computer, not to a project: Puzzle
keeps it in your user folder (`nuclear-data/`) and a study names it, never a path. Each
library's checksum goes into a run's key, so changing library makes results out of date.

| Library | Use it for | Install |
| --- | --- | --- |
| ENDF/B-VII.1 | fission (the default); thermal scattering | `puzzle nuclear-data install endf-b-vii.1` |
| ENDF/B-VIII.0 | fission, beside VII.1 to compare | `puzzle nuclear-data install endf-b-viii.0` |
| FENDL-3.2c | fusion (the default) | from the IAEA's site, below |
| TENDL-2025 | nuclides FENDL lacks (a fill) | `puzzle nuclear-data install tendl-2025 --nuclides Fe56,W184` |
| IRDFF-II | dosimetry: reaction rates of activation foils | from the IAEA's site, below |

ENDF/B downloads by itself (it can resume after an interruption). The IAEA's site turns
scripts away, so FENDL-3.2c and IRDFF-II are files you download in a browser and give to
Puzzle:

- **FENDL-3.2c**: on nds.iaea.org/fendl, the ENDF column's *Neutron* and *Photo-atomic*
  zips; then `puzzle nuclear-data install fendl-3.2c --from` the two files. Puzzle
  processes them with NJOY at six temperatures (250 to 2500 K), with ENDF/B-VIII.0's atomic
  relaxation data for the photons; about two hours on six cores.
- **IRDFF-II**: on www-nds.iaea.org/IRDFF, *IRDFF-II dosimetry cross sections in pointwise
  ENDF-6 format*; then `puzzle nuclear-data install irdff-ii --from` the zip.

TENDL is processed a nuclide at a time, when a study first needs one; the whole library
would take some thirteen hours. A library you already have processed is registered where
it is with `--from-dir FOLDER`: checked, checksummed, not copied.

In the app, **Settings > Solvers** lists the libraries under *Nuclear data*, with
*Install a library…* (it shows a library's terms, opens the IAEA's page and asks for the
files where it must, or asks for a fill's nuclides; installs go on in the background) and
*Remove…*. The same page shows how OpenMC and Cardinal would run here.

Processing runs in OpenMC's own environment on Linux and macOS, or in its container
(Docker or Podman) on Windows. `puzzle nuclear-data list` shows what is installed,
`check` re-reads a library against its checksum, `info` shows its terms and what to cite,
and `remove` uninstalls it (a registered folder is left alone). See
[the command](help:cli:nuclear-data).

**Terms.** FENDL-3.2c and IRDFF-II come under the IAEA's terms of use: free to use, with
the IAEA Nuclear Data Section acknowledged and no endorsement implied, and not
redistributed: Puzzle never puts them in images or shared caches. TENDL is CC-BY-4.0.
Puzzle records each run's library and its source.

## Compositions

A material for transport needs a **density** (a property) and a **composition**: the
material builder's *Composition* tab. Give one component per line, an element (`Fe`, with
natural isotopic abundances) or a nuclide (`U235`, `Li6`, `Am242_m1`), with its fraction or
percentage, by weight or by atom (normalised when used). **Enrichment** is the percent of a
nuclide in its element, given as the element: U-235 in `U` by weight, Li-6 or Li-7 in `Li`
by atom. Record where the numbers come from in *Source*.

The generic library's common materials have compositions: steels, aluminium, titanium and
copper at their specification's nominal values (each range's midpoint, half of each
maximum); air, water, sea water, the gases and PTFE exactly. For fusion and fission
structures it has **Stainless steel 316L(N)-IG** (ITER's SDC-IC design data),
**EUROFER97** (its material property handbook) and **FLiBe** (natural lithium, and a Li-7
variant for fission coolants). The two steels have an *(activation)* variant with their
specification's impurities at the maxima: trace cobalt, niobium and silver decide
activation and shutdown dose, so use it for those and the nominal one for transport and
heating.

An agent reads the libraries and checks a material against one with
[nuclear_data](help:mcp:nuclear_data): which of its elements a library has, by which
nuclides (FENDL has carbon as C-12 and C-13; ENDF/B-VII.1 as natural carbon), and what is
missing.

## A transport study

Add the physics **Radiation transport** to a component and a study solved by **OpenMC**
with one step:

- **Fixed source** (a static step): a **Point source** on a vertex or a **Volume
  source** on a body, each with a spectrum (monoenergetic at E; D-T or D-D fusion,
  broadened at the plasma's ion temperature kT; Watt fission; Maxwell at kT) and a
  strength in particles per second. Results are at that rate.
- **Plasma source** (fusion): a tokamak plasma described by its shape (major and minor
  radius, elongation, triangularity, Shafranov shift), its confinement mode, fuel (D-T
  or D-D) and its ion density and temperature profiles, about the global z axis, in a
  body of **Vacuum (void)**: its neutron rate and fusion power follow from the profiles
  (openmc-plasma-source, MIT). Puzzle checks the plasma stays inside that body.
- **Eigenvalue** (k-eigenvalue): fission keeps the neutrons going; the step's **power**
  (W) scales the heating and flux, 0 leaves them per source neutron. No source is needed.

OpenMC tracks particles through the bodies themselves, their faces faceted into
triangles (the solver setting *Facet angle*, 1° by default; the run reports each body's
faceted volume against the CAD's), and tallies on the tetrahedral mesh. Every body needs
a material with a composition, or the library's **Vacuum (void)** for empty space (a
plasma chamber, a gap): nothing to transport through, so no data needed. The outside is vacuum: a particle that leaves never comes
back (*Vacuum boundary* on faces says so). A *Reflective boundary* mirrors particles
back instead: one cell of an infinite lattice, a fuel pin among its neighbours. It must
cover every outer face (a mirror on some faces and vacuum on the rest is refused). A
point source is a vertex, so it sits on a face; Puzzle moves it a few micrometres into
the body.

**Temperatures and bound atoms.** Cross sections are read at 294 K unless a body has a
*Temperature (cross sections at)*: then at its temperature, interpolated between the
library's (250 to 2500 K). A hot fuel absorbs more in its resonances (Doppler
broadening), so k falls as it heats. Hydrogen in water (and carbon in graphite, and so
on) scatters slow neutrons as a bound atom: name the thermal scattering table on the
material's composition (`c_H_in_H2O` for light water; the assistant can set it), or a
thermal reactor's k is far off.

The study's **nuclear data** is a library by name: FENDL-3.2c for a fusion source,
ENDF/B-VII.1 otherwise, unless you choose (and a fill for what the library lacks).
Before a run, Puzzle checks the library has every element and nuclide of every material.
Each library's own evaluations differ: run the study on two and compare. TENDL-2025's
lithium-6 has no tritium-producing reaction, so a breeder on TENDL alone breeds nothing;
Puzzle warns when a run would read it. Use FENDL-3.2c for blankets (TENDL as a fill never
replaces FENDL's lithium).

**Results**: *Nuclear heating* (W/m³) and *Neutron flux* (1/(m²·s)) on each element, each
with its *relative error*, and *k_eff* with its standard deviation. Where lithium (or
anything) makes tritium: *Tritium production* (atoms/(m³·s)) on each element, each body's
total (atoms/s), and with a fixed source the *tritium breeding ratio*, tritons per source
neutron, with its standard deviation. In materials with a displacement threshold
(the material's *Displacement threshold energy*, else its elements': iron, chromium and
nickel 40 eV, tungsten 90 eV): *Damage rate* in dpa per second (NRT), *Helium
production* and *Hydrogen production* in appm per second, each also shown per
full-power year, on each element and as each body's average. A *Dosimetry reaction*
on a body (an activation foil: pick the reaction from IRDFF-II's list, Ni-58(n,p),
Au-197(n,γ), In-115(n,n′)In-115m and 129 more) gives its *dosimetry rate*, reactions
per target atom per second, and the flux-averaged cross section; it needs IRDFF-II
installed, and the foil body a material (dilute it so it leaves the field as it is). A
Monte Carlo result
is an estimate: on a fine mesh most elements may be 10 % or more uncertain while a body's
total is good to a fraction of a percent. Quote totals and errors, and run four times the
particles to halve an error. With photons followed (the default), the heat they carry is
deposited where they stop; without, where they are made.

**Settings** (Settings for the study's solver): particles per batch (100 000), batches
(20), inactive batches for an eigenvalue run (5), seed, follow photons, facet angle.

**Irradiation and shutdown dose.** An *irradiation* step runs the sources through a
history, written as text: segments like "2 fpy at 1; 30 d at 0" (a time at a share of
the sources' strength), then *cooling* times after shutdown ("1 h, 1 d, 7 d"). Each time
point is a result step: the accumulated fluence, dpa, helium and hydrogen, each
material's activity and decay heat, and after shutdown the dose rate (Sv/h), in empty
space too: *effective* dose (ICRP-116) or *ambient* dose equivalent H*(10) (ICRP-74,
what a dose meter reads). Activation is resolved on a regular mesh of voxels (the
*voxel* setting; 20 across the model by default); *activated* names the selections the
mesh spans (the region that matters, so the voxels can be fine), *removed* those taken
out at shutdown (activated, then gone for the cooling), and *chain depth* cuts the
depletion chain to what the materials reach in that many steps (4 is plenty, and much
faster). It needs a depletion chain installed: `puzzle nuclear-data install
chain-tendl-2025-fns` for fusion (Settings > Solvers > Nuclear data).

**A tabulated source.** An accelerator's neutrons (a D-T beam on a target) differ in
energy with angle: a point or volume source of spectrum *Tabulated* takes them from a
table file (an HDF5 file of energy bins, angle bins from the axis and yields, named by
the feature's OpenMC extension `source_table`; the assistant can set it) and the axis's
direction.

**Heat and stress.** A transfer of *Nuclear heating* into a thermal study heats the body
it names (a heat generation, the body's power kept); the temperature goes on to a
structural study as from any thermal study. Keep the transport and the heat as two
components on the same geometry. The run reports how uncertain the heat is, in total
and element by element: conduction smooths element noise, so a temperature can be good
while most elements are noisy, but a steep gradient over a few elements needs more
particles.

**Solved together, on Cardinal.** One component with radiation transport and heat
transfer joined by the *Neutronics feedback* coupling, solved by **Cardinal**: each pass
OpenMC tallies the heating on the mesh, the heat solve takes it, and the temperatures go
back into the transport, each body at its average. With solid mechanics too, joined to
the heat by *Thermal expansion*, the structure is solved with the heat each pass. An
eigenvalue step needs its *power* (the heating is scaled to it); a fixed source is
scaled by its strength. Settings: OpenMC's, then *Passes* (4), *Relaxation* (1: below 1
damps a coupling that swings between passes) and *Temperature feedback* (off: one pass,
the heating one way, the bodies at their given temperatures). Results: temperature
(displacement and stress with the structure), the last pass's nuclear heating with its
relative error, and k with its standard deviation. Cardinal runs from Puzzle's own image.

OpenMC runs from Puzzle's image (Docker or Podman), the library read where it is
installed. How the answers were checked: [Radiation transport](help:verification/radiation-transport).
