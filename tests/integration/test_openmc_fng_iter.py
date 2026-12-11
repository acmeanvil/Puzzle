"""The FNG-ITER shutdown dose rate experiment, campaign 1 (SINBAD NEA-1553/55), on OpenMC
through Puzzle (ADR 0112 step 5): Puzzle's mesh-based R2S against the measured dose and
Peterson et al.'s cell-based R2S on the same model.

In 2000 the Frascati Neutron Generator irradiated a 1 m block of stainless steel and
water-equivalent Perspex, a mock-up of ITER's vacuum vessel, for 18 hours over three days
(four pulses), then a Geiger-Mueller counter in a cavity 22.5 cm in measured the dose rate
for 60 days. Six nickel foils along the cavity gave the Ni-58(n,p) rate during the
irradiation.

The model is Peterson et al.'s (Nucl. Fusion 64 (2024) 056011), converted from SINBAD's
MCNP input and published with its research data (Zenodo 10660030, CC-BY 4.0): two OpenMC
models (the irradiation; the measurements, with a steel insert beside the cavity pulled
out and the counter pushed in) and the D-T source tabulated in energy and angle along
the beam. SINBAD's inputs and data are not freely redistributed, so none of it is here:
the test reads the deposit's `r2s` folder from `PUZZLE_FNG_DATA` and is skipped without
it (the verification page, Radiation transport, says how to fetch it).

Puzzle's model, built from theirs (`fng_iter`):

- geometry: the measurements' model's 301 cells (two are empty) as STEP solids, the cells
  at the target split about x = 0 and z = 0 so a vertex sits at the source;
- materials: the irradiation's, cell by cell; the counter's 1 mm aluminium shell is left
  out, part of the cavity's air (about 1 % of the dose; its own activation would sit on
  the counter);
- the insert (six steel cells, air in the measurements' model): `removed`;
- the source: 1e10 n/s at the target, spectrum 5 with their table about +y; the history's
  pulses as shares of it;
- activation: the 65 cells about the cavity their R2S activated (`activated`, the mesh
  round them, 20 mm voxels), on ENDF/B-VIII.0 and its chain cut four steps deep, as theirs;
- dose: H*(10) (ICRP-74), the counter's volume-weighted average.

Checks:

1. Ni-58(n,p) in the six foils (IRDFF-II, reactions per cm^3 per source neutron at 1
   atom/b-cm, their Table 3) each within 15 % + 3 sigma of the measured rate (the foils
   are a fraction of a cm^3: 6-14 % at 1e7 neutrons), their mean C/E within 5 % + 3 sigma
   of theirs on the same library (C/E 0.89-0.99, mean 0.946, at 1e9 neutrons).
2. The dose at 1, 7, 15, 30 and 60 days within 0.75-1.5 of the measured (theirs: C/E
   0.88-1.31, MCR2S's 1.13-1.48) and within 15 % of theirs.

Measured 2026-12-10: see the verification page, Radiation transport.
"""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import import_step
from puzzle.materials import add_library_material
from puzzle.model import (
    Component,
    Feature,
    Geometry,
    Material,
    MaterialAssignment,
    MeshRecipe,
    NamedSelection,
    PartInstance,
    Physics,
    Project,
    Quantity,
    SolveStep,
    Study,
)
from puzzle.model.schema import Composition, NuclearDataChoice, SizeControl
from puzzle.solve import run_study

sys.path.insert(0, str(Path(__file__).parent))
import fng_iter  # noqa: E402

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

DATA = os.environ.get("PUZZLE_FNG_DATA", "")
LIBRARY, CHAIN = "endf-b-viii.0", "chain-endf-b8.0-pwr"
S = 1e10  # n/s: the source's strength; the pulses are shares of it
# Campaign 1 (their Table 2): n/s and seconds, the gaps between at none
PULSES = [(2.32e10, 19440), (0, 61680), (2.87e10, 32940), (0, 54840), (1.90e10, 15720),
          (0, 6360), (1.36e10, 8940)]  # fmt: skip
