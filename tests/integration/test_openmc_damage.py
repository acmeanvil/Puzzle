"""Radiation damage and gas on OpenMC (ADR 0112 step 4): dpa, helium and hydrogen in iron.

1. A thin target against the library's own cross sections. A 10 mm sphere of iron
   diluted a millionfold, a 14.1 MeV point source at its centre (the sphere cut in
   octants so a vertex sits there): every neutron crosses it once, uncollided, so its
   track length per source neutron is the radius and each body average is exact:
       dpa per atom per second = S x 0.8 sigma_D / (2 E_d) x R / V
   with sigma_D the damage energy cross section (MT 444, eV b), and helium (MT 206 + 207)
   and hydrogen (MT 203 + 204 + 205) the same with their production cross sections,
   read here from FENDL-3.2c's HDF5 files at 14.1 MeV for natural iron (OpenMC's
   abundances), E_d 40 eV (ASTM E521). R and V are the faceted sphere's.
2. The same sphere at iron's density, its threshold set on the material (40 eV): each
   element's dpa, helium and hydrogen times its atoms, summed, against the body's average
   times the faceted body's atoms (collision estimator on the tets against track length
   in the faceted body). Per atom the two differ by the tets' volume against the
   facets' (straight-sided tets lose ~1.5 % of a 10 mm sphere at 2.5 mm); in total
   only by what happens in that sliver, which the tets don't hold.

Measured 2026-12-09 (Puzzle's image of OpenMC 0.15.3, FENDL-3.2c): see the verification
page, Radiation transport.
"""

import json
from pathlib import Path

import gmsh
import numpy as np
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import gmsh_session, import_step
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
from puzzle.solve import run_study

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

AVOGADRO = 6.02214076e23
R = 0.01  # m
E = 14.1e6  # eV
S = 1e14  # 1/s
RHO = 7874.0  # kg/m^3
FE = {"Fe54": 0.05845, "Fe56": 0.91754, "Fe57": 0.02119, "Fe58": 0.00282}  # OpenMC's
MASS = {"Fe54": 53.9396090, "Fe56": 55.9349363, "Fe57": 56.9353928, "Fe58": 57.9332744}
MT = {"damage": [444], "helium": [206, 207], "hydrogen": [203, 204, 205]}
ED = 40.0  # eV


def _sigma(library) -> dict[str, float]:
    """Natural iron's cross sections at E from the library's HDF5 (b; eV b for damage)."""
    import h5py

    root = Path(library.cross_sections).parent
    out = dict.fromkeys(MT, 0.0)
    for nuc, share in FE.items():
        with h5py.File(root / "neutron" / f"{nuc}.h5") as f:
            g = f[nuc]
            grid = g["energy/294K"][()]
            for key, mts in MT.items():
                for mt in mts:
                    name = f"reaction_{mt:03d}"
                    if name not in g["reactions"]:
                        continue
                    xs = g["reactions"][name]["294K/xs"]
                    first = int(xs.attrs.get("threshold_idx", 0))
                    values = xs[()]
                    out[key] += share * float(np.interp(E, grid[first:first + len(values)],
                                                        values))  # fmt: skip
    return out


def _project(tmp_path, dilute: float, threshold: bool):
    library = nuclear_data.get("fendl-3.2c")
    if library is None:
        pytest.skip("fendl-3.2c not installed")
    path = tmp_path / "ball.step"
    with gmsh_session("iron-ball"):
        occ = gmsh.model.occ
        parts = []
        for sx in (-1, 1):  # octants: a vertex at the centre for the source
            for sy in (-1, 1):
                for sz in (-1, 1):
                    ball = occ.addSphere(0, 0, 0, R)
                    box = occ.addBox(0, 0, 0, sx * 2 * R, sy * 2 * R, sz * 2 * R)
                    parts += occ.intersect([(3, ball)], [(3, box)])[0]
        occ.fragment(parts[:1], parts[1:])
        occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    p = Project(name="iron")
    geo = p.add(Geometry(name="Ball", source="ball.step", selections=[
        NamedSelection(name="Iron", entity="body", members=[b.name for b in model.of_dim(3)]),
        NamedSelection(name="Centre", entity="vertex", members=[centre]),
    ]))  # fmt: skip
    props = {"density": Quantity(value=RHO * dilute, unit="kg/m^3")}
    if threshold:
        props["displacement_threshold"] = Quantity(value=ED, unit="eV")
    iron = p.add(
        Material(
            name="Iron",
            properties=props,
            composition=Composition(basis="atom", fractions={"Fe": 1.0}),
        )
    )
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=2.5, unit="mm")))  # fmt: skip
    source = Feature(type="point_source", selection="Ball/Centre", values={
        "spectrum": Quantity(value=0, unit="dimensionless"),
        "E": Quantity(value=E, unit="eV"), "strength": Quantity(value=S, unit="1/s"),
    })  # fmt: skip
    comp = p.add(Component(
        name="Ball", parts=[PartInstance(name="Ball", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=iron.id, selection="Ball/Iron")],
        physics=[Physics(type="radiation_transport", features=[source])],
    ))  # fmt: skip
    settings = {"particles": 100_000, "batches": 10, "photon_transport": False}
    study = p.add(Study(name="Damage", component=comp.id, solver="openmc",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
                        solver_settings={"openmc": settings}))  # fmt: skip
    return p, study, library


