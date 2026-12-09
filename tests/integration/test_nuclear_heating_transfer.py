"""Nuclear heating into heat and structure (ADR 0112 step 3, decision 7): OpenMC's heating
in a steel shield slab, handed on as a heat generation (the body's power kept) to a
thermal study on CalculiX and on Code_Aster, and its temperature on to a structural one.

The slab, 50 mm thick along x and 200 x 200 mm across, is held at T0 on its face x = 0
and insulated elsewhere, with a 14.1 MeV point source of 1e16 n/s at a corner of its far
face. Whatever the heat's shape, the heat crossing a plane x is the power deposited
beyond it, so the temperature averaged over the far face is, exactly (constant k):
    T_far = T0 + (1 / (k A)) * integral of q x dV,
which the transferred field must give (q as OpenMC tallied it; mapping it to nodes keeps
the total and moves the first moment a little). The two thermal solvers, on one mesh,
must agree. The structural study takes CalculiX's temperature, its cold face held
along x only and two corners stopping the rigid motions: no shear on that face and no
force at the corners, so the volume integral of sigma_xx is zero (exactly, in the
discrete solution too: u = x e_x is an admissible virtual displacement), and the far
face moves out on average by
    alpha * (integral of (T - T0) dV) / A.
"""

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
    Transfer,
)
from puzzle.model.schema import NuclearDataChoice
from puzzle.solve import run_study

LX, LY, LZ = 0.05, 0.2, 0.2  # m
T0 = 293.15  # K: the structural reference temperature, so only the rise strains it

pytestmark = pytest.mark.skipif(
    not (available("openmc") and available("calculix")), reason="needs OpenMC and CalculiX"
)


def _project(tmp_path):
    if nuclear_data.get("fendl-3.2c") is None:
        pytest.skip("fendl-3.2c not installed")
    path = tmp_path / "slab.step"
    with gmsh_session("slab"):
        gmsh.model.occ.addBox(0, 0, 0, LX, LY, LZ)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)

    def vertex(at):
        return next(v.name for v in model.of_dim(0) if np.allclose(v.bbox[:3], at, atol=1e-9))

    corner = vertex((LX, 0, 0))
    p = Project(name="shield")
    geo = p.add(Geometry(name="Slab", source="slab.step", selections=[
        NamedSelection(name="Body", entity="body", members=["body-1"]),
        NamedSelection(name="Cold", entity="face", members=model.faces_on_plane("x", 0.0)),
        NamedSelection(name="Far", entity="face", members=model.faces_on_plane("x", LX)),
        NamedSelection(name="Corner", entity="vertex", members=[corner]),
        NamedSelection(name="Origin", entity="vertex", members=[vertex((0, 0, 0))]),
        NamedSelection(name="Along", entity="vertex", members=[vertex((0, LY, 0))]),
    ]))  # fmt: skip
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=8, unit="mm")))  # fmt: skip

    def component(name, physics):
        return p.add(Component(
            name=name, parts=[PartInstance(name="Slab", geometry=geo.id)], mesh=mesh.id,
            materials=[MaterialAssignment(material=steel.id, selection="Slab/Body")],
            physics=[physics]))  # fmt: skip

    source = Feature(
        type="point_source",
        selection="Slab/Corner",
        values={
            "spectrum": Quantity(value=0, unit="dimensionless"),
            "E": Quantity(value=14.1, unit="MeV"),
            "strength": Quantity(value=1e16, unit="1/s"),
        },
    )
    transport = component("Transport", Physics(type="radiation_transport", features=[source]))
    held = Feature(type="temperature", selection="Slab/Cold",
                   values={"T": Quantity(value=T0, unit="K")})  # fmt: skip
    heat = component(
        "Heat",
        Physics(
            type="heat_transfer",
            features=[held],
            settings={"temperature_dependent_materials": False},
        ),
    )

    def held_at(selection, **axes):
        return Feature(type="displacement", selection=selection,
                       values={a: Quantity(value=0.0, unit="m") for a in axes})  # fmt: skip

    supports = [held_at("Slab/Cold", x=0), held_at("Slab/Origin", y=0, z=0),
                held_at("Slab/Along", z=0)]  # fmt: skip
    solid = component(
        "Structure",
        Physics(
            type="solid_mechanics",
            features=supports,
            settings={"temperature_dependent_materials": False},
        ),
    )
    radiation = p.add(Study(name="Radiation", component=transport.id, solver="openmc",
                            steps=[SolveStep(type="stationary")],
                            nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
                            solver_settings={"openmc": {"particles": 200_000,
                                                        "batches": 20}}))  # fmt: skip
    thermal = {}
    for solver in ("calculix", "code_aster"):
        thermal[solver] = p.add(Study(name=f"Heat {solver}", component=heat.id, solver=solver,
                                      steps=[SolveStep(type="stationary")]))  # fmt: skip
        p.add(Transfer(name=f"Heating {solver}", source=radiation.id, field="nuclear_heating",
                       target=thermal[solver].id, role="load",
                       target_selection="Slab/Body"))  # fmt: skip
    stress = p.add(Study(name="Stress", component=solid.id, solver="calculix",
                         steps=[SolveStep(type="stationary")]))  # fmt: skip
    p.add(Transfer(name="Temperature", source=thermal["calculix"].id, field="temperature",
                   target=stress.id, role="load"))  # fmt: skip
    return p, steel, radiation, thermal, stress


