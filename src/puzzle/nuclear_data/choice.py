"""Which nuclear data a study reads (ADR 0112 decision 2, answered 1 and 2), and the key
it gives the study's runs: a library's installed checksum is part of a run's key, so a
reinstalled or changed library makes the run stale."""

from __future__ import annotations

DEFAULT_FUSION, DEFAULT_OTHER = "fendl-3.2c", "endf-b-vii.1"
# Depletion chains by use (step 5): fusion activation's isomer branching, or fission's
CHAIN_FUSION, CHAIN_OTHER = "chain-tendl-2025-fns", "chain-endf-b7.1-pwr"
FUSION_SPECTRA = (1, 2)  # catalog.SPECTRA: D-T and D-D


def _radiation(project, study):
    from puzzle.model.schema import Component

    comp = project.objects.get(study.component)
    if not isinstance(comp, Component):
        return None
    found = [p for p in comp.physics if p.type == "radiation_transport"]
    return found[0] if found else None


def chosen(project, study) -> tuple[str, str]:
    """(library, fill) the study reads: its own choice, else by use: FENDL-3.2c with a
    fusion (D-T, D-D) source, ENDF/B-VII.1 otherwise; fill '' for none."""
    if study.nuclear_data is not None:
        return study.nuclear_data.library, study.nuclear_data.fill
    from puzzle.model.catalog import SOURCE

    physics = _radiation(project, study)
    spectra = [  # a source given no spectrum has the catalog's (D-T)
        round(f.values["spectrum"].value if "spectrum" in f.values else SOURCE["spectrum"][0])
        for f in (physics.features if physics is not None else [])
        if f.type in ("point_source", "volume_source")
    ]
    fusion = any(n in FUSION_SPECTRA for n in spectra) or any(
        f.type == "plasma_source" for f in (physics.features if physics is not None else [])
    )
    return (DEFAULT_FUSION if fusion else DEFAULT_OTHER), ""


def chain(project, study) -> str:
    """The depletion chain a study's irradiation reads: its own choice, else by use (the
    fusion chain beside FENDL-3.2c, ENDF/B-VII.1's otherwise); "" for a study without an
    irradiation step."""
    if not any(s.type == "irradiation" for s in study.solve_steps()):
        return ""
    if study.nuclear_data is not None and study.nuclear_data.chain:
        return study.nuclear_data.chain
    library, _ = chosen(project, study)
    return CHAIN_FUSION if library in (DEFAULT_FUSION, "tendl-2025") else CHAIN_OTHER


def run_key(project, study) -> list[str] | None:
    """Each library's id and installed checksum ("not installed" when absent) for a study
    with radiation transport; None for any other, whose key stays as it was."""
    if _radiation(project, study) is None:
        return None
    from puzzle.nuclear_data.store import get

    out = []
    libs = [x for x in chosen(project, study) if x]
    if any(f.type == "dosimetry_reaction" for f in _radiation(project, study).features):
        from puzzle.nuclear_data.dosimetry import LIBRARY

        libs.append(LIBRARY)  # its responses are part of the answer too
    if chain(project, study):
        libs.append(chain(project, study))  # an irradiation's chain is too
    for lib in libs:
        entry = get(lib)
        out.append(f"{lib}:{entry.checksum if entry else 'not installed'}")
    for f in _radiation(project, study).features:  # a tabulated source's table, by content
        path = source_table(project, f)
        if path is not None:
            out.append(f"source_table:{_digest(path) if path.is_file() else 'missing'}")
    return out


TABLE_SPECTRUM = 5  # catalog.SPECTRA: tabulated in energy and angle


class TableError(ValueError):
    """A source table that can't be read as one."""


