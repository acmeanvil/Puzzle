---
name: nuclear-data
description: nuclear data libraries for radiation transport (FENDL, TENDL, ENDF/B, IRDFF): which one, what is installed, how the user installs it, terms, and material compositions
adr: 0112
---
Read this when a study will transport neutrons or photons (OpenMC, Cardinal), when the
user asks which nuclear data to use or why a nuclide is missing, or when a material needs
a composition.

Libraries are the user's, kept on their machine (`<user data dir>/nuclear-data/`), never in
a project. You can read them, `nuclear_data(...)`, but not install or remove them: that is
the user's job, because the IAEA's libraries come only as files the user downloads in a
browser and accepts the terms of, and a library is gigabytes of their disk.

## The libraries

| Library | For | How the user installs it |
| --- | --- | --- |
| `endf-b-vii.1` | fission (the default), thermal scattering | `puzzle nuclear-data install endf-b-vii.1` (1.6 GB download, 6 GB) |
| `endf-b-viii.0` | fission, beside VII.1 to compare | `puzzle nuclear-data install endf-b-viii.0` (3.4 GB, 13.7 GB) |
| `fendl-3.2c` | fusion (the default) | download the ENDF column's Neutron and Photo-atomic zips from nds.iaea.org/fendl, then `install fendl-3.2c --from` both; NJOY processes them (about 2 h on 6 cores) |
| `tendl-2025` | a fill: nuclides the primary lacks | `install tendl-2025 --nuclides Fe56,W184`: per nuclide, a few minutes each |
| `irdff-ii` | dosimetry reaction rates, not transport | download IRDFF-II's pointwise ENDF-6 zip, then `install irdff-ii --from` it |

A library already processed elsewhere is registered in place with `--from-dir PATH`.
In the app the user does the same from Settings > Solvers, Nuclear data: Install a
library… (terms, the IAEA page and the files asked for where needed) and Remove….
Processing runs in OpenMC's own environment (Linux, macOS) or its container (Windows).

## Steps

1. `nuclear_data()` lists each library: installed or not, size, entries, temperatures
   (250-2500 K for the processed ones), the install command, terms and what to cite.
2. Before a transport study, check its materials are covered:
   `nuclear_data(library="fendl-3.2c", material="EUROFER97")` gives each element's
   nuclides found in that library and what is missing. An element can be there by its
   isotopes (FENDL: C12, C13) or as a natural entry (ENDF/B-VII.1: C0).
3. A material needs a composition and a density (`material_check(...)` says when it
   lacks one). The material builder's Composition tab takes elements (Fe: natural
   abundances) or nuclides (U235, Li6), by weight or by atom, and an enrichment: the
   percent of a nuclide in its element (U235 in U by weight; Li6 or Li7 in Li by atom).
4. If a library isn't installed, tell the user the command `nuclear_data` gives; for
   FENDL and IRDFF-II, the page and the two files to download.

The generic library has compositions for its common materials and for 316L(N)-IG,
EUROFER97 and FLiBe. The steels have an `(activation)` variant with their specification's
impurities at the maxima: use it for activation and shutdown dose, the nominal one for
transport and heating. FLiBe has natural lithium (a fusion breeder) and a Li-7 variant
(99.995 %: a fission coolant).

## Mistakes

- Picking a library by habit: fusion studies FENDL-3.2c (TENDL to fill), fission
  ENDF/B-VII.1; a criticality benchmark only on the library it was evaluated with.
- Treating IRDFF-II as a transport library: it is response functions for tallies.
- Saying nuclear data can be "downloaded automatically" for FENDL or IRDFF-II: the IAEA's
  site turns scripts away; the user downloads them.
- Forgetting terms: the IAEA libraries are free to use with the IAEA acknowledged, never
  redistributed (not in shared caches or images); TENDL is CC-BY-4.0.
- Nominal compositions for activation: trace Co, Nb, Ag decide shutdown dose.
