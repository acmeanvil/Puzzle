"""The coupled-study tests' model (ADR 0111, MultiApps): two halves of a 200 x 10 x 10 mm
bar end to end, each its own component, mesh and heat study: Left (x 0 to 100 mm, 2.5 mm
tetrahedra) and Right (100 to 200 mm, 1.6 mm), so the faces where they meet are meshed
differently. Right hands Left its temperature at that face, Left hands Right the heat
leaving through it; Left leads (tests/integration/test_coupled_studies.py).

The two metals share a diffusivity, 1e-5 m²/s, and differ fivefold in conductivity
(10 and 50 W/(m K)), so their effusivities do too: the fixed-point iteration contracts
by their ratio, 0.2, each pass (the Dirichlet side the less effusive)."""

from uuid import uuid4

from conftest_geometry import BAR, HALF, _half

from puzzle.model import (
    Component,
    Contact,
    Feature,
    Geometry,
    MaterialAssignment,
    MeshRecipe,
    PartInstance,
    Physics,
    Project,
    Quantity,
    Study,
)
from puzzle.model.schema import CoupledStudy, Exchange, Material

SIZES = {"Left": 2.5, "Right": 1.6}  # mm
CONDUCTIVITY = {"Left": 10.0, "Right": 50.0}  # W/(m K)
DIFFUSIVITY = 1e-5  # m²/s, both
SPECIFIC_HEAT = 1000.0  # J/(kg K), both; the density gives the diffusivity
PLAIN = {"temperature_dependent_materials": False}


def q(value, unit=""):
    return Quantity(value=value, unit=unit)


def effusivity(side: str) -> float:
    """k / sqrt(alpha), W s^0.5/(m² K)."""
    return CONDUCTIVITY[side] / DIFFUSIVITY**0.5


def _metal(p, side):
    k = CONDUCTIVITY[side]
    return p.add(Material(name=f"Metal {side}", properties={
        "thermal_conductivity": q(k, "W/(m*K)"),
        "density": q(k / (DIFFUSIVITY * SPECIFIC_HEAT), "kg/m^3"),
        "specific_heat": q(SPECIFIC_HEAT, "J/(kg*K)")}))  # fmt: skip


def halves(tmp_path, step, features, initial=None, **coupling):
    """The two halves as coupled studies. `features`: {"Left"/"Right": [Feature]} on each
    half's own faces (Part/Start, End, Side, Bottom), the shared face left to the
    exchanges; `initial`: {half: K}; `coupling`: the coupled study's settings. Returns
    the project, the coupled study and {half: study}."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    selections = _half(tmp_path / "half.step")
    p = Project(name="coupled halves")
    geo = p.add(Geometry(name="Half", source="half.step", selections=selections))
    studies = {}
    for side, x in (("Left", 0.0), ("Right", HALF)):
        metal = _metal(p, side)
        mesh = p.add(MeshRecipe(name=f"{side} mesh", global_size=q(SIZES[side], "mm")))
        start = {"initial_temperature": q(initial[side], "K")} if initial else {}
        comp = p.add(Component(
            name=side, parts=[PartInstance(name=side, geometry=geo.id, translation=(x, 0, 0))],
            mesh=mesh.id, materials=[MaterialAssignment(material=metal.id,
                                                        selection=f"{side}/Body")],
            physics=[Physics(type="heat_transfer", settings=PLAIN | start,
                             features=features.get(side, []))]))  # fmt: skip
        studies[side] = p.add(Study(name=side, component=comp.id, solver="moose", steps=[step]))
    left, right = studies["Left"].id, studies["Right"].id
    coupled = p.add(CoupledStudy(name="Bar", studies=[left, right], exchanges=[
        Exchange(source=right, target=left, field="temperature", selection="Right/Start",
                 target_selection="Left/End"),
        Exchange(source=left, target=right, field="heat_flux", selection="Left/End",
                 target_selection="Right/Start"),
    ], **coupling))  # fmt: skip
    return p, coupled, studies


def whole(tmp_path, step, features, initial=None):
    """The same bar as one component (the halves bonded, meshed together, each half at its
    own size), one study: the coupled studies' reference. `features` as `halves`;
    `initial` one temperature (K)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    selections = _half(tmp_path / "half.step")
    p = Project(name="whole bar")
    geo = p.add(Geometry(name="Half", source="half.step", selections=selections))
    metals = {s: _metal(p, s) for s in SIZES}
    mesh = p.add(MeshRecipe(name="Mesh", global_size=q(SIZES["Left"], "mm"),
                            local_sizes={"Right/Body": q(SIZES["Right"], "mm")}))  # fmt: skip
    start = {"initial_temperature": q(initial, "K")} if initial is not None else {}
    comp = p.add(Component(
        name="Bar", parts=[PartInstance(name="Left", geometry=geo.id),
                           PartInstance(name="Right", geometry=geo.id,
                                        translation=(HALF, 0, 0))],
        mesh=mesh.id,
        materials=[MaterialAssignment(material=metals[s].id, selection=f"{s}/Body")
                   for s in SIZES],
        contacts=[Contact(name="Joint", type="bonded", source="Right/Start",
                          target="Left/End")],
        physics=[Physics(type="heat_transfer", settings=PLAIN | start,
                         features=[f for fs in features.values() for f in fs])]))  # fmt: skip
    study = p.add(Study(name="Whole", component=comp.id, solver="moose", steps=[step]))
    return p, study


def flux_in(value):
    return Feature(type="heat_flux", selection="Left/Start", values={"q": q(value, "W/m^2")})


def held(side, face, kelvin):
    return Feature(type="temperature", selection=f"{side}/{face}", values={"T": q(kelvin, "K")})


def by_physics(project, study, **coupling):
    """A study of heat and the structure together split into a heat study and a structure
    study on its component, solved as a coupled study (`coupled.thermal_stress`): the
    structure takes the heat's temperature through each body, the heat the structure's
    contact pressure. Returns the coupled study and the two studies (heat, structure)."""
    from puzzle import coupled

    step = study.solve_steps()[0]
    made = []
    for name, physics in (("Heat", "heat_transfer"), ("Structure", "solid_mechanics")):
        made.append(project.add(study.model_copy(update={
            "id": uuid4(), "name": f"{study.name} {name.lower()}",
            "steps": [step.model_copy(update={"physics": [physics]})]})))  # fmt: skip
    data = coupled.thermal_stress(project, *made)
    pair = project.add(CoupledStudy(**{**data, **coupling}))
    return pair, made[0], made[1]


__all__ = ["BAR", "HALF", "halves", "whole", "flux_in", "held", "q", "effusivity", "by_physics"]
