"""Fully developed turbulent channel flow (Code_Saturne, OpenFOAM, MOOSE's k-epsilon; RANS,
wall functions).

Water at 5 m/s mean in a 20 mm channel (Re = 100,000 on the full height), 1 m long,
side faces symmetry planes; the first cells sit at y+ ~ 200, where wall functions
belong. Against Dean's correlations for plane channels (1978):

    skin friction   Cf = 0.073 Re^-1/4,  so  dp/dx = -Cf rho U^2 / H
    centreline      Uc / U = 1.28 Re^-0.0116

RANS with wall functions is good to a few per cent on these; the test allows 10% on
the friction and 3% on the velocity ratio. Measured (Code_Saturne 9.2, 2 mm cells):
k-epsilon -7.0% / -0.3%, k-omega SST -3.2% / -1.9%; OpenFOAM v2412, the same mesh:
k-epsilon -6.5% / -1.6%, k-omega SST -8.2% / -2.6%; MOOSE (2026-12-09, k-epsilon by
SIMPLE, equilibrium wall functions) -1.66% / -1.82%. At Re = 13,300 (Re_tau ~ 390, air)
both under-predicted the friction by 13-16% on 2 mm and 1.25 mm meshes alike: wall
functions need a developed log layer.
"""

import gmsh
import numpy as np
import pytest
from solvers import over

from puzzle.geometry import gmsh_session, import_step
from puzzle.materials import add_library_material, library_material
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
from puzzle.solve import run_study

H, LENGTH, WIDTH, U = 0.02, 1.0, 0.004, 5.0
WATER = library_material("water").properties
RHO, MU = WATER["density"].to_si(), WATER["dynamic_viscosity"].to_si()
RE = RHO * U * H / MU
# The mean turbulent viscosity against the log law's κ u_τ δ / 6 (ADR 0090 CS-2). The
# models' own ν_t differ near the centre, where the log law is only a mixing length's
# guess. Measured 2026-11-17: Code_Saturne k-epsilon −9.8 %, SST +16.9 %; OpenFOAM
# k-epsilon −0.2 %, SST +22.7 %; 2026-12-09 MOOSE k-epsilon +15.7 % (+5.0 % at 3000
# iterations: its ν_t is still settling at 1500).
TURBULENT_VISCOSITY = 0.3
# dp/dx against Dean's correlation: wall functions at Re 1e5 read the friction low
# (CLAUDE.md's adapter table). Measured 2026-11-18 (ADR 0090 package 15): Code_Saturne
# k-epsilon -7.03 %, SST -3.17 %; OpenFOAM k-epsilon -6.45 %, SST -8.21 %; held just past.
DEAN_FRICTION = {
    ("code_saturne", "k-epsilon"): 0.075,
    ("code_saturne", "k-omega-SST"): 0.035,
    ("openfoam", "k-epsilon"): 0.07,
    ("openfoam", "k-omega-SST"): 0.087,
    # MOOSE's k-epsilon by SIMPLE (ADR 0111), measured 2026-12-09: -1.66 % at these 1500
    # iterations (16 min), -1.35 % at 3000
    ("moose", "k-epsilon"): 0.02,
}