DAYS = [1, 7, 15, 30, 60]
MEASURED = [2.46e-6, 6.99e-7, 4.95e-7, 4.16e-7, 3.16e-7]  # Sv/h, the counter (their Table 5)
PETERSON = [2.16e-6, 8.12e-7, 6.55e-7, 5.44e-7, 3.70e-7]  # Sv/h, their OpenMC R2S
# Ni-58(n,p), reactions/cm^3 per source neutron at 1 atom/b-cm (their Table 3), foils 1-6
FOILS = [602, 604, 608, 606, 605, 603]  # cells, in foil order (their nickel_foil_rr.py)
NI_MEASURED = [2.15e-5, 5.19e-6, 4.13e-6, 8.48e-6, 7.86e-6, 5.15e-6]
NI_PETERSON = [2.04e-5, 5.14e-6, 3.97e-6, 8.09e-6, 7.30e-6, 4.60e-6]  # ENDF/B-VIII.0
# The cells their R2S activated (their r2s.py: inner, next and front)
ACTIVATED = [160, 161, 173, 174, 175, 176, 177, 178, 179, 226, 228, 230, 239, 240, 242, 251,
             252, 253, 601, 620, 621, 622, 624, 625, 627, 628, 137, 138, 139, 140, 162, 163,
             180, 181, 231, 232, 243, 244, 254, 255, 256, 274, 275, 276, 277, 278, 102, 103,
             104, 105, 106, 107, 119, 142, 165, 114, 115, 116, 117, 118, 141, 164, 182, 233,
             245]  # fmt: skip
DETECTOR, SHELL, AIR = 651, 652, "4"
CAVITY, SHELL_INNER, SHELL_OUTER = 227, 499, 500  # the cell round the counter; spheres
NI58_NP = 69  # IRDFF-II's shipped list
AVOGADRO = 6.02214076e23


def _data() -> Path:
    folder = Path(DATA)
    need = ("fng_neutron.xml", "fng_photon.xml", "source_data.h5")
    if not DATA or not all((folder / n).is_file() for n in need):
        pytest.skip("PUZZLE_FNG_DATA (Peterson et al.'s r2s folder, Zenodo 10660030) not set")
    for lib in (LIBRARY, CHAIN, "irdff-ii"):
        if nuclear_data.get(lib) is None:
            pytest.skip(f"{lib} not installed")
    return folder


def _materials(xml: Path) -> dict[str, tuple[float, str, dict]]:
    """Each material: (density kg/m^3, basis, nuclide fractions)."""
    out = {}
    for m in ET.parse(xml).getroot().iter("material"):
        dens = m.find("density")
        nuc = list(m.iter("nuclide"))
        basis = "weight" if nuc[0].get("wo") else "atom"
        fractions = {n.get("name"): float(n.get("wo") or n.get("ao")) for n in nuc}
        value = float(dens.get("value"))
        if dens.get("units") == "atom/b-cm":  # air: atoms per barn-cm, at mass numbers
            mass = sum(f * int("".join(c for c in k if c.isdigit())) for k, f in
                       fractions.items()) / sum(fractions.values())  # fmt: skip
            value = value * 1e24 * mass / AVOGADRO  # g/cm^3
        out[m.get("id")] = (value * 1000.0, basis, fractions)
    return out


