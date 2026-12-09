"""Fusion on OpenMC (ADR 0112 step 4): a tokamak plasma source in a void chamber.

A torus of vacuum (the chamber: Puzzle's Vacuum material, a void to OpenMC) inside a
steel wall, a D-T plasma (openmc-plasma-source, R0 3 m, a 1 m, elongation 1.5) in the
chamber. Checked: the run's source rate is the plasma's own neutron rate, and that rate
times 17.59 MeV is its fusion power; nothing is deposited in the void (but in the sliver
where the mesh's straight-sided tets and the wall's facets differ); the wall's two
halves (y > 0 and y < 0) take the same heat, the plasma being about the z axis.
"""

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

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

EV = 1.602176634e-19
R0 = 3.0  # m: the chamber's and the plasma's major radius
CHAMBER, WALL = 1.6, 1.8  # m: the tori's minor radii
PLASMA = {  # a small D-T tokamak, in the feature's own units
    "major_radius": (R0, "m"), "minor_radius": (1.0, "m"), "elongation": (1.5, "dimensionless"),
    "triangularity": (0.3, "dimensionless"), "pedestal_radius": (0.8, "m"),
    "shafranov_shift": (0.1, "m"), "ion_density_centre": (1e20, "1/m^3"),
    "ion_density_pedestal": (0.9e20, "1/m^3"), "ion_density_separatrix": (3e19, "1/m^3"),
    "ion_temperature_centre": (20.0, "keV"), "ion_temperature_pedestal": (4.0, "keV"),
    "ion_temperature_separatrix": (0.1, "keV"),
}  # fmt: skip


# 3 degree facets: at 1 the two tori are 1.1 million triangles, more than this needs
SETTINGS = {"particles": 50_000, "batches": 10, "photon_transport": False, "facet_angle": 3.0}


def _tokamak(tmp_path, plasma=PLASMA):
    if nuclear_data.get("fendl-3.2c") is None:
        pytest.skip("fendl-3.2c not installed")
    path = tmp_path / "torus.step"
    with gmsh_session("torus"):
        outer = gmsh.model.occ.addTorus(0, 0, 0, R0, WALL)
        inner = gmsh.model.occ.addTorus(0, 0, 0, R0, CHAMBER)
        gmsh.model.occ.fragment([(3, outer)], [(3, inner)])
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    bodies = sorted(model.of_dim(3), key=lambda b: b.bbox[5] - b.bbox[2])
    p = Project(name="tokamak")
    geo = p.add(Geometry(name="Torus", source="torus.step", selections=[
        NamedSelection(name="Chamber", entity="body", members=[bodies[0].name]),
        NamedSelection(name="Wall", entity="body", members=[bodies[1].name]),
    ]))  # fmt: skip
    vacuum = add_library_material(p, "vacuum")
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=250, unit="mm")))  # fmt: skip
    values = {k: Quantity(value=v, unit=u) for k, (v, u) in plasma.items()}
    source = Feature(type="plasma_source", selection="Torus/Chamber", values=values)
    comp = p.add(Component(
        name="Tokamak", parts=[PartInstance(name="Torus", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=vacuum.id, selection="Torus/Chamber"),
                   MaterialAssignment(material=steel.id, selection="Torus/Wall")],
        physics=[Physics(type="radiation_transport", features=[source])],
    ))  # fmt: skip
    study = p.add(Study(name="Neutronics", component=comp.id, solver="openmc",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
                        solver_settings={"openmc": SETTINGS}))  # fmt: skip
    return p, study


def test_a_plasma_heats_the_wall_round_its_void_chamber(tmp_path):
    p, study = _tokamak(tmp_path)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    info = json.loads((tmp_path / "run" / "openmc.json").read_text(encoding="utf-8"))
    (plasma,) = info["plasma"]
    rate = plasma["neutrons_per_s"]
    print(f"openmc: plasma {plasma['fusion_power_MW']:.4g} MW, {rate:.4e} n/s, "
          f"{plasma['volume_m3']:.4g} m^3")  # fmt: skip
    assert info["source_rate_per_s"] == pytest.approx(rate, rel=1e-12)
    assert plasma["fusion_power_MW"] * 1e6 == pytest.approx(rate * 17.59e6 * EV, rel=0.01)
    heat = run.results.steps[0].fields["nuclear_heating"]
    rel = run.results.steps[0].fields["nuclear_heating_rel_error"]
    mesh = run.mesh
    rows, vol = {}, {}
    for b in (b for b in mesh.blocks if b.dim == 3):
        xyz = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        v = np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6
        rows.update(zip(b.ids.tolist(), xyz.mean(axis=1), strict=True))
        vol.update(zip(b.ids.tolist(), v, strict=True))
    chamber = set(mesh.groups["Torus/Chamber"].blocks(mesh)[0].ids.tolist())
    q = heat.values[:, 0]
    in_void = np.array([int(i) in chamber for i in heat.ids])
    y = np.array([rows[int(i)][1] for i in heat.ids])
    v = np.array([vol[int(i)] for i in heat.ids])
    halves = [float((q * v)[(~in_void) & side].sum()) for side in (y > 0, y < 0)]
    err = [float(np.sqrt(((q * v * rel.values[:, 0])[(~in_void) & side] ** 2).sum()))
           for side in (y > 0, y < 0)]  # fmt: skip
    print(f"openmc: wall heating {halves[0] / 1e6:.4g} MW (y > 0), {halves[1] / 1e6:.4g} MW "
          f"(y < 0)")  # fmt: skip
    # Nothing is deposited in a void: what the chamber's elements hold is the wall's heat
    # in the sliver where its straight-sided tets and the wall's facets differ
    stray = float((q * v)[in_void].sum()) / float((q * v).sum())
    print(f"openmc: {stray:.2%} of the heat in chamber elements along the wall")
    assert stray < 0.02
    assert halves[0] == pytest.approx(halves[1], abs=4 * np.hypot(*err) + 0.01 * halves[0])
