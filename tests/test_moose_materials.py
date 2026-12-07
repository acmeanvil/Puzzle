"""MOOSE's material models and load stepping as written (ADR 0111 step 6), without the
solver: the solved checks are tests/integration/test_hyperelasticity.py,
test_plasticity.py and test_element_choice.py."""

from uuid import uuid4

import pytest

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import inputfile
from puzzle.model.schema import (
    Component,
    Hyperelasticity,
    Material,
    MaterialAssignment,
    MaterialModels,
    PartInstance,
    Project,
    SolveStep,
)


def _rubber(**kw) -> Material:
    values = {"model": "neo_hookean", "c10": 0.4e6, "d1": 2.5e-9} | kw
    return Material(name="Rubber", models=MaterialModels(hyperelasticity=Hyperelasticity(**values)))


def test_neo_hookean_keeps_the_shear_and_bulk_moduli():
    got = inputfile.neo_hookean(_rubber())
    mu, bulk = 0.8e6, 2 / 2.5e-9
    assert got["mu"] == pytest.approx(mu)
    assert got["lambda"] + 2 * got["mu"] / 3 == pytest.approx(bulk)
    scaled = inputfile.neo_hookean(_rubber(), stress=1e-6)  # written in MPa
    assert scaled["mu"] == pytest.approx(0.8)


@pytest.mark.parametrize("change", [{"model": "mooney_rivlin", "c01": 0.1e6}, {"d1": 0.0}])
def test_mooney_rivlin_and_incompressible_rubber_are_refused(change):
    with pytest.raises(InputError):
        inputfile.neo_hookean(_rubber(**change))


def _plastic(points, temperatures=(None,)) -> Material:
    curves = [{"temperature": t, "points": points} for t in temperatures]
    return Material(name="Steel", models=MaterialModels(plasticity={"curves": curves}))


def test_a_hardening_curve_is_a_function_of_plastic_strain():
    inp = inputfile.Input()
    got = inputfile._hardening(inp, _plastic([(0.0, 250e6), (0.5, 500e6)]), "h1")
    assert got == {"yield_stress": 250e6, "hardening_function": "h1"}
    text = inp.text()
    assert "type = PiecewiseLinear" in text and "y = '250000000 500000000'" in text


def test_one_point_is_perfectly_plastic_and_curves_by_temperature_are_refused():
    inp = inputfile.Input()
    got = inputfile._hardening(inp, _plastic([(0.0, 250e6)]), "h1")
    assert got == {"yield_stress": 250e6, "hardening_constant": 0.0}
    with pytest.raises(InputError):
        inputfile._hardening(inp, _plastic([(0.0, 250e6)], (293.0, 573.0)), "h2")


def _study(material: Material, **settings):
    p = Project(name="p")
    p.add(material)
    comp = Component(name="c", parts=[PartInstance(name="c", geometry=uuid4())], mesh=uuid4(),
                     materials=[MaterialAssignment(material=material.id,
                                                   selection="c/Body")])  # fmt: skip
    return p, comp, SolveStep(type="stationary", settings=settings)


def test_load_increments():
    elastic = Material(name="Steel")
    p, comp, step = _study(elastic)
    assert inputfile.load_increments(p, comp, step, {"solid_mechanics"}) == 1
    p, comp, step = _study(elastic, geometric_nonlinearity=True)
    assert inputfile.load_increments(p, comp, step, {"solid_mechanics"}) == 10
    p, comp, step = _study(_rubber())
    assert inputfile.load_increments(p, comp, step, {"solid_mechanics"}) == 10
    p, comp, step = _study(_plastic([(0.0, 250e6)]), increments=4)
    assert inputfile.load_increments(p, comp, step, {"solid_mechanics"}) == 4
    assert inputfile.load_increments(p, comp, step, {"heat_transfer"}) == 1
    p, comp, step = _study(elastic, increments=0)
    with pytest.raises(InputError):
        inputfile.load_increments(p, comp, step, {"solid_mechanics"})


