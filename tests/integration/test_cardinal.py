"""Cardinal through Puzzle (ADR 0112 step 6): OpenMC and MOOSE's heat conduction in one
run, the transport's heating into the heat and the temperature back.

1. Step 3's shield slab, one way: a steel slab 50 mm thick along x and 200 x 200 mm
   across, held at T0 on x = 0 and insulated elsewhere, a 14.1 MeV point source of 1e16
   n/s at a corner of its far face; with the temperature feedback off Cardinal is route
   A's chain in one run, so the far face's mean temperature must be, exactly (constant k),
       T_far = T0 + (1 / (k A)) * integral of q x dV,
   q as Cardinal tallied it (`test_nuclear_heating_transfer.py`'s check, 2 %).
2. The same with the feedback on: the steel's temperature changes its cross sections by
   little at a few kelvin (Doppler broadening in iron), so the heating and the far face's
   temperature stay within the statistics of the one-way run.
3. Heat, structure and transport together: the slab with solid mechanics joined to the
   heat by thermal expansion, its cold face held along x only and its faces y = 0 and
   z = 0 along y and z (rollers: MOOSE's mesh carries no vertex groups, so step 3's two
   corners aren't available). x e_x, y e_y and z e_z are each admissible virtual
   displacements, so the volume integrals of sigma_xx, sigma_yy and sigma_zz are zero and
   the far face moves out on average by exactly
       alpha * (integral of (T - T0) dV) / A
   (step 3's check, on the temperature Cardinal solved).
"""

from __future__ import annotations

import json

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
from puzzle.model.schema import NuclearDataChoice
from puzzle.solve import run_study

LX, LY, LZ = 0.05, 0.2, 0.2  # m
T0 = 293.15  # K

pytestmark = pytest.mark.skipif(
    not (available("cardinal") and available("openmc")),
    reason="needs Cardinal (and OpenMC's image for the DAGMC model)",
)


def _slab(tmp_path, feedback: bool, structure: bool = False):
    if nuclear_data.get("fendl-3.2c") is None:
        pytest.skip("fendl-3.2c not installed")
    path = tmp_path / "slab.step"
    with gmsh_session("slab"):
        gmsh.model.occ.addBox(0, 0, 0, LX, LY, LZ)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)

    corner = next(v.name for v in model.of_dim(0) if np.allclose(v.bbox[:3], (LX, 0, 0),
                                                                 atol=1e-9))  # fmt: skip
    p = Project(name="shield")
    geo = p.add(Geometry(name="Slab", source="slab.step", selections=[
        NamedSelection(name="Body", entity="body", members=["body-1"]),
        NamedSelection(name="Cold", entity="face", members=model.faces_on_plane("x", 0.0)),
        NamedSelection(name="Far", entity="face", members=model.faces_on_plane("x", LX)),
        NamedSelection(name="Corner", entity="vertex", members=[corner]),
        NamedSelection(name="Side", entity="face", members=model.faces_on_plane("y", 0.0)),
        NamedSelection(name="Bottom", entity="face", members=model.faces_on_plane("z", 0.0)),
    ]))  # fmt: skip
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=8, unit="mm")))  # fmt: skip
    source = Feature(
        type="point_source",
        selection="Slab/Corner",
        values={
            "spectrum": Quantity(value=0, unit="dimensionless"),
            "E": Quantity(value=14.1, unit="MeV"),
            "strength": Quantity(value=1e16, unit="1/s"),
        },
    )
    held = Feature(type="temperature", selection="Slab/Cold",
                   values={"T": Quantity(value=T0, unit="K")})  # fmt: skip
    comp = p.add(Component(
        name="Shield", parts=[PartInstance(name="Slab", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=steel.id, selection="Slab/Body")],
        physics=[Physics(type="radiation_transport", features=[source]),
                 Physics(type="heat_transfer", features=[held],
                         settings={"temperature_dependent_materials": False})],
        couplings=["neutronics_feedback"]))  # fmt: skip
    if structure:

        def held_at(selection, **axes):
            return Feature(type="displacement", selection=selection,
                           values={a: Quantity(value=0.0, unit="m") for a in axes})  # fmt: skip

        supports = [held_at("Slab/Cold", x=0), held_at("Slab/Side", y=0),
                    held_at("Slab/Bottom", z=0)]  # fmt: skip
        fixed = {"temperature_dependent_materials": False}
        comp.physics.append(Physics(type="solid_mechanics", features=supports, settings=fixed))
        comp.couplings.append("thermal_expansion")
    study = p.add(Study(name="Shield on Cardinal", component=comp.id, solver="cardinal",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
                        solver_settings={"cardinal": {
                            "particles": 200_000, "batches": 20, "iterations": 2,
                            "temperature_feedback": feedback}}))  # fmt: skip
    return p, steel, study


