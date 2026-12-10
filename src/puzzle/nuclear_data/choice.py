"""Which nuclear data a study reads (ADR 0112 decision 2, answered 1 and 2), and the key
it gives the study's runs: a library's installed checksum is part of a run's key, so a
reinstalled or changed library makes the run stale."""

from __future__ import annotations

DEFAULT_FUSION, DEFAULT_OTHER = "fendl-3.2c", "endf-b-vii.1"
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
    for lib in libs:
        entry = get(lib)
        out.append(f"{lib}:{entry.checksum if entry else 'not installed'}")
    return out
