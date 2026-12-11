"""An irradiation's options on OpenMC (ADR 0112, FNG-ITER's needs), against closed forms.

Three spheres of Fe-56 diluted a thousandfold (10 mm radius) in a vacuum room 300 mm
across, made of eight octant boxes so a vertex sits at the centre for the source:

- A at (12, 100, 12) mm and C at (50, 85, 12) mm, both inside the source's cone;
- B at (12, -100, 12) mm, behind it.

The source is tabulated (spectrum 5): neutrons of 14.0 to 14.2 MeV, uniform in cos(theta)
within 0.8 rad of +y and none elsewhere, 1e12 n/s. An hour's irradiation, an hour's
cooling, with:

- `activated` the three spheres: the activation mesh spans their box alone, so the room's
  elements outside it have no activity or dose;
- `removed` sphere C, taken out at shutdown: activated, but no source of decay photons;
- `chain_depth` 2: the chain cut to what Fe-56 reaches in two steps;
- `dose` "ambient": H*(10), ICRP-74.

1. Activation. Each neutron crosses a dilute sphere at most once, so a sphere wholly in the
   cone makes n sigma (S / Omega) I Mn-56 per second, Omega = 2 pi (1 - cos 0.8) the
   cone's solid angle and I the integral of 1/r^2 over the sphere (its chords over solid
   angle), sigma averaged over the band from FENDL-3.2c's own file. B, outside the cone,
   makes none.
2. Dose. With C gone, the decay photons are A's alone: in the box, A sum_i y_i h10(E_i)
   times the average of 1/(4 pi |x - p|^2) over each voxel's points x and the sphere's
   points p, the lines and H*(10) from OpenMC's own data and ICRP-74 through a script of
   their own (`openmc_decay_reference.py`).

Measured 2026-12-10 (Puzzle's image of OpenMC 0.15.3, FENDL-3.2c, chain-tendl-2025-fns):
see the verification page, Radiation transport.
"""

import json
import shutil
from pathlib import Path

import gmsh
import numpy as np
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
from puzzle.solve import run_study

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

AVOGADRO = 6.02214076e23
FE56 = 55.9349363  # g/mol
R, ROOM = 0.01, 0.15  # m: each sphere's radius, the room's half-width
RHO = 7.874  # kg/m^3: iron at a thousandth of its density
S, CONE, BAND = 1e12, 0.8, (14.0e6, 14.2e6)  # n/s, rad, eV
CENTRES = {"A": (0.012, 0.100, 0.012), "B": (0.012, -0.100, 0.012), "C": (0.050, 0.085, 0.012)}
CHAIN = "chain-tendl-2025-fns"
VOXEL = 0.005  # m


def _needs():
    for lib in ("fendl-3.2c", CHAIN):
        if nuclear_data.get(lib) is None:
            pytest.skip(f"{lib} not installed")


def _sigma_np() -> float:
    """Fe-56(n,p) averaged over the band (uniform in energy), from FENDL-3.2c's HDF5 (b)."""
    import h5py

    root = Path(nuclear_data.get("fendl-3.2c").cross_sections).parent
    with h5py.File(root / "neutron" / "Fe56.h5") as f:
        g = f["Fe56"]
        grid = g["energy/294K"][()]
        xs = g["reactions/reaction_103/294K/xs"]
        first = int(xs.attrs.get("threshold_idx", 0))
        values = xs[()]
        e = np.linspace(*BAND, 2001)
        return float(np.interp(e, grid[first : first + len(values)], values).mean())


def _chords(d: float, r: float) -> float:
    """The integral of 1/|x|^2 over a sphere of radius r at distance d from the origin:
    its chords over the solid angle it covers (cm)."""
    from scipy.integrate import quad

    alpha = np.arcsin(r / d)
    return quad(lambda t: 2 * np.pi * np.sin(t) * 2 * np.sqrt(max(r**2 - (d * np.sin(t)) ** 2,
                                                                0.0)), 0, alpha)[0]  # fmt: skip


def _reference(tmp_path) -> dict:
    from puzzle.nuclear_data import process

    folder = tmp_path / "reference"
    folder.mkdir()
    chain = sorted(Path(nuclear_data.get(CHAIN).path).glob("*.xml"))[0]
    shutil.copy2(chain, folder / "chain.xml")
    script = folder / "openmc_decay_reference.py"
    shutil.copy2(Path(__file__).with_name(script.name), script)
    run = process.runner()
    return process.run_script(run, script, [run.path(folder / "chain.xml", folder), "Mn56"],
                              folder)  # fmt: skip