def _body(fields, key):
    (value,) = fields[key].values[0]
    (rel,) = fields[f"{key}_rel_error"].values[0]
    return float(value), float(rel)


def test_dpa_helium_and_hydrogen_in_a_thin_iron_target(tmp_path):
    p, study, library = _project(tmp_path, dilute=1e-6, threshold=False)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    fields = run.results.steps[0].fields
    facets = json.loads((tmp_path / "run" / "dagmc" / "facets.json").read_text(encoding="utf-8"))
    volume = sum(v["faceted_m3"] for v in facets["volumes"]) * 1e6  # cm^3
    track = (3 * volume / (4 * np.pi)) ** (1 / 3)  # cm: the faceted sphere's radius
    sigma = _sigma(library)
    per_atom = S * 1e-24 * track / volume  # per b of cross section, per atom per second
    want = {
        "body_dpa_rate": 0.8 * sigma["damage"] / (2 * ED) * per_atom,
        "body_helium_production": sigma["helium"] * per_atom * 1e6,
        "body_hydrogen_production": sigma["hydrogen"] * per_atom * 1e6,
    }
    print(f"openmc: iron at 14.1 MeV (FENDL-3.2c): NRT dpa cross section "
          f"{0.8 * sigma['damage'] / (2 * ED):.1f} b, helium {sigma['helium'] * 1e3:.2f} mb, "
          f"hydrogen {sigma['hydrogen'] * 1e3:.2f} mb")  # fmt: skip
    for key, expected in want.items():
        got, rel = _body(fields, key)
        print(f"openmc: {key} {got:.5g} against {expected:.5g}: {got / expected - 1:+.2e} "
              f"(+/- {rel:.1e})")  # fmt: skip
        assert got == pytest.approx(expected, rel=2e-3 + 4 * rel), key


def test_the_elements_sum_to_the_body_in_solid_iron(tmp_path):
    p, study, _ = _project(tmp_path, dilute=1.0, threshold=True)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    fields = run.results.steps[0].fields
    facets = json.loads((tmp_path / "run" / "dagmc" / "facets.json").read_text(encoding="utf-8"))
    faceted = sum(v["faceted_m3"] for v in facets["volumes"])
    mesh = run.mesh
    vol = {}
    for b in (b for b in mesh.blocks if b.dim == 3):
        xyz = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        vol.update(zip(b.ids.tolist(), np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6,
                       strict=True))  # fmt: skip
    n = RHO / 1000 / sum(FE[k] * MASS[k] for k in FE) * AVOGADRO * 1e6  # atoms per m^3
    for key in ("dpa_rate", "helium_production", "hydrogen_production"):
        f, rel = fields[key], fields[f"{key}_rel_error"]
        v = np.array([vol[int(i)] for i in f.ids])
        per_element = f.values[:, 0] * v * n  # per second, over each element's atoms
        total = float(per_element.sum())
        err = float(np.sqrt(((per_element * rel.values[:, 0]) ** 2).sum())) / total
        body, body_rel = _body(fields, f"body_{key}")
        whole = body * n * faceted  # the body's own total per second
        print(f"openmc: solid iron {key}: elements' total {total / whole - 1:+.2%} from the "
              f"body's (+/- {err:.2%} and {body_rel:.2%}); tets hold "
              f"{sum(vol.values()) / faceted - 1:+.2%} of the faceted volume")  # fmt: skip
        assert total == pytest.approx(whole, rel=4 * np.hypot(err, body_rel) + 0.005)
