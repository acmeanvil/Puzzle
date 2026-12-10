"""The phase-field tests' model (ADR 0111): a thin slab, SIDE square and one element
thick, its corner a quarter disc of radius R0 at the origin; the disc and the rest are
two bodies of one part (Disc, Matrix), meshed together, the disc starting at phase 1 and
the rest at 0. The slab's faces are left alone (zero gradient, no flux), which makes the
quarter a whole cylinder's (tests/integration/test_phase_field.py)."""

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

SIDE, R0 = 0.7e-3, 0.5e-3  # m
WIDTH, ENERGY = 50e-6, 1.0  # the interface: delta (m), sigma (J/m²)


def q(value, unit=""):
    return Quantity(value=value, unit=unit)


def slab(tmp_path, step, model="allen_cahn", size=WIDTH / 6, settings=None):
    """The slab, its two bodies, the phase field and a study on MOOSE. `size`: the
    elements' (and the slab's thickness)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "slab.step"
    with gmsh_session("slab"):
        occ = gmsh.model.occ
        box = occ.addBox(0, 0, 0, SIDE, SIDE, size)
        cut = occ.addBox(0, 0, 0, SIDE, SIDE, size)
        disc = occ.addCylinder(0, 0, 0, 0, 0, size, R0)
        quarter, _ = occ.intersect([(3, disc)], [(3, cut)])
        occ.fragment([(3, box)], quarter)
        occ.synchronize()
        gmsh.write(str(path))
    m = import_step(path)
    bodies = sorted(m.of_dim(3), key=lambda e: e.measure)
    p = Project(name="phase field")
    geo = p.add(Geometry(name="Slab", source=path.name, selections=[
        NamedSelection(name="Disc", entity="body", members=[bodies[0].name]),
        NamedSelection(name="Matrix", entity="body", members=[bodies[1].name]),
    ]))  # fmt: skip
    alloy = p.add(Material(name="Alloy"))
    mesh = p.add(MeshRecipe(name="Fine", global_size=q(size, "m"), element_order=1))
    values = {"phase_model": model, "interface_width": q(WIDTH, "m"),
              "interface_energy": q(ENERGY, "J/m^2"),
              "interface_mobility": q(1e-9, "m^4/(J*s)"),
              "diffusivity": q(1e-8, "m^2/s"), **(settings or {})}  # fmt: skip
    starts = [Feature(type="initial_phase", selection=f"Slab/{b}", values={"phi": q(phi)})
              for b, phi in (("Disc", 1.0), ("Matrix", 0.0))]  # fmt: skip
    field = Physics(type="phase_field", settings=values, features=starts)
    comp = p.add(Component(name="Slab", parts=[PartInstance(name="Slab", geometry=geo.id)],
                           mesh=mesh.id, physics=[field],
                           materials=[MaterialAssignment(material=alloy.id,
                                                         selection=f"Slab/{b}")
                                      for b in ("Disc", "Matrix")]))  # fmt: skip
    study = p.add(Study(name="Phase", component=comp.id, solver="moose", steps=[step]))
    return p, study
