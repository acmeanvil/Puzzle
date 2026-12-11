"""Activation and shutdown dose on OpenMC (ADR 0112 step 5), against closed forms.

A 10 mm sphere of Fe-56, diluted a thousandfold, in a vacuum room 400 mm across, a 14.1 MeV
point source of 1e12 n/s at its centre (the sphere cut in octants so a vertex sits there),
irradiated for an hour and left to cool for an hour.

1. Activation. Fe-56(n,p) makes Mn-56 (2.58 h), which carries all but some 1e-3 of the
   activity an hour on (Fe-55 from (n,2n) lives years). Each neutron crosses the dilute
   sphere once, its track length the radius, so the Mn-56 made per second is n sigma S R
   and its activity n sigma S R (1 - exp(-lambda T)) exp(-lambda t): sigma from FENDL-3.2c's
   own file at 14.1 MeV, lambda and the decay data from the chain.
2. Shutdown dose. The Mn-56 decay photons leave the dilute sphere unscattered, so in the
   room the effective dose rate (ICRP-116, AP) is A sum_i y_i h(E_i) / (4 pi r^2), each
   voxel's the average of 1/(4 pi r^2) over it; voxels 100 mm or more from the centre,
   where the sphere is a point to 0.2 %. The lines and coefficients come from OpenMC's own
   data through a script of their own (`openmc_decay_reference.py`), not the job.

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
R, ROOM = 0.01, 0.2  # m: the sphere's radius, the room's half-width
RHO = 7.874  # kg/m^3: iron at a thousandth of its density
S, E = 1e12, 14.1e6
CHAIN = "chain-tendl-2025-fns"


def _needs():
    for lib in ("fendl-3.2c", CHAIN):
        if nuclear_data.get(lib) is None:
            pytest.skip(f"{lib} not installed")


def _sigma_np() -> float:
    """Fe-56(n,p) at E from FENDL-3.2c's HDF5 (b)."""
    import h5py

    root = Path(nuclear_data.get("fendl-3.2c").cross_sections).parent
    with h5py.File(root / "neutron" / "Fe56.h5") as f:
        g = f["Fe56"]
        grid = g["energy/294K"][()]
        xs = g["reactions/reaction_103/294K/xs"]
        first = int(xs.attrs.get("threshold_idx", 0))
        values = xs[()]
        return float(np.interp(E, grid[first : first + len(values)], values))


def _reference(tmp_path) -> dict:
    """Mn-56's decay data and the dose per line, from OpenMC's own data in its runtime."""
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


def _project(tmp_path):
    path = tmp_path / "room.step"
    with gmsh_session("activation"):
        occ = gmsh.model.occ
        parts = []
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    ball = occ.addSphere(0, 0, 0, R)
                    box = occ.addBox(0, 0, 0, sx * 2 * R, sy * 2 * R, sz * 2 * R)
                    parts += occ.intersect([(3, ball)], [(3, box)])[0]
        room = occ.addBox(-ROOM, -ROOM, -ROOM, 2 * ROOM, 2 * ROOM, 2 * ROOM)
        occ.fragment([(3, room)], parts)
        occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    iron = [b.name for b in model.of_dim(3) if max(abs(c) for c in b.bbox) < 1.5 * R]
    room = [b.name for b in model.of_dim(3) if b.name not in iron]
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    p = Project(name="activation")
    geo = p.add(Geometry(name="Room", source="room.step", selections=[
        NamedSelection(name="Iron", entity="body", members=iron),
        NamedSelection(name="Air", entity="body", members=room),
        NamedSelection(name="Centre", entity="vertex", members=[centre]),
    ]))  # fmt: skip
    fe = p.add(
        Material(
            name="Fe-56, diluted",
            properties={"density": Quantity(value=RHO, unit="kg/m^3")},
            composition=Composition(basis="atom", fractions={"Fe56": 1.0}),
        )
    )
    vacuum = add_library_material(p, "vacuum")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=40, unit="mm")))  # fmt: skip
    source = Feature(type="point_source", selection="Room/Centre", values={
        "spectrum": Quantity(value=0, unit="dimensionless"),
        "E": Quantity(value=E, unit="eV"), "strength": Quantity(value=S, unit="1/s")})  # fmt: skip
    comp = p.add(Component(
        name="Room", parts=[PartInstance(name="Room", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=fe.id, selection="Room/Iron"),
                   MaterialAssignment(material=vacuum.id, selection="Room/Air")],
        physics=[Physics(type="radiation_transport", features=[source])],
    ))  # fmt: skip
    step = SolveStep(type="irradiation", settings={
        "history": "1 h at 1", "cooling": "1 h", "shutdown_dose": True,
        "voxel": Quantity(value=40, unit="mm")})  # fmt: skip
    study = p.add(Study(name="Activation", component=comp.id, solver="openmc", steps=[step],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c", chain=CHAIN),
                        solver_settings={"openmc": {"particles": 100_000, "batches": 10,
                                                    "photon_transport": False}}))  # fmt: skip
    return p, study