def source_table(project, f):
    """A tabulated source's table file (its `extensions["openmc"]["source_table"]`, from
    the project's folder when relative), None for any other feature."""
    from pathlib import Path

    from puzzle.model.catalog import SOURCE

    if f.type not in ("point_source", "volume_source"):
        return None
    q = f.values.get("spectrum")
    if round(q.value if q is not None else SOURCE["spectrum"][0]) != TABLE_SPECTRUM:
        return None
    given = (f.extensions.get("openmc") or {}).get("source_table")
    if not given:
        return None
    path = Path(given)
    root = getattr(project, "root", None)
    return path if path.is_absolute() or root is None else Path(root) / path


def read_table(path):
    """A source table, (energy_bins (eV, n+1), theta_bins (rad, m+1), yields (m, n)): an
    HDF5 file of those three datasets, each row of yields the energy spectrum of the
    particles leaving at angles theta_bins[i]..[i+1] from the source's axis, its sum that
    band's share (the layout of Peterson et al.'s FNG source, Nucl. Fusion 64 (2024)
    056011's data). TableError says what is wrong."""
    import h5py
    import numpy as np

    try:
        with h5py.File(path, "r") as h5:
            e, theta, y = (np.asarray(h5[k][()], float) for k in ("energy_bins", "theta_bins",
                                                                  "yields"))  # fmt: skip
    except (OSError, KeyError) as exc:
        raise TableError(f"the source table {path} can't be read as energy_bins, theta_bins "
                         f"and yields ({exc})") from None  # fmt: skip
    if y.shape != (len(theta) - 1, len(e) - 1):
        raise TableError(f"the source table's yields are {y.shape}, not (angles, energies) = "
                         f"({len(theta) - 1}, {len(e) - 1})")  # fmt: skip
    if not (np.all(np.diff(e) > 0) and e[0] >= 0):
        raise TableError("the source table's energy_bins rise from zero or above (eV)")
    if not (np.all(np.diff(theta) > 0) and theta[0] >= 0 and theta[-1] <= np.pi + 1e-9):
        raise TableError("the source table's theta_bins rise within 0 to pi (radians)")
    if not (np.all(y >= 0) and y.sum() > 0):
        raise TableError("the source table's yields are zero or above, and not all zero")
    return e, theta, y


def _digest(path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


# Gaps found in a library's evaluations (ADR 0112 step 4), (library, nuclide) -> words.
# A study reading that nuclide from that library is warned at the start of its run.
KNOWN_GAPS = {
    ("tendl-2025", "Li6"): (
        "TENDL-2025's Li-6 has no Li-6(n,t) reaction (its resonances are elastic and "
        "capture only, no MT 105): tritium breeding and the breeder's heating read near "
        "zero. FENDL-3.2c (ENDF/B's Li-6) breeds; TENDL as a fill leaves FENDL's Li-6"
    ),
}


def _reads(project, study) -> set[str]:
    """The nuclides a study's materials hold, elements expanded by symbol (Li -> Li6,
    Li7: only the symbols KNOWN_GAPS names need expanding)."""
    from puzzle.model.elements import is_element
    from puzzle.model.schema import Component, Material

    comp = project.objects.get(study.component)
    out: set[str] = set()
    if not isinstance(comp, Component):
        return out
    gaps = {n for _, n in KNOWN_GAPS}
    for a in comp.materials:
        m = project.objects.get(a.material)
        if not isinstance(m, Material) or m.composition is None:
            continue
        for name in m.composition.fractions:
            name = name.strip()
            if is_element(name):
                out |= {n for n in gaps if n.rstrip("0123456789") == name}
            else:
                out.add(name)
    return out


def warnings(project, study) -> list[str]:
    """A known gap in the library a study reads each nuclide from (the library if it
    holds the nuclide, else the fill), in words; [] for any other study."""
    if _radiation(project, study) is None:
        return []
    from puzzle.nuclear_data.store import coverage, get

    library, fill = chosen(project, study)
    out = []
    for nuclide in sorted(_reads(project, study)):
        source = library
        if fill and get(library) is not None and nuclide in coverage(library, [nuclide])["missing"]:
            source = fill
        if (source, nuclide) in KNOWN_GAPS:
            out.append(KNOWN_GAPS[(source, nuclide)])
    return out