def _project(tmp_path, model, solver):
    step = tmp_path / "channel.step"
    with gmsh_session("channel"):
        gmsh.model.occ.addBox(0, 0, 0, LENGTH, H, WIDTH)
        gmsh.model.occ.synchronize()
        gmsh.write(str(step))
    m = import_step(step)
    p = Project(name="turbulent channel")
    geo = p.add(
        Geometry(
            name="Channel",
            source=step.name,
            selections=[
                NamedSelection(name="Fluid", entity="body", members=["body-1"]),
                NamedSelection(name="Inlet", entity="face", members=m.faces_on_plane("x", 0.0)),
                NamedSelection(name="Outlet", entity="face", members=m.faces_on_plane("x", LENGTH)),
                NamedSelection(
                    name="Walls",
                    entity="face",
                    members=m.faces_on_plane("y", 0.0) + m.faces_on_plane("y", H),
                ),
                NamedSelection(
                    name="Sides",
                    entity="face",
                    members=m.faces_on_plane("z", 0.0) + m.faces_on_plane("z", WIDTH),
                ),
            ],
        )
    )
    water = add_library_material(p, "water")
    mesh = p.add(
        MeshRecipe(
            name="Hexahedra",
            global_size=Quantity(value=2, unit="mm"),
            element_order=1,
            element_shape="hexahedra",
        )
    )
    flow = Physics(
        type="fluid_flow",
        settings={"turbulence_model": model},
        features=[
            Feature(
                type="velocity_inlet",
                selection="Channel/Inlet",
                values={
                    "U": Quantity(value=U, unit="m/s"),
                    "intensity": Quantity(value=0.05),
                    "hydraulic_diameter": Quantity(value=2 * H, unit="m"),  # plane channel: 2H
                },
            ),
            Feature(
                type="pressure_outlet",
                selection="Channel/Outlet",
                values={"p": Quantity(value=0, unit="Pa")},
            ),
            Feature(type="wall", selection="Channel/Walls"),
            Feature(type="symmetry", selection="Channel/Sides"),
        ],
    )
    comp = p.add(
        Component(
            name="Channel",
            parts=[PartInstance(name="Channel", geometry=geo.id)],
            mesh=mesh.id,
            physics=[flow],
            materials=[MaterialAssignment(material=water.id, selection="Channel/Fluid")],
        )
    )
    study = p.add(
        Study(
            name="Turbulent",
            component=comp.id,
            solver=solver,
            steps=[SolveStep(type="stationary", settings={"iterations": 1500})],
        )
    )
    return p, study


@over("code_saturne", "openfoam", "moose")
@pytest.mark.parametrize("model", ["k-epsilon", "k-omega-SST"])
def test_turbulent_channel(tmp_path, model, solver):
    if (solver, model) not in DEAN_FRICTION:
        pytest.skip(f"{solver} has no {model}")
    project, study = _project(tmp_path, model, solver)
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    velocity, pressure = run.results.last("velocity"), run.results.last("pressure")
    blocks = [b for b in run.mesh.blocks if b.dim == 3]
    ids = np.concatenate([b.ids for b in blocks])
    centres = np.vstack(
        [
            run.mesh.node_coords(b.connectivity.ravel())
            .reshape(*b.connectivity.shape, 3)
            .mean(axis=1)
            for b in blocks
        ]
    )
    order = np.argsort(ids)
    ids, x = ids[order], centres[order, 0]

    def mean_pressure(x0):
        return pressure.at(ids[np.abs(x - x0) < 1.1e-3])[:, 0].mean()

    dpdx = (mean_pressure(0.9) - mean_pressure(0.6)) / 0.3
    dean = -0.073 * RE**-0.25 * RHO * U**2 / H
    at = np.abs(x - 0.85) < 1.1e-3
    u = velocity.at(ids[at])[:, 0]
    ratio, dean_ratio = u.max() / u.mean(), 1.28 * RE**-0.0116
    print(
        f"{solver} {model}: Re {RE:.0f}, dp/dx {dpdx:.2f} Pa/m (Dean {dean:.2f}), "
        f"Uc/U {ratio:.4f} (Dean {dean_ratio:.4f})"
    )
    assert dpdx == pytest.approx(dean, rel=DEAN_FRICTION[solver, model])
    assert ratio == pytest.approx(dean_ratio, rel=0.03)
    # ADR 0090 CS-2: Code_Saturne 9.2 names it TurbVisc, which was never read. Against
    # the log law with the stress linear across the half height δ: ν_t = κ u_τ y (1 − y/δ),
    # whose mean over δ is κ u_τ δ / 6, u_τ from Dean's friction.
    mu_t = run.results.last("turbulent_viscosity").at(ids[at])[:, 0].mean()
    u_tau = U * (0.073 * RE**-0.25 / 2) ** 0.5
    log_law = RHO * 0.41 * u_tau * (H / 2) / 6
    print(f"{solver} {model}: mean turbulent viscosity {mu_t:.4g} Pa s (log law {log_law:.4g})")
    assert mu_t == pytest.approx(log_law, rel=TURBULENT_VISCOSITY)