def _project(tmp_path: Path, data: Path):
    surfaces, cells = fng_iter.load(data / "fng_photon.xml")
    _, irradiated = fng_iter.load(data / "fng_neutron.xml")
    # The counter's 1 mm shell is air here: one with the cavity round it (its region
    # outside the counter, sphere 499, not outside the shell, 500), no 1 mm sliver to mesh
    cavity = next(c for c in ET.parse(data / "fng_photon.xml").getroot().iter("cell")
                  if c.get("id") == str(CAVITY))  # fmt: skip
    tokens = cavity.get("region").split()
    assert tokens.count(str(SHELL_OUTER)) == 1
    region = " ".join(str(SHELL_INNER) if t == str(SHELL_OUTER) else t for t in tokens)
    cells[CAVITY] = (cells[CAVITY][0], fng_iter.parse(region))
    del cells[SHELL]
    lo, hi = fng_iter.bounds(data / "fng_photon.xml")
    at_source = fng_iter.touching(cells, surfaces, (0.0, 0.0, 0.0))
    step = tmp_path / "fng.step"
    body_cell, empty = fng_iter.write_step(cells, surfaces, lo, hi, step, split=tuple(at_source))
    print(f"fng: {len(body_cell)} bodies of {len(cells) - len(empty)} cells (empty: {empty}); "
          f"split at the source: {at_source}")  # fmt: skip
    # each cell's material in the irradiation; the counter (absent then) and its shell air
    material = {cid: irradiated[cid][0] if cid in irradiated else AIR for cid in cells}
    removed = sorted(cid for cid in cells if cid in irradiated and cid not in (DETECTOR, SHELL)
                     and irradiated[cid][0] != cells[cid][0])  # fmt: skip
    print(f"fng: removed for the measurements (steel, then air): {removed}")
    model = import_step(step)
    names = {b.name for b in model.of_dim(3)}
    assert names == set(body_cell)
    by_material: dict[str, list[str]] = {}
    for name, cid in body_cell.items():
        by_material.setdefault(material[cid], []).append(name)
    of = lambda ids: [n for n, c in body_cell.items() if c in ids]  # noqa: E731
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    selections = [NamedSelection(name=f"Material {m}", entity="body", members=b)
                  for m, b in by_material.items()]  # fmt: skip
    selections += [
        NamedSelection(name="Activated", entity="body", members=of(ACTIVATED)),
        NamedSelection(name="Removed", entity="body", members=of(removed)),
        NamedSelection(name="Detector", entity="body", members=of([DETECTOR])),
        *(NamedSelection(name=f"Foil {i + 1}", entity="body", members=of([c]))
          for i, c in enumerate(FOILS)),
        NamedSelection(name="Source", entity="vertex", members=[centre]),
    ]  # fmt: skip
    p = Project(name="fng-iter")
    geo = p.add(Geometry(name="FNG", source="fng.step", selections=selections))
    comps = _materials(data / "fng_neutron.xml")
    assign = []
    for m in by_material:
        if m == "void":
            mat = add_library_material(p, "vacuum")
        else:
            rho, basis, fractions = comps[m]
            given = Composition(basis=basis, fractions=fractions)
            density = {"density": Quantity(value=rho, unit="kg/m^3")}
            mat = p.add(Material(name=f"FNG material {m}", composition=given, properties=density))
        assign.append(MaterialAssignment(material=mat.id, selection=f"FNG/Material {m}"))
    one = "dimensionless"
    source = Feature(type="point_source", selection="FNG/Source", values={
        "spectrum": Quantity(value=5, unit=one), "strength": Quantity(value=S, unit="1/s"),
        "axis_x": Quantity(value=0, unit=one), "axis_y": Quantity(value=1, unit=one),
        "axis_z": Quantity(value=0, unit=one)},
        extensions={"openmc": {"source_table": str(data / "source_data.h5")}})  # fmt: skip
    foils = [Feature(type="dosimetry_reaction", selection=f"FNG/Foil {i + 1}",
                     values={"reaction": Quantity(value=NI58_NP, unit=one)})
             for i in range(len(FOILS))]  # fmt: skip
    mesh = p.add(MeshRecipe(name="Tets", element_order=1, global_size=Quantity(value=60,
                            unit="mm"), controls=[SizeControl(selection="FNG/Detector",
                            size=Quantity(value=4, unit="mm"))]))  # fmt: skip
    comp = p.add(Component(
        name="FNG", parts=[PartInstance(name="FNG", geometry=geo.id)], mesh=mesh.id,
        materials=assign, physics=[Physics(type="radiation_transport",
                                           features=[source, *foils])],
    ))  # fmt: skip
    history = "; ".join(f"{t} s at {rate / S:g}" for rate, t in PULSES)
    step = SolveStep(type="irradiation", settings={
        "history": history, "cooling": ", ".join(f"{d} d" for d in DAYS),
        "shutdown_dose": True, "voxel": Quantity(value=20, unit="mm"), "dose": "ambient",
        "activated": "FNG/Activated", "removed": "FNG/Removed", "chain_depth": 4})  # fmt: skip
    study = p.add(Study(name="Campaign 1", component=comp.id, solver="openmc", steps=[step],
                        nuclear_data=NuclearDataChoice(library=LIBRARY, chain=CHAIN),
                        solver_settings={"openmc": {"particles": 500_000, "batches": 20,
                                                    "photon_transport": False}}))  # fmt: skip
    return p, study