def _loaded(feature):
    from puzzle.model.schema import Feature, Quantity

    steel = Material(name="Steel", properties={"density": Quantity(value=7850, unit="kg/m^3")})
    p, comp, _step = _study(steel)
    return p, comp, Feature(type=feature[0], selection=feature[1],
                            values={k: Quantity(value=v, unit=u)
                                    for k, (v, u) in feature[2].items()})  # fmt: skip


def test_body_loads_are_body_forces_on_the_body_adr_0111():
    """Gravity as ρ g per volume, ramped by t in a stepped step and written in N/mm³
    under mm and MPa; a rotation as ρ ω² times the distance from its axis; a body no
    material is on is refused. Solved: tests/integration/test_body_loads.py."""
    p, comp, g = _loaded(("gravity", "c/Body", {"gy": (-9.81, "m/s^2")}))
    inp = inputfile.Input()
    inputfile._body_loads(inp, p, comp, [g], {"c/Body": "G1"}, 1.0, 1.0, False)
    text = inp.text()
    assert "type = BodyForce" in text and "variable = disp_y" in text
    assert "disp_x" not in text and "function" not in text
    assert f"value = {inputfile._number(-7850 * 9.81)}" in text
    inp = inputfile.Input()
    inputfile._body_loads(inp, p, comp, [g], {"c/Body": "G1"}, inputfile.MM, inputfile.MPA,
                          True)  # fmt: skip
    text = inp.text()
    assert "function = ramp" in text and "expression = '1*t'" in text
    assert f"value = {inputfile._number(-7850 * 9.81 * 1e-9)}" in text

    p, comp, spin = _loaded(("rotation", "c/Body", {"omega": (100, "rad/s"), "x0": (0.1, "m")}))
    inp = inputfile.Input()
    inputfile._body_loads(inp, p, comp, [spin], {"c/Body": "G1"}, 1.0, 1.0, False)
    text = inp.text()
    assert f"value = {inputfile._number(7850 * 100.0**2)}" in text
    assert "expression = '((x - 0.1))'" in text  # about z through x = 0.1 m
    assert "expression = '((z - 0) - 1*(1*(z - 0)))'" in text  # nothing along the axis

    p, comp, elsewhere = _loaded(("gravity", "c/Other", {"gz": (-9.81, "m/s^2")}))
    with pytest.raises(InputError, match="body with a material"):
        inputfile._body_loads(inputfile.Input(), p, comp, [elsewhere], {"c/Other": "G2"},
                              1.0, 1.0, False)  # fmt: skip


def test_temperature_dependent_elasticity_reads_the_tables_adr_0111():
    """The table in SI from its unit; the coupling refused where the stress is
    incremental or hyperelastic, and where no material has a table (it would do nothing).
    Solved: tests/integration/test_moose.py test_a_hot_bar_softens_as_its_table_says."""
    from puzzle.materials import library_material
    from puzzle.model.schema import PropertyTable, TablePoint

    steel = library_material("structural_steel")
    curve = inputfile._elastic_curve(steel, "youngs_modulus")
    assert curve[0] == (293.15, 210e9) and curve[-1] == (1073.15, 18.9e9)
    assert inputfile._elastic_curve(steel, "poissons_ratio") == []
    soft = Material(name="Soft", tables={"youngs_modulus": PropertyTable(unit="GPa", points=[
        TablePoint(temperature=300, value=2), TablePoint(temperature=400, value=1)])})  # fmt: skip
    assert inputfile._elastic_curve(soft, "youngs_modulus") == [(300, 2e9), (400, 1e9)]
    inputfile._check_softened([(None, steel)], False)
    with pytest.raises(InputError, match="small"):
        inputfile._check_softened([(None, steel)], True)
    with pytest.raises(InputError, match="no material"):
        inputfile._check_softened([(None, Material(name="Plain"))], False)
