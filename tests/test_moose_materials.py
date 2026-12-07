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