def _far_face_mean(mesh, t) -> float:
    group = mesh.groups["Slab/Far"]
    at = dict(zip(t.ids.tolist(), t.values[:, 0], strict=True))
    total = area = 0.0
    for b in group.blocks(mesh):
        tri = b.connectivity[:, :3]
        xyz = mesh.node_coords(tri.ravel()).reshape(-1, 3, 3)
        a = 0.5 * np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
        mean = np.array([[at[int(n)] for n in row] for row in tri]).mean(axis=1)
        total += float((a * mean).sum())
        area += float(a.sum())
    return total / area


def _run(tmp_path, feedback: bool, structure: bool = False):
    p, steel, study = _slab(tmp_path, feedback, structure)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    fields = run.results.steps[-1].fields
    q = fields["nuclear_heating"]
    rows = {}
    for b in (b for b in run.mesh.blocks if b.dim == 3):
        xyz = run.mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        rows.update(zip(b.ids.tolist(), xyz, strict=True))
    corners = np.array([rows[int(i)] for i in q.ids])
    vol = np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6
    power = float((q.values[:, 0] * vol).sum())
    moment = float((q.values[:, 0] * vol * corners.mean(axis=1)[:, 0]).sum())  # W m
    k = steel.properties["thermal_conductivity"].to_si()
    rise = moment / (k * LY * LZ)
    far = _far_face_mean(run.mesh, fields["temperature"]) - T0
    record = json.loads((tmp_path / "run" / "cardinal.json").read_text(encoding="utf-8"))
    passes = [(r["heating"], r["max_cell_temperature"], r["tally_rel_error"])
              for r in record["by_pass"]]  # fmt: skip
    print(f"cardinal: feedback {feedback}: {power:.4g} W; far face {far:.4f} K above T0, "
          f"exactly {rise:.4f} K ({far / rise - 1:+.2%}); passes (W, hottest cell K, worst "
          f"rel. error) {passes}")  # fmt: skip
    if structure:
        return power, far, rise, passes, run, steel
    return power, far, rise, passes


def test_the_shield_slab_one_way_gives_the_closed_form(tmp_path):
    power, far, rise, passes = _run(tmp_path, feedback=False)
    assert len(passes) == 1
    assert rise > 1.0
    assert far == pytest.approx(rise, rel=0.02)
    assert passes[0][0] == pytest.approx(power, rel=1e-6)  # the tally's total, conserved


def test_the_shield_slab_with_feedback_stays_with_the_one_way_answer(tmp_path):
    power, far, rise, passes = _run(tmp_path, feedback=True)
    assert len(passes) == 2
    assert far == pytest.approx(rise, rel=0.02)
    # a few kelvin in steel: the heating moves by its statistics alone
    assert passes[1][0] == pytest.approx(passes[0][0], rel=0.03)


def test_heat_structure_and_transport_together_grow_the_slab_as_its_heat_says(tmp_path):
    power, far, rise, passes, run, steel = _run(tmp_path, feedback=True, structure=True)
    assert far == pytest.approx(rise, rel=0.02)
    fields = run.results.steps[-1].fields
    u, t = fields["displacement"], fields["temperature"]
    ux = _far_face_mean(run.mesh, type(u)(u.name, u.location, [""], u.ids, u.values[:, :1]))
    at = dict(zip(t.ids.tolist(), t.values[:, 0], strict=True))
    grown = 0.0  # integral of (T - T0) dV over linear tets: their corners' mean
    for b in (b for b in run.mesh.blocks if b.dim == 3):
        c = b.connectivity[:, :4]
        xyz = run.mesh.node_coords(c.ravel()).reshape(-1, 4, 3)
        v = np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6
        grown += float((v * (np.vectorize(at.__getitem__)(c).mean(axis=1) - T0)).sum())
    want = steel.properties["thermal_expansion"].to_si() * grown / (LY * LZ)
    print(f"cardinal: far face moves {ux * 1e6:.4f} um, alpha integral (T - T0) dV / A "
          f"{want * 1e6:.4f} um ({ux / want - 1:+.2e})")  # fmt: skip
    assert want > 0
    assert ux == pytest.approx(want, rel=1e-3)


# 4. Mosteller's pin cell (test_openmc_doppler.py) at power: 13 kW/m of fission heat in
#    the fuel, the clad's outer face and the cell's sides held at 600 K, helium in the gap;
#    with the feedback the fuel heats and k falls. The heat solve's temperatures are the
#    cells' Cardinal runs at, so route A at those same temperatures must give the same k
#    (two OpenMC builds: within 50 pcm + 3 sigma), and the fall from HZP (route A, the
#    pin at 600 K) over the fuel's rise must be the benchmark's coefficient (-2.29 pcm/K,
#    MCNP6.2 on ENDF/B-VII.1, 600 to 900 K; within 0.4 pcm/K + 3 sigma: a uniform 600 K
#    pin and a hot one with a cooler rim differ by more than Doppler alone).
LINEAR_POWER = 13e3  # W/m