def _table(path: Path) -> Path:
    import h5py

    with h5py.File(path, "w") as h5:
        h5["energy_bins"] = np.array(BAND)
        h5["theta_bins"] = np.array([0.0, CONE, np.pi])
        h5["yields"] = np.array([[1.0], [0.0]])  # all within the cone
    return path


def _project(tmp_path):
    path = tmp_path / "room.step"
    with gmsh_session("options"):
        occ = gmsh.model.occ
        boxes = [occ.addBox(0, 0, 0, sx * ROOM, sy * ROOM, sz * ROOM)
                 for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]  # fmt: skip
        balls = [occ.addSphere(*c, R) for c in CENTRES.values()]
        occ.fragment([(3, b) for b in boxes], [(3, b) for b in balls])
        occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    by = {k: [] for k in CENTRES}
    room = []
    for b in model.of_dim(3):
        mid = np.add(b.bbox[:3], b.bbox[3:]) / 2
        near = [k for k, c in CENTRES.items() if np.linalg.norm(mid - c) < 1e-6]
        (by[near[0]] if near else room).append(b.name)
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    p = Project(name="options")
    geo = p.add(Geometry(name="Room", source="room.step", selections=[
        *(NamedSelection(name=k, entity="body", members=m) for k, m in by.items()),
        NamedSelection(name="Air", entity="body", members=room),
        NamedSelection(name="Centre", entity="vertex", members=[centre]),
    ]))  # fmt: skip
    fe = p.add(Material(name="Fe-56, diluted",
                        properties={"density": Quantity(value=RHO, unit="kg/m^3")},
                        composition=Composition(basis="atom",
                                                fractions={"Fe56": 1.0})))  # fmt: skip
    vacuum = add_library_material(p, "vacuum")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=12, unit="mm")))  # fmt: skip
    one = "dimensionless"
    source = Feature(type="point_source", selection="Room/Centre", values={
        "spectrum": Quantity(value=5, unit=one), "strength": Quantity(value=S, unit="1/s"),
        "axis_x": Quantity(value=0, unit=one), "axis_y": Quantity(value=1, unit=one),
        "axis_z": Quantity(value=0, unit=one)},
        extensions={"openmc": {"source_table": str(_table(tmp_path / "cone.h5"))}})  # fmt: skip
    comp = p.add(Component(
        name="Room", parts=[PartInstance(name="Room", geometry=geo.id)], mesh=mesh.id,
        materials=[*(MaterialAssignment(material=fe.id, selection=f"Room/{k}") for k in by),
                   MaterialAssignment(material=vacuum.id, selection="Room/Air")],
        physics=[Physics(type="radiation_transport", features=[source])],
    ))  # fmt: skip
    step = SolveStep(type="irradiation", settings={
        "history": "1 h at 1", "cooling": "1 h", "shutdown_dose": True,
        "voxel": Quantity(value=VOXEL * 1000, unit="mm"), "dose": "ambient",
        "activated": "Room/A, Room/B, Room/C", "removed": "Room/C", "chain_depth": 2})  # fmt: skip
    study = p.add(Study(name="Options", component=comp.id, solver="openmc", steps=[step],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c", chain=CHAIN),
                        solver_settings={"openmc": {"particles": 200_000, "batches": 10,
                                                    "photon_transport": False}}))  # fmt: skip
    return p, study


