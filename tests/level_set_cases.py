"""The level-set tests' model (ADR 0111): a thin slab, LENGTH by HEIGHT and one element
thick, holding a disc of radius R0 centred at CENTRE; the disc and the rest are two
bodies of one part (Disc, Fluid), meshed together. The level set starts in the disc and
is carried by a velocity in the slab's plane, so the disc stands for a cylinder
(tests/integration/test_level_set.py)."""

import gmsh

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


def q(value, unit=""):
    return Quantity(value=value, unit=unit)


def slab(tmp_path, step, length, height, centre, radius, size, velocity=("0", "0", "0"),
         thickness=0.0):  # fmt: skip
    """The slab, its two bodies, the level set and a study on MOOSE. `size`: the
    elements' (and the slab's thickness); `velocity` the typed expressions (m/s)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "slab.step"
    with gmsh_session("slab"):
        occ = gmsh.model.occ
        box = occ.addBox(0, 0, 0, length, height, size)
        disc = occ.addCylinder(centre[0], centre[1], 0, 0, 0, size, radius)
        occ.fragment([(3, box)], [(3, disc)])
        occ.synchronize()
        gmsh.write(str(path))
    m = import_step(path)
    bodies = sorted(m.of_dim(3), key=lambda e: e.measure)
    p = Project(name="level set")
    geo = p.add(Geometry(name="Slab", source=path.name, selections=[
        NamedSelection(name="Disc", entity="body", members=[bodies[0].name]),
        NamedSelection(name="Fluid", entity="body", members=[bodies[1].name]),
    ]))  # fmt: skip
    medium = p.add(Material(name="Medium"))
    mesh = p.add(MeshRecipe(name="Fine", global_size=q(size, "m"), element_order=1))
    settings = {f"velocity_{a}": v for a, v in zip("xyz", velocity, strict=True)}
    settings["interface_thickness"] = q(thickness, "m")
    field = Physics(
        type="level_set",
        settings=settings,
        features=[Feature(type="initially_inside", selection="Slab/Disc")],
    )
    comp = p.add(Component(name="Slab", parts=[PartInstance(name="Slab", geometry=geo.id)],
                           mesh=mesh.id, physics=[field],
                           materials=[MaterialAssignment(material=medium.id,
                                                         selection=f"Slab/{b}")
                                      for b in ("Disc", "Fluid")]))  # fmt: skip
    study = p.add(Study(name="Track", component=comp.id, solver="moose", steps=[step]))
    return p, study


def channel(tmp_path, step, length, height, dye, size, speed):
    """A channel LENGTH by HEIGHT, one element thick, of water entering at x = 0 at a
    uniform `speed`; a dye fills its first `dye` metres (the body Dye, the rest Water)
    and keeps coming in (phi held at 1 on the inlet). Two studies on MOOSE: the steady
    flow, and the level set it carries, its velocity transferred."""
    from puzzle.materials import add_library_material
    from puzzle.model import SolveStep, Transfer

    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "channel.step"
    with gmsh_session("channel"):
        occ = gmsh.model.occ
        a = occ.addBox(0, 0, 0, dye, height, size)
        b = occ.addBox(dye, 0, 0, length - dye, height, size)
        occ.fragment([(3, a)], [(3, b)])
        occ.synchronize()
        gmsh.write(str(path))
    m = import_step(path)
    bodies = sorted(m.of_dim(3), key=lambda e: e.measure)

    def faces(axis, value):
        return m.faces_on_plane(axis, value)

    sides = faces("z", 0.0) + faces("z", size)
    p = Project(name="dye in a channel")
    geo = p.add(Geometry(name="Channel", source=path.name, selections=[
        NamedSelection(name="Dye", entity="body", members=[bodies[0].name]),
        NamedSelection(name="Water", entity="body", members=[bodies[1].name]),
        NamedSelection(name="Channel", entity="body", members=[b.name for b in bodies]),
        NamedSelection(name="Inlet", entity="face", members=faces("x", 0.0)),
        NamedSelection(name="Outlet", entity="face", members=faces("x", length)),
        NamedSelection(name="Walls", entity="face",
                       members=faces("y", 0.0) + faces("y", height)),
        NamedSelection(name="Sides", entity="face", members=sides),
    ]))  # fmt: skip
    water = add_library_material(p, "water")
    mesh = p.add(MeshRecipe(name="Fine", global_size=q(size, "m"), element_order=1))
    flow = Physics(type="fluid_flow", features=[
        Feature(type="velocity_inlet", selection="Channel/Inlet", values={"U": q(speed, "m/s")}),
        Feature(type="pressure_outlet", selection="Channel/Outlet", values={"p": q(0, "Pa")}),
        Feature(type="wall", selection="Channel/Walls"),
        Feature(type="symmetry", selection="Channel/Sides"),
    ])  # fmt: skip
    tracked = Physics(type="level_set", features=[
        Feature(type="initially_inside", selection="Channel/Dye"),
        Feature(type="level_set_value", selection="Channel/Inlet", values={"phi": q(1.0)}),
    ])  # fmt: skip
    comp = p.add(Component(name="Channel", parts=[PartInstance(name="Channel",
                                                               geometry=geo.id)],
                           mesh=mesh.id, physics=[flow, tracked],
                           materials=[MaterialAssignment(
                               material=water.id, selection="Channel/Channel")]))  # fmt: skip
    steady = SolveStep(type="stationary", physics=["fluid_flow"])
    flows = p.add(Study(name="Flow", component=comp.id, solver="moose", steps=[steady]))
    step = step.model_copy(update={"physics": ["level_set"]})
    study = p.add(Study(name="Dye", component=comp.id, solver="moose", steps=[step]))
    p.add(Transfer(name="Velocity", source=flows.id, target=study.id, field="velocity",
                   role="load"))  # fmt: skip
    return p, study