def test_campaign_1_dose_and_nickel_foils(tmp_path):
    data = _data()
    p, study = _project(tmp_path, data)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=6 * 3600)
    info = json.loads((tmp_path / "run" / "openmc.json").read_text(encoding="utf-8"))
    print(f"fng: {info['irradiation']}")
    steps = run.results.steps
    # 1. The nickel foils (the transport at full strength: per source neutron)
    base = steps[0].fields
    rate = dict(zip(base["dosimetry_rate"].components, base["dosimetry_rate"].values[0],
                    strict=True))  # fmt: skip
    rel = dict(zip(base["dosimetry_rate_rel_error"].components,
                   base["dosimetry_rate_rel_error"].values[0], strict=True))  # fmt: skip
    ce, sd = [], []
    for i, (meas, theirs) in enumerate(zip(NI_MEASURED, NI_PETERSON, strict=True)):
        (name,) = [k for k in rate if k.endswith(f"Foil {i + 1}")]
        got = rate[name] / S * 1e24  # per target atom per s -> per cm^3 per source at 1/b-cm
        print(
            f"fng: foil {i + 1} Ni-58(n,p) {got:.3e} (+/- {rel[name]:.1%}), measured "
            f"{meas:.3e} (C/E {got / meas:.3f}), Peterson {theirs:.3e} ({got / theirs:.3f})"
        )
        # foils of a fraction of a cm^3: their own statistics (6-14 % at 1e7 neutrons)
        assert got == pytest.approx(meas, rel=0.15 + 3 * rel[name])
        ce.append(got / meas)
        sd.append(rel[name] * got / meas)
    weight = 1 / np.array(sd) ** 2
    mean, spread = float((np.array(ce) * weight).sum() / weight.sum()), weight.sum() ** -0.5
    theirs = float(np.mean(np.divide(NI_PETERSON, NI_MEASURED)))  # the same library's
    print(f"fng: foils' C/E by their errors {mean:.3f} +/- {spread:.3f} (Peterson's "
          f"{theirs:.3f})")  # fmt: skip
    assert abs(mean - theirs) < 0.05 + 3 * spread
    # 2. The dose in the counter: its elements' H*(10) rates, volume-weighted
    mesh = run.mesh
    vol = {}
    for b in (b for b in mesh.blocks if b.dim == 3):
        xyz = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        vol.update(zip(b.ids.tolist(), np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6,
                       strict=True))  # fmt: skip
    counter = {int(i) for b in mesh.groups["FNG/Detector"].blocks(mesh) for i in b.ids}
    cooling = steps[-len(DAYS) :]
    assert [s.value for s in cooling] == pytest.approx(
        [sum(t for _, t in PULSES) + d * 86400.0 for d in DAYS]
    )
    for day, step, meas, theirs in zip(DAYS, cooling, MEASURED, PETERSON, strict=True):
        f, e = step.fields["dose_rate"], step.fields["dose_rate_rel_error"]
        w = np.array([vol[int(i)] if int(i) in counter else 0.0 for i in f.ids])
        dose = float((f.values[:, 0] * w).sum() / w.sum())
        err = float(np.median(e.values[w > 0, 0]))  # its voxels' (they share them)
        print(f"fng: {day:2d} d: {dose:.3e} Sv/h (voxels +/- {err:.1%}), measured {meas:.3e} "
              f"(C/E {dose / meas:.3f}), Peterson {theirs:.3e} ({dose / theirs:.3f})")  # fmt: skip
        assert 0.75 < dose / meas < 1.5
        assert dose == pytest.approx(theirs, rel=0.15)
