"""The nuclear data libraries Puzzle installs (ADR 0112 decision 2), as step 0 measured them.

Each library says how it is got (`source`), what processing it needs, its temperatures,
and the terms it comes under, which Puzzle shows and records; Puzzle never redistributes
a library (ADR 0112 decision 2, "Terms").
"""

from __future__ import annotations

from dataclasses import dataclass, field

# The six temperatures of the NNDC ENDF/B HDF5 libraries; processed libraries match them.
TEMPERATURES = (250.0, 294.0, 600.0, 900.0, 1200.0, 2500.0)

IAEA_TERMS = (
    "IAEA terms of use (https://www.iaea.org/about/terms-of-use): download, copying and use, "
    "commercial or not, with the IAEA Nuclear Data Section acknowledged as the source and no "
    "IAEA endorsement stated or implied; data provided as is, free of charge, for educational "
    "and informational use. Puzzle never redistributes it."
)


@dataclass(frozen=True)
class Download:
    """A file fetched by script: its URL, expected size (bytes, 0 if unknown) and name."""

    url: str
    size: int = 0
    name: str = ""


@dataclass(frozen=True)
class Library:
    id: str  # "fendl-3.2c": what a study names, and the folder's name
    title: str
    role: str  # "transport", "fill" or "dosimetry"
    # How it is got:
    #   "download"   ready HDF5 by script (`downloads`), extracted, used as is
    #   "files"      ENDF files the user fetched in a browser (`files` names them), then
    #                processed with NJOY (or, for dosimetry, kept as ENDF)
    #   "per_nuclide" ENDF per nuclide by script, processed when a study first needs it
    source: str
    downloads: tuple[Download, ...] = ()
    files: tuple[str, ...] = ()  # what the user downloads, in words, in order
    page: str = ""  # where the user downloads them
    per_nuclide_url: str = ""  # {El} {AAA}: "Fe", "056"
    process: str = ""  # "", "njoy" (neutron + photon to HDF5) or "ascii" (dosimetry ENDF)
    needs: tuple[str, ...] = ()  # shared data processing needs (`SHARED`)
    temperatures: tuple[float, ...] = TEMPERATURES
    terms: str = ""
    licence: str = ""  # SPDX-like short name, where there is one
    acknowledge: str = ""  # the source to name in records and `puzzle.licences`
    cite: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)


# Shared inputs: FENDL's photo-atomic files are ENDF/B-VIII.0's and ship without atomic
# relaxation data; built without it OpenMC 0.15 segfaults in photon transport (step 0).
SHARED = {
    "endf-b-viii.0-atomic-relax": Download(
        url="https://www.nndc.bnl.gov/endf-b8.0/zips/ENDF-B-VIII.0_atomic_relax.zip",
        size=2_851_827,
        name="ENDF-B-VIII.0_atomic_relax.zip",
    ),
}

LIBRARIES: dict[str, Library] = {
    lib.id: lib
    for lib in (
        Library(
            id="endf-b-vii.1",
            title="ENDF/B-VII.1 (NNDC HDF5 for OpenMC)",
            role="transport",
            source="download",
            downloads=(
                Download(
                    url="https://anl.box.com/shared/static/9igk353zpy8fn9ttvtrqgzvw1vtejoz6.xz",
                    size=1_697_275_216,
                    name="endf-b-vii.1-hdf5.tar.xz",
                ),
            ),
            terms="US DOE evaluated nuclear data library, freely available (NNDC).",
            acknowledge="National Nuclear Data Center, Brookhaven National Laboratory",
            cite="M.B. Chadwick et al., Nucl. Data Sheets 112 (2011) 2887-2996",
            notes=("423 neutron, 21 thermal scattering, 100 photon nuclides; windowed multipole",),
        ),
        Library(
            id="endf-b-viii.0",
            title="ENDF/B-VIII.0 (HDF5 for OpenMC)",
            role="transport",
            source="download",
            downloads=(
                Download(
                    url="https://anl.box.com/shared/static/uhbxlrx7hvxqw27psymfbhi7bx7s6u6a.xz",
                    size=3_383_607_420,
                    name="endf-b-viii.0-hdf5.tar.xz",
                ),
            ),
            terms="US DOE evaluated nuclear data library, freely available (NNDC).",
            acknowledge="National Nuclear Data Center, Brookhaven National Laboratory",
            cite="D.A. Brown et al., Nucl. Data Sheets 148 (2018) 1-142",
            notes=(
                "556 neutron, 34 thermal scattering, 100 photon nuclides; no windowed multipole",
            ),
        ),
        Library(
            id="fendl-3.2c",
            title="FENDL-3.2c (IAEA fusion library)",
            role="transport",
            source="files",
            files=(
                "the ENDF column's Neutron zip (fendl-FENDL-3.2c-neutron-endf.zip)",
                "the ENDF column's Photo-atomic zip (fendl-FENDL-3.2c-atom-endf.zip)",
            ),
            page="https://nds.iaea.org/fendl/",
            process="njoy",
            needs=("endf-b-viii.0-atomic-relax",),
            terms=IAEA_TERMS,
            acknowledge="IAEA Nuclear Data Section",
            cite="G. Schnabel et al., FENDL: A library for fusion research and applications, "
            "Nucl. Data Sheets 193 (2024) 1-78",
            notes=(
                "192 neutron, 61 photo-atomic; NJOY at six temperatures took 2 h 10 min on "
                "6 workers in step 0 (12.8 CPU-hours)",
            ),
        ),
        Library(
            id="tendl-2025",
            title="TENDL-2025 (TALYS-based library, a fill)",
            role="fill",
            source="per_nuclide",
            per_nuclide_url="https://tendl.imperial.ac.uk/tendl_2025/neutron_files/"
            "{El}/{El}{AAA}/lib/endf/n-{El}{AAA}.tendl",
            process="njoy",
            terms="Creative Commons Attribution 4.0 (as each file's header says).",
            licence="CC-BY-4.0",
            acknowledge="TENDL (A.J. Koning, D. Rochman et al.)",
            cite="A.J. Koning et al., TENDL: Complete Nuclear Data Library for Innovative "
            "Nuclear Science and Technology, Nucl. Data Sheets 155 (2019) 1-55",
            notes=(
                "processed per nuclide when a study first needs it (about 4 min each at "
                "six temperatures); the whole library is some 13 h on 14 cores",
            ),
        ),
        Library(
            id="irdff-ii",
            title="IRDFF-II (IAEA dosimetry library)",
            role="dosimetry",
            source="files",
            files=(
                "IRDFF-II dosimetry cross sections in pointwise ENDF-6 format (IRDFF-II_ENDF.zip)",
            ),
            page="https://www-nds.iaea.org/IRDFF/",
            process="ascii",
            temperatures=(293.6,),
            terms=IAEA_TERMS,
            acknowledge="IAEA Nuclear Data Section",
            cite="A. Trkov et al., IRDFF-II: A New Neutron Metrology Library, "
            "Nucl. Data Sheets 163 (2020) 1-108",
            notes=("response functions for dosimetry tallies, not transported",),
        ),
    )
}


def library(name: str) -> Library:
    """The library called `name` (its id), or a NuclearDataError listing the known ones."""
    from puzzle.nuclear_data.store import NuclearDataError

    try:
        return LIBRARIES[name.lower()]
    except KeyError:
        known = ", ".join(LIBRARIES)
        raise NuclearDataError(f"no nuclear data library '{name}' (known: {known})") from None
