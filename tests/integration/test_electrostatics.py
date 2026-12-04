"""Two-layer parallel-plate capacitor: PTFE and air between electrodes.

The sides are insulated (natural boundary), so the field is exactly one-dimensional:
the potential is linear in each layer and the capacitance is
    C = eps0 A / (d1 / eps_r1 + d2 / eps_r2).
The PTFE and air are separate parts joined by a conformal bonded interface, each with
its own material.

Palace (ADR 0111, measured 2026-12-04): C 5.603091e-12 F, +6.8e-10 from the series
formula, the potential within 2.3e-6 V of 100 V at every node.
"""

import gmsh
import numpy as np
import pytest
from solvers import over

from puzzle.geometry import gmsh_session, import_step
from puzzle.materials import add_library_material, library_material
from puzzle.model import (
    Component,
    Contact,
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
from puzzle.solve import run_study

EPS0 = 8.8541878128e-12
SIDE, D1, D2 = 0.05, 0.002, 0.003  # m: plate side, PTFE thickness, air gap
VOLTS = 100.0

solver = over("elmer", "fenicsx")
# Palace (ADR 0111): its terminals at their potentials; it takes no surface charge
with_palace = over("elmer", "fenicsx", "palace")


def _slab(path, thickness):
    with gmsh_session("slab"):
        gmsh.model.occ.addBox(0, 0, 0, SIDE, SIDE, thickness)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    return model, [
        NamedSelection(name="Body", entity="body", members=["body-1"]),
        NamedSelection(name="Bottom", entity="face", members=model.faces_on_plane("z", 0.0)),
        NamedSelection(name="Top", entity="face", members=model.faces_on_plane("z", thickness)),
    ]


def _capacitor(tmp_path, solver_name):
    _, ptfe_sel = _slab(tmp_path / "ptfe.step", D1)
    _, air_sel = _slab(tmp_path / "air.step", D2)
    p = Project(name="capacitor")
    ptfe_geo = p.add(Geometry(name="PTFE", source="ptfe.step", selections=ptfe_sel))
    air_geo = p.add(Geometry(name="Air", source="air.step", selections=air_sel))
    ptfe, air = add_library_material(p, "ptfe"), add_library_material(p, "air")
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=4, unit="mm")))
    comp = p.add(
        Component(
            name="Capacitor",
            parts=[
                PartInstance(name="Dielectric", geometry=ptfe_geo.id),
                PartInstance(name="Gap", geometry=air_geo.id, translation=(0.0, 0.0, D1)),
            ],
            mesh=mesh.id,
            materials=[
                MaterialAssignment(material=ptfe.id, selection="Dielectric/Body"),
                MaterialAssignment(material=air.id, selection="Gap/Body"),
            ],
            contacts=[
                Contact(
                    name="Interface", type="bonded", source="Dielectric/Top", target="Gap/Bottom"
                )
            ],
            physics=[
                Physics(
                    type="electrostatics",
                    features=[
                        Feature(type="ground", selection="Dielectric/Bottom"),
                        Feature(
                            type="electric_potential",
                            selection="Gap/Top",
                            values={"V": Quantity(value=VOLTS, unit="V")},
                        ),
                    ],
                )
            ],
        )
    )
    study = p.add(
        Study(
            name="Electrostatics",
            component=comp.id,
            solver=solver_name,
            steps=[SolveStep(type="stationary")],
        )
    )
    return p, study


@with_palace
def test_two_layer_capacitor(tmp_path, solver):
    project, study = _capacitor(tmp_path, solver)
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)

    eps1 = library_material("ptfe").properties["relative_permittivity"].to_si()
    eps2 = library_material("air").properties["relative_permittivity"].to_si()
    series = D1 / eps1 + D2 / eps2
    interface = VOLTS * (D1 / eps1) / series  # potential at the PTFE/air interface

    phi = run.results.last("electric_potential")
    z = run.mesh.node_coords(phi.ids)[:, 2]
    exact = np.where(z <= D1, interface * z / D1, interface + (VOLTS - interface) * (z - D1) / D2)
    worst = np.abs(phi.values[:, 0] - exact).max()

    capacitance = EPS0 * SIDE**2 / series
    energy = run.results.last("electric_energy").values[0, 0]
    print(
        f"{solver}: worst potential {worst:.3g} V, C {2 * energy / VOLTS**2:.7g} F, "
        f"series {capacitance:.7g} F, {2 * energy / VOLTS**2 / capacitance - 1:+.2e}"
    )
    assert worst < 1e-6 * VOLTS
    assert 2 * energy / VOLTS**2 == pytest.approx(capacitance, rel=1e-6)


@solver
def test_a_surface_charge_fills_the_capacitor_with_its_flux(tmp_path, solver):
    """ADR 0090 package 15 (a claim with no benchmark): the capacitor's top electrode given
    a surface charge σ in place of its potential. Gauss's law in one dimension: D = σ in
    both layers, so the potential rises linearly in each to σ (d1 / ε1 + d2 / ε2) / ε0
    at the top, and the stored energy is ½ σ² A (d1 / ε1 + d2 / ε2) / ε0."""
    project, study = _capacitor(tmp_path, solver)
    eps1 = library_material("ptfe").properties["relative_permittivity"].to_si()
    eps2 = library_material("air").properties["relative_permittivity"].to_si()
    series = D1 / eps1 + D2 / eps2
    sigma = VOLTS * EPS0 / series  # C/m², the charge that holds the top at VOLTS
    comp = next(o for o in project.objects.values() if isinstance(o, Component))
    comp.physics[0].features[1] = Feature(
        type="surface_charge", selection="Gap/Top",
        values={"rho_s": Quantity(value=sigma, unit="C/m^2")},
    )  # fmt: skip
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)

    interface = sigma * (D1 / eps1) / EPS0
    phi = run.results.last("electric_potential")
    z = run.mesh.node_coords(phi.ids)[:, 2]
    exact = np.where(z <= D1, interface * z / D1, interface + (VOLTS - interface) * (z - D1) / D2)
    print(f"{solver}: top {phi.values[:, 0].max():.6f} V ({VOLTS:g}), worst "
          f"{np.abs(phi.values[:, 0] - exact).max():.3g} V")  # fmt: skip
    assert np.abs(phi.values[:, 0] - exact).max() < 1e-6 * VOLTS
    energy = run.results.last("electric_energy").values[0, 0]
    assert energy == pytest.approx(0.5 * sigma**2 * SIDE**2 * series / EPS0, rel=1e-6)