def test_a_cone_activates_two_spheres_and_the_one_left_gives_the_dose(tmp_path):
    _needs()
    ref = _reference(tmp_path)
    p, study = _project(tmp_path)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=7200)
    info = json.loads((tmp_path / "run" / "openmc.json").read_text(encoding="utf-8"))
    irr = info["irradiation"]
    print(f"openmc: {irr['voxels']} voxels over {irr['box_cm']} cm, chain cut to "
          f"{irr['chain_reduced']}, dose {irr['dose']}")  # fmt: skip
    assert irr["dose"] == "ambient" and irr["chain_reduced"]["depth"] == 2
    assert irr["chain_reduced"]["nuclides"] < irr["chain_reduced"]["of"]
    steps = run.results.steps
    assert [s.value for s in steps] == pytest.approx([0.0, 3600.0, 7200.0])
    facets = json.loads((tmp_path / "run" / "dagmc" / "facets.json").read_text(encoding="utf-8"))

    def radius(k):  # cm: the faceted sphere's
        v = sum(x["faceted_m3"] for x in facets["volumes"] if f"Room/{k}" in x["groups"])
        return (3 * v / (4 * np.pi)) ** (1 / 3) * 100

    n = RHO / 1000 / FE56 * AVOGADRO  # atoms per cm^3
    lam, sigma = ref["decay_constant"], _sigma_np()
    omega = 2 * np.pi * (1 - np.cos(CONE))
    made = {k: n * sigma * 1e-24 * S / omega
               * _chords(np.linalg.norm(CENTRES[k]) * 100, radius(k))
               for k in ("A", "C")}  # fmt: skip
    build = 1 - np.exp(-lam * 3600.0)
    mesh = run.mesh
    centroid, vol = {}, {}
    for b in (b for b in mesh.blocks if b.dim == 3):
        xyz = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        centroid.update(zip(b.ids.tolist(), xyz.mean(axis=1), strict=True))
        vol.update(zip(b.ids.tolist(), np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6,
                       strict=True))  # fmt: skip
    members = {k: {int(i) for blk in mesh.groups[f"Room/{k}"].blocks(mesh) for i in blk.ids}
               for k in CENTRES}  # fmt: skip
    for step, cooled in ((steps[1], 0.0), (steps[2], 3600.0)):
        want = (made["A"] + made["C"]) * build * np.exp(-lam * cooled)
        got = step.fields["total_activity"].values[0, 0]
        print(f"openmc: activity {cooled:.0f} s after shutdown {got:.5g} Bq, A and C's Mn-56 "
              f"{want:.5g} Bq ({got / want - 1:+.3%})")  # fmt: skip
        assert got == pytest.approx(want, rel=0.015)
        act = step.fields["activity"]
        held = {k: sum(a * vol[int(i)] for i, a in zip(act.ids, act.values[:, 0], strict=True)
                       if int(i) in members[k]) for k in CENTRES}  # fmt: skip
        print(f"openmc: held in A {held['A']:.4g}, B {held['B']:.3g}, C {held['C']:.4g} Bq")
        assert held["B"] < 1e-4 * held["A"]  # behind the cone: nothing
        assert held["C"] / held["A"] == pytest.approx(made["C"] / made["A"], rel=0.03)
    # Only elements in the spheres' box have activation and dose
    lo, hi = (np.asarray(b) / 100 for b in irr["box_cm"])  # m: the spheres' faceted box
    assert lo == pytest.approx(np.min([np.subtract(c, R) for c in CENTRES.values()], axis=0),
                               abs=2e-4)  # fmt: skip
    dose = steps[2].fields["dose_rate"]
    rel = steps[2].fields["dose_rate_rel_error"]
    inside = {int(i) for i, c in centroid.items() if np.all((c >= lo) & (c <= hi))}
    assert set(dose.ids.tolist()) == inside and 0 < len(inside) < len(centroid)
    assert set(steps[2].fields["activity"].ids.tolist()) == inside
    assert len(steps[2].fields["neutron_fluence"].ids) == len(centroid)  # the whole model's
    # The dose an hour after shutdown: A's photons alone (C removed, B never activated)
    activity = made["A"] * build * np.exp(-lam * 3600.0)
    per_fluence = sum(y * h for y, h in zip(ref["per_decay"], ref["h10_pSv_cm2"], strict=True))
    box_lo = np.asarray(irr["box_cm"][0])
    width = (np.asarray(irr["box_cm"][1]) - box_lo) / np.asarray(irr["voxels"])
    rng = np.random.default_rng(5)
    a_cm, r_a = np.asarray(CENTRES["A"]) * 100, radius("A")
    ratios = []
    for i, value, err in zip(dose.ids, dose.values[:, 0], rel.values[:, 0], strict=True):
        c = centroid[int(i)] * 100
        if np.linalg.norm(c - a_cm) < 3.0 or int(i) in members["A"]:
            continue
        cell = np.floor((c - box_lo) / width)
        x = box_lo + (cell + rng.random((6000, 3))) * width
        u = rng.normal(size=(6000, 3))
        p = a_cm + u / np.linalg.norm(u, axis=1)[:, None] * r_a * rng.random((6000, 1)) ** (1 / 3)
        mean = float(np.mean(1 / (4 * np.pi * ((x - p) ** 2).sum(axis=1))))  # 1/cm^2
        want = activity * per_fluence * mean * 1e-12 * 3600  # Sv/h
        assert value == pytest.approx(want, rel=0.08 + 4 * err), (c, value, want)
        ratios.append((value / want - 1, err))
    diff, err = np.array(ratios).T
    weight = 1 / np.maximum(err, 1e-3) ** 2  # 5 mm voxels: some 6 % each, the far ones more
    mean = float((diff * weight).sum() / weight.sum())
    print(f"openmc: H*(10) rate in {len(diff)} elements: mean {diff.mean():+.3%} (by their errors "
          f"{mean:+.3%}), spread {diff.std():.2%} from A's alone; {per_fluence:.4g} pSv cm^2 "
          "per decay")  # fmt: skip
    assert len(diff) > 30 and abs(mean) < 0.02
