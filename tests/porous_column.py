"""A porous column for porous flow's tests (ADR 0111): 1 m along x, 0.1 x 0.1 m across,
water in a medium of permeability 1e-12 m² and porosity 0.2, 20 mm hexahedra, the faces
at x = 0 (Inlet) and x = L (Outlet) named, the sides left impermeable."""

import gmsh

from puzzle.geometry import gmsh_session, import_step
from puzzle.model import (
    Component,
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
from puzzle.model.schema import Material

L, SIDE = 1.0, 0.1
K, PHI, MU, KF = 1e-12, 0.2, 1.002e-3, 2.2e9
P0 = 1e5


def column(tmp_path, features=(), step=None, p_start=0.0):
    """The project and its study (on MOOSE)."""
    step = step or SolveStep(type="stationary")
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "column.step"
    with gmsh_session("column"):
        gmsh.model.occ.addBox(0, 0, 0, L, SIDE, SIDE)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    m = import_step(path)
    p = Project(name="porous column")
    geo = p.add(Geometry(name="Column", source=path.name, selections=[
        NamedSelection(name="Rock", entity="body", members=["body-1"]),
        NamedSelection(name="Inlet", entity="face", members=m.faces_on_plane("x", 0.0)),
        NamedSelection(name="Outlet", entity="face", members=m.faces_on_plane("x", L)),
    ]))  # fmt: skip
    rock = p.add(Material(name="Sandstone", properties={
        "permeability": Quantity(value=K, unit="m^2"),
        "porosity": Quantity(value=PHI)}))  # fmt: skip
    mesh = p.add(MeshRecipe(name="Hexahedra", global_size=Quantity(value=20, unit="mm"),
                            element_order=1, element_shape="hexahedra"))  # fmt: skip
    physics = Physics(type="porous_flow", features=list(features), settings={
        "fluid_viscosity": Quantity(value=MU, unit="Pa*s"),
        "fluid_bulk_modulus": Quantity(value=KF, unit="Pa"),
        "initial_pressure": Quantity(value=p_start, unit="Pa")})  # fmt: skip
    comp = p.add(Component(name="Column", parts=[PartInstance(name="Column", geometry=geo.id)],
                           mesh=mesh.id, physics=[physics],
                           materials=[MaterialAssignment(material=rock.id,
                                                         selection="Column/Rock")]))  # fmt: skip
    study = p.add(Study(name="Darcy", component=comp.id, solver="moose", steps=[step]))
    return p, study