def _far_face_mean(mesh, t) -> float:
    """The temperature averaged over the face x = L by area (linear triangles)."""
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


def test_nuclear_heating_heats_and_strains_a_shield_slab(tmp_path):
    p, steel, radiation, thermal, stress = _project(tmp_path)
    events = []
    heat = run_study(p, thermal["calculix"].id, tmp_path, tmp_path / "heat-ccx",
                     timeout_s=3600, on_event=events.append)  # fmt: skip
    from puzzle import progress

    said = [e.text for e in events if isinstance(e, progress.Message) and "nuclear" in e.text]
    print("openmc:", *said)
    assert said and "uncertain by" in said[0]
    rad = run_study(p, radiation.id, tmp_path, tmp_path / "radiation", timeout_s=3600)
    q = rad.results.steps[0].fields["nuclear_heating"]
    rows = {}
    for b in (b for b in rad.mesh.blocks if b.dim == 3):
        xyz = rad.mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        rows.update(zip(b.ids.tolist(), xyz, strict=True))
    corners = np.array([rows[int(i)] for i in q.ids])
    vol = np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6
    moment = float((q.values[:, 0] * vol * corners.mean(axis=1)[:, 0]).sum())  # W m
    power = float((q.values[:, 0] * vol).sum())
    k = steel.properties["thermal_conductivity"].to_si()
    exact = T0 + moment / (k * LY * LZ)
    t_ccx = heat.results.last("temperature")
    far = _far_face_mean(heat.mesh, t_ccx)
    rise = exact - T0
    print(f"openmc: {power:.4g} W in the slab; far face {far - T0:.4f} K above T0, exactly "
          f"{rise:.4f} K ({(far - T0) / rise - 1:+.2%})")  # fmt: skip
    assert rise > 1.0
    assert far - T0 == pytest.approx(rise, rel=0.02)
    if available("code_aster"):
        aster = run_study(p, thermal["code_aster"].id, tmp_path, tmp_path / "heat-aster",
                          timeout_s=3600).results.last("temperature")  # fmt: skip
        diff = np.abs(aster.at(t_ccx.ids)[:, 0] - t_ccx.values[:, 0]).max()
        print(f"openmc: Code_Aster against CalculiX, {diff:.2e} K at most ({diff / rise:.1e} of "
              "the rise)")  # fmt: skip
        assert diff < 1e-3 * rise
    strained = run_study(p, stress.id, tmp_path, tmp_path / "stress", timeout_s=3600)
    u = strained.results.last("displacement")
    ux = _far_face_mean(strained.mesh, type(u)(u.name, u.location, [""], u.ids, u.values[:, :1]))
    alpha = steel.properties["thermal_expansion"].to_si()
    grown = 0.0  # integral of (T - T0) dV over linear tets: their corners' mean
    at = dict(zip(t_ccx.ids.tolist(), t_ccx.values[:, 0], strict=True))
    for b in (b for b in heat.mesh.blocks if b.dim == 3):
        c = b.connectivity[:, :4]
        xyz = heat.mesh.node_coords(c.ravel()).reshape(-1, 4, 3)
        v = np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6
        grown += float((v * (np.vectorize(at.__getitem__)(c).mean(axis=1) - T0)).sum())
    want = alpha * grown / (LY * LZ)
    print(f"openmc: far face moves {ux * 1e6:.4f} um, alpha integral (T - T0) dV / A "
          f"{want * 1e6:.4f} um ({ux / want - 1:+.2e})")  # fmt: skip
    assert ux == pytest.approx(want, rel=1e-3)
