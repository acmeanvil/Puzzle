"""FENDL-3.2c against TENDL-2025 on one blanket (ADR 0112 step 4, decision 2's "libraries
side by side").

A spherical blanket about a 14.1 MeV point source: a vacuum cavity (in octants, a vertex
at the centre for the source), a 10 mm first wall of iron and chromium-52, 50 mm of
beryllium (80 % packed) and 300 mm of Li2O (60 % Li-6, 60 % packed). Every composition is
written in nuclides, so both libraries read the same ones: Fe-54, 56, 57, 58, Cr-52, Be-9,
Li-6, Li-7, O-16 (TENDL-2025 installed per nuclide: `puzzle nuclear-data install
tendl-2025 --nuclides Fe54,Fe56,Fe57,Fe58,Cr52,Li6,Li7,O16,Be9`). Photons off: the fill
carries neutron data only.

The same model runs twice, on each library, and `post.library_compare` sets every
global result with an error side by side: the tritium breeding ratio, each body's
heating, tritons, and dpa, helium and hydrogen. A difference is significant beyond three
times the runs' combined uncertainty.

1. The blanket. TENDL-2025's Li-6 has no Li-6(n,t) reaction at all (step 4 found it: its
   resonances are elastic and capture only, no MT 105 in the file), so on TENDL the
   breeder makes no tritium: checked as the gap it is, with the run's warning
   (`nuclear_data.choice.KNOWN_GAPS`).
2. The first wall alone, a 100 mm Fe-Cr shell: the structural evaluations compared, each
   result within 25 % (more would be a missing or misread reaction). The differences are
   reported, not judged: see the verification page, Radiation transport.
"""

import json

import gmsh
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import gmsh_session, import_step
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
from puzzle.model.schema import Composition, NuclearDataChoice
from puzzle.post.library_compare import compare
from puzzle.solve import run_study

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

NUCLIDES = ["Fe54", "Fe56", "Fe57", "Fe58", "Cr52", "Be9", "Li6", "Li7", "O16"]
BLANKET = {"cavity": 0.20, "wall": 0.21, "multiplier": 0.26, "breeder": 0.56}  # m, outer
WALL = {"cavity": 0.20, "wall": 0.30}
FE = {"Fe54": 0.05845, "Fe56": 0.91754, "Fe57": 0.02119, "Fe58": 0.00282}
MATERIALS = {
    "wall": ("Fe-Cr steel", 7800.0, {**{k: 0.88 * v for k, v in FE.items()}, "Cr52": 0.12}),
    "multiplier": ("Beryllium, 80 % packed", 1480.0, {"Be9": 1.0}),
    "breeder": ("Li2O, 60 % Li-6, 60 % packed", 1206.0,
                {"Li6": 0.4, "Li7": 2 / 3 - 0.4, "O16": 1 / 3}),
}  # fmt: skip
LIBRARIES = ("fendl-3.2c", "tendl-2025")


def _needs():
    for lib in LIBRARIES:
        if nuclear_data.get(lib) is None:
            pytest.skip(f"{lib} not installed")
    lacking = nuclear_data.coverage("tendl-2025", NUCLIDES)["missing"]
    if lacking:
        pytest.skip(f"tendl-2025 lacks {', '.join(lacking)}: puzzle nuclear-data install "
                    f"tendl-2025 --nuclides {','.join(NUCLIDES)}")  # fmt: skip


def _blanket(tmp_path, radii):
    path = tmp_path / "blanket.step"
    with gmsh_session("blanket"):
        occ = gmsh.model.occ
        parts = []
        r = radii["cavity"]
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    ball = occ.addSphere(0, 0, 0, r)
                    box = occ.addBox(0, 0, 0, sx * 2 * r, sy * 2 * r, sz * 2 * r)
                    parts += occ.intersect([(3, ball)], [(3, box)])[0]
        inner = r
        for name in list(radii)[1:]:
            outer = radii[name]
            parts += occ.cut([(3, occ.addSphere(0, 0, 0, outer))],
                             [(3, occ.addSphere(0, 0, 0, inner))])[0]  # fmt: skip
            inner = outer
        occ.fragment(parts[:1], parts[1:])
        occ.synchronize()
        gmsh.write(str(path))
    return import_step(path)