def test_a_fuel_pin_at_power_falls_in_k_as_its_doppler_coefficient_says(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    import test_openmc_doppler as D

    if nuclear_data.get(D.LIBRARY) is None:
        pytest.skip(f"{D.LIBRARY} not installed")
    cm = 0.01
    heat = Physics(type="heat_transfer", features=[Feature(
        type="temperature", selection="Pin/Cooled", values={"T": Quantity(value=600.0, unit="K")})],
        settings={"temperature_dependent_materials": False})  # fmt: skip
    p, comp, _ = D.pin_cell(tmp_path, 600.0, physics_extra=[heat], name="hot", heat=True)
    power = LINEAR_POWER * D.HEIGHT * cm
    # Cardinal's DAGMC (no Double-Down) tracks about 4.4 million particles an hour on 4
    # threads, a fifth of route A's: 2.4 million per pass, 3 passes (the fuel's temperature
    # is the power's, settled after the first heat solve), about 35 minutes each
    settings = {"particles": 40_000, "batches": 60, "inactive": 10, "photon_transport": False}
    study = p.add(Study(name="Hot pin", component=comp.id, solver="cardinal",
                        steps=[SolveStep(type="eigenvalue", settings={
                            "power": Quantity(value=power, unit="W")})],
                        nuclear_data=NuclearDataChoice(library=D.LIBRARY),
                        solver_settings={"cardinal": {**settings, "iterations": 3}}))  # fmt: skip
    run = run_study(p, study.id, tmp_path, tmp_path / "hot", timeout_s=6 * 3600)
    f = run.results.steps[-1].fields
    k_c, s_c = float(f["k_eff"].values[0, 0]), float(f["k_eff_std_dev"].values[0, 0])
    record = json.loads((tmp_path / "hot" / "cardinal.json").read_text(encoding="utf-8"))
    # each body's cell temperature in the last pass, from its elements
    spec = json.loads((tmp_path / "hot" / "spec.json").read_text(encoding="utf-8"))
    rows = sorted((tmp_path / "hot").glob("main_out_elements_*.csv"))[-1]
    import csv as _csv

    from puzzle.adapters.openmc.output import match

    with rows.open(encoding="utf-8") as fh:
        table = list(_csv.DictReader(fh))
    mine = np.load(tmp_path / "hot" / "elements.npz")
    xyz = np.array([[float(r[a]) for a in "xyz"] for r in table]) * 100.0
    at = match(mine["centroids"] * 100.0, xyz)
    material = mine["material"][at]
    body = {f"v{v}" if not str(v).startswith("v") else v: m["body"]
            for v, m in spec["materials"].items()}  # fmt: skip
    temps: dict[str, list[float]] = {}
    for r, m in zip(table, material, strict=True):
        if m:
            temps.setdefault(body[m].split("/")[-1], []).append(float(r["cell_temperature"]))
    cell = {b: float(np.mean(v)) for b, v in temps.items()}
    passes = [(round(r["k"], 5), round(r["max_cell_temperature"], 1)) for r in record["by_pass"]]
    print(f"cardinal: pin at {power:.3g} W: k {k_c:.5f} +/- {s_c * 1e5:.0f} pcm; cells {cell}; "
          f"passes (k, hottest cell K) {passes}")  # fmt: skip
    # the clad held at 600 K on its outer face, the water between it and the cell's held
    # sides: both near 600 K (and the water inside its S(a,b) table's 800 K)
    assert cell["Clad"] < 650.0 and cell["Water"] < 650.0
    assert cell["Fuel"] > 750.0  # hot enough to read a coefficient
    # route A at the cells' temperatures, and at HZP, on the same pin (HZP's radius and
    # densities, helium in the gap)
    k_a = D.k_of(tmp_path / "a", cell["Fuel"], heat=True, temperatures=cell, state=600)
    k_0 = D.k_of(tmp_path / "z", 600.0, heat=True, state=600)
    print(
        f"cardinal: route A at those temperatures {k_a[0]:.5f} +/- {k_a[1] * 1e5:.0f} pcm "
        f"({(k_c - k_a[0]) * 1e5:+.0f} pcm); at 600 K {k_0[0]:.5f}"
    )
    assert abs(k_c - k_a[0]) < 50e-5 + 3 * np.hypot(s_c, k_a[1])
    rise = cell["Fuel"] - 600.0
    ftc = (k_c - k_0[0]) / (k_c * k_0[0]) / rise * 1e5
    sd = np.hypot(s_c / k_c**2, k_0[1] / k_0[0] ** 2) / rise * 1e5
    print(
        f"cardinal: FTC over the fuel's {rise:.0f} K rise {ftc:.3f} +/- {sd:.3f} pcm/K "
        f"(the benchmark's {D.FTC[0]})"
    )
    assert abs(ftc - D.FTC[0]) < 0.4 + 3 * np.hypot(sd, D.FTC[1])