def test_mn56_activity_and_its_dose_after_an_hour(tmp_path):
    _needs()
    ref = _reference(tmp_path)
    p, study = _project(tmp_path)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=7200)
    steps = run.results.steps
    times = [s.value for s in steps]
    print(f"openmc: steps at {times} s")
    assert times == pytest.approx([0.0, 3600.0, 7200.0])
    facets = json.loads((tmp_path / "run" / "dagmc" / "facets.json").read_text(encoding="utf-8"))
    volume = sum(v["faceted_m3"] for v in facets["volumes"] if "Room/Iron" in v["groups"])
    track = (3 * volume / (4 * np.pi)) ** (1 / 3) * 100  # cm
    n = RHO / 1000 / FE56 * AVOGADRO  # atoms per cm^3 (g/cm^3: kg/m^3 / 1000)
    lam, sigma = ref["decay_constant"], _sigma_np()
    mesh = run.mesh
    centroid, vol = {}, {}
    for b in (b for b in mesh.blocks if b.dim == 3):
        xyz = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        centroid.update(zip(b.ids.tolist(), xyz.mean(axis=1), strict=True))
        vol.update(zip(b.ids.tolist(), np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6,
                       strict=True))  # fmt: skip
    iron = {int(i) for b in mesh.groups["Room/Iron"].blocks(mesh) for i in b.ids}
    made = n * sigma * 1e-24 * S * track  # Mn-56 per second
    for step, cooled in ((steps[1], 0.0), (steps[2], 3600.0)):
        want = made * (1 - np.exp(-lam * 3600.0)) * np.exp(-lam * cooled)
        got = step.fields["total_activity"].values[0, 0]
        print(f"openmc: activity {cooled:.0f} s after shutdown {got:.5g} Bq, Mn-56 alone "
              f"{want:.5g} Bq ({got / want - 1:+.3%})")  # fmt: skip
        assert got == pytest.approx(want, rel=0.01)
        # each iron element's own activity (Bq/m3, its region's over its ray-traced volume)
        # times its volume, summed: the whole, to the tets' and rays' volumes
        act = step.fields["activity"]
        held = sum(a * vol[int(i)] for i, a in zip(act.ids, act.values[:, 0], strict=True)
                   if int(i) in iron)  # fmt: skip
        # the straight-sided tets of a coarsely meshed sphere hold less than the sphere: the
        # activity per m^3 is the body's, so the sum falls short by just that much
        tets = sum(vol[i] for i in iron) / volume
        print(f"openmc: iron elements' activity x volume {held / got - 1:+.2%} of the total; "
              f"the tets hold {tets - 1:+.2%} of the faceted volume")  # fmt: skip
        assert held == pytest.approx(got * tets, rel=0.02)
        heat = step.fields["total_decay_heat"].values[0, 0]
        print(f"openmc: decay heat {heat:.4g} W, {heat / got / 1.602176634e-19 / 1e6:.4f} MeV "
              f"per decay (Mn-56: {ref['decay_energy_eV'] / 1e6:.4f})")  # fmt: skip
    # The dose in the room an hour after shutdown
    dose = steps[2].fields["dose_rate"]
    rel = steps[2].fields["dose_rate_rel_error"]
    activity = steps[2].fields["total_activity"].values[0, 0]
    per_fluence = sum(
        y * h for y, h in zip(ref["per_decay"], ref["dose_pSv_cm2"], strict=True)
    )  # pSv cm^2 per decay
    lo, width = -ROOM * 100, 40 / 10  # cm: the voxels as the job laid them (40 mm)
    rng = np.random.default_rng(3)
    ratios = []
    for i, value, err in zip(dose.ids, dose.values[:, 0], rel.values[:, 0], strict=True):
        c = centroid[int(i)] * 100
        if np.linalg.norm(c) < 10.0:
            continue
        cell = np.floor((c - lo) / width)
        points = lo + (cell + rng.random((4000, 3))) * width
        mean = float(np.mean(1 / (4 * np.pi * (points**2).sum(axis=1))))  # 1/cm^2
        want = activity * per_fluence * mean * 1e-12 * 3600  # Sv/h
        assert value == pytest.approx(want, rel=0.05 + 4 * err), (c, value, want)
        ratios.append(value / want - 1)
    print(f"openmc: dose rate in {len(ratios)} room elements: mean {np.mean(ratios):+.3%}, "
          f"spread {np.std(ratios):.2%} from A sum y h / (4 pi r^2); {per_fluence:.4g} pSv "
          f"cm^2 per decay")  # fmt: skip
    assert len(ratios) > 50 and abs(np.mean(ratios)) < 0.01