def _project(tmp_path, library: str, radii: dict):
    model = _blanket(tmp_path, radii)
    by = {}
    for b in model.of_dim(3):
        r = max(abs(c) for c in b.bbox)
        name = min(radii, key=lambda k: abs(radii[k] - r))
        by.setdefault(name.capitalize(), []).append(b.name)
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    p = Project(name="blanket")
    geo = p.add(Geometry(name="Blanket", source="blanket.step", selections=[
        *(NamedSelection(name=k, entity="body", members=m) for k, m in by.items()),
        NamedSelection(name="Centre", entity="vertex", members=[centre]),
    ]))  # fmt: skip
    assign = [MaterialAssignment(material=add_library_material(p, "vacuum").id,
                                 selection="Blanket/Cavity")]  # fmt: skip
    for key, (name, rho, fractions) in MATERIALS.items():
        if key not in radii:
            continue
        mat = p.add(Material(name=name, properties={"density": Quantity(value=rho,
                             unit="kg/m^3")}, composition=Composition(basis="atom",
                             fractions=fractions)))  # fmt: skip
        assign.append(MaterialAssignment(material=mat.id,
                                         selection=f"Blanket/{key.capitalize()}"))  # fmt: skip
    mesh = p.add(MeshRecipe(name="Tets", element_order=1, curvature_points=24,
                            global_size=Quantity(value=40, unit="mm")))  # fmt: skip
    source = Feature(type="point_source", selection="Blanket/Centre", values={
        "spectrum": Quantity(value=0, unit="dimensionless"),
        "E": Quantity(value=14.1, unit="MeV"), "strength": Quantity(value=1e18, unit="1/s"),
    })  # fmt: skip
    comp = p.add(Component(
        name="Blanket", parts=[PartInstance(name="Blanket", geometry=geo.id)], mesh=mesh.id,
        materials=assign, physics=[Physics(type="radiation_transport", features=[source])],
    ))  # fmt: skip
    study = p.add(Study(name="Blanket", component=comp.id, solver="openmc",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library=library),
                        solver_settings={"openmc": {"particles": 100_000, "batches": 10,
                                                    "photon_transport": False}}))  # fmt: skip
    return p, study


def _both(tmp_path, radii) -> tuple[list, dict]:
    """The model on each library: the comparison's rows, and each run."""
    fields, runs = {}, {}
    for lib in LIBRARIES:
        folder = tmp_path / lib
        folder.mkdir()
        p, study = _project(folder, lib, radii)
        run = run_study(p, study.id, folder, folder / "run", timeout_s=3600)
        info = json.loads((folder / "run" / "openmc.json").read_text(encoding="utf-8"))
        assert [x["id"] for x in info["libraries"]] == [lib]  # it read its own library
        fields[lib], runs[lib] = run.results.steps[0].fields, run
    rows = compare(*(fields[lib] for lib in LIBRARIES))
    print(f"openmc: {LIBRARIES[0]} -> {LIBRARIES[1]}, {len(rows)} results compared:")
    for row in rows:
        print("openmc:   " + row.words())
    return rows, runs


def test_tendl_breeds_nothing_in_lithium(tmp_path):
    _needs()
    rows, runs = _both(tmp_path, BLANKET)
    said = [getattr(e, "code", None) for e in runs["tendl-2025"].events]
    assert "nuclear_data_gap" in said and "nuclear_data_gap" not in [
        getattr(e, "code", None) for e in runs["fendl-3.2c"].events]  # fmt: skip
    (tbr,) = [r for r in rows if r.field == "tritium_breeding_ratio"]
    breeder = next(r for r in rows if r.field == "body_tritium_production"
                   and r.component == "Blanket/Breeder")  # fmt: skip
    assert tbr.a > 0.5 and breeder.b < 0.01 * breeder.a, (tbr.words(), breeder.words())


def test_fendl_against_tendl_on_a_steel_wall(tmp_path):
    _needs()
    rows, _ = _both(tmp_path, WALL)
    names = {r.field for r in rows}
    assert {"body_nuclear_heating", "body_dpa_rate", "body_helium_production",
            "body_hydrogen_production"} <= names  # fmt: skip
    for row in rows:
        if row.a:
            assert abs(row.difference) < 0.25, row.words()
