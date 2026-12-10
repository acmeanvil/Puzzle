"""The piston of fluid-structure interaction's tests (ADR 0111): an elastic bar (1 m along
x, 0.1 x 0.1 m, E 1 MPa, nu 0, rho 1000 kg/m³) held at x = -L, pushing at x = 0 on a
column of liquid (1 m, rho 1000 kg/m³, mu 1 mPa s) whose far end is an outlet at p0 =
1 kPa; rollers and symmetry planes on the sides. Two bodies of one part, meshed together
in 50 mm hexahedra (the face they share, its nodes shared). `piston_series` is the
interface's displacement after p0 is put on at t = 0 (tests/integration/test_fsi.py)."""

import gmsh
import numpy as np
from scipy.optimize import brentq

from puzzle.geometry import gmsh_session, import_step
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
    Study,
)
from puzzle.model.schema import Material

L, SIDE = 1.0, 0.1
E, RHO_S, RHO_F, MU, P0 = 1e6, 1000.0, 1000.0, 1e-3, 1000.0
AREA = SIDE * SIDE


def q(value, unit=""):
    return Quantity(value=value, unit=unit)


def piston(tmp_path, step):
    """The bar (Solid, x in [-L, 0]) and the liquid (Liquid, x in [0, L]) as two bodies of
    one part, meshed together (their shared face's nodes shared)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "piston.step"
    with gmsh_session("piston"):
        gmsh.model.occ.addBox(-L, 0, 0, L, SIDE, SIDE)
        gmsh.model.occ.addBox(0, 0, 0, L, SIDE, SIDE)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    m = import_step(path)

    def sides(axis, solid):
        return [f for v in (0.0, SIDE) for f in m.faces_on_plane(axis, v)
                if (m[f].center[0] < 0) == solid]  # fmt: skip

    bodies = sorted(m.of_dim(3), key=lambda e: e.center[0])
    p = Project(name="piston")
    geo = p.add(Geometry(name="Piston", source=path.name, selections=[
        NamedSelection(name="Bar", entity="body", members=[bodies[0].name]),
        NamedSelection(name="Liquid", entity="body", members=[bodies[1].name]),
        NamedSelection(name="Held", entity="face", members=m.faces_on_plane("x", -L)),
        NamedSelection(name="Outlet", entity="face", members=m.faces_on_plane("x", L)),
        *[NamedSelection(name=f"Bar{a.upper()}", entity="face", members=sides(a, True))
          for a in "yz"],
        *[NamedSelection(name=f"Liquid{a.upper()}", entity="face", members=sides(a, False))
          for a in "yz"],
    ]))  # fmt: skip
    rubber = p.add(Material(name="Soft bar", properties={
        "youngs_modulus": q(E, "Pa"), "poissons_ratio": q(0.0),
        "density": q(RHO_S, "kg/m^3")}))  # fmt: skip
    liquid = p.add(Material(name="Liquid", info={"type": "Fluid"}, properties={
        "density": q(RHO_F, "kg/m^3"), "dynamic_viscosity": q(MU, "Pa*s")}))  # fmt: skip
    mesh = p.add(MeshRecipe(name="Hexahedra", global_size=q(50, "mm"), element_order=1,
                            element_shape="hexahedra"))  # fmt: skip
    zero = q(0, "m")
    solid = Physics(type="solid_mechanics", features=[
        Feature(type="displacement", selection="Piston/Held", values={"x": zero}),
        Feature(type="displacement", selection="Piston/BarY", values={"y": zero}),
        Feature(type="displacement", selection="Piston/BarZ", values={"z": zero})])  # fmt: skip
    flow = Physics(type="fluid_flow", features=[
        Feature(type="pressure_outlet", selection="Piston/Outlet", values={"p": q(P0, "Pa")}),
        Feature(type="symmetry", selection="Piston/LiquidY"),
        Feature(type="symmetry", selection="Piston/LiquidZ")])  # fmt: skip
    comp = p.add(Component(name="Piston", parts=[PartInstance(name="Piston", geometry=geo.id)],
                           mesh=mesh.id, physics=[solid, flow],
                           couplings=["fluid_structure_interaction"],
                           materials=[MaterialAssignment(material=rubber.id,
                                                         selection="Piston/Bar"),
                                      MaterialAssignment(material=liquid.id,
                                                         selection="Piston/Liquid")]))  # fmt: skip
    study = p.add(Study(name="Piston", component=comp.id, solver="moose", steps=[step]))
    return p, study


def piston_series(t, terms=200):
    """The interface's displacement (m) after the outlet's pressure is put on at t = 0."""
    c = np.sqrt(E / RHO_S)
    mass = RHO_F * L * AREA
    ratio = RHO_S * AREA * L / mass
    u = np.zeros_like(np.asarray(t, float))
    for k in range(terms):
        b = brentq(lambda x: x * np.tan(x) - ratio, k * np.pi + 1e-12,
                   k * np.pi + np.pi / 2 - 1e-12) / L  # fmt: skip
        w = b * c
        m = RHO_S * AREA * (L / 2 - np.sin(2 * b * L) / (4 * b)) + mass * np.sin(b * L) ** 2
        u += -P0 * AREA * np.sin(b * L) ** 2 / (m * w**2) * (1 - np.cos(w * t))
    return u
