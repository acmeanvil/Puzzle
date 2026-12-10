"""The strain energies beyond Mooney-Rivlin (ADR 0111): Yeoh, Ogden and Arruda-Boyce, as
stored, written by CalculiX, and refused where a solver can't write them. Solved against
closed forms in tests/integration/test_hyperelasticity.py."""

import pytest
from pydantic import ValidationError

from puzzle.adapters.common import InputError
from puzzle.model.schema import Hyperelasticity, Material, MaterialModels, Quantity


def rubber(**h) -> Material:
    return Material(name="Rubber", properties={"density": Quantity(value=1100, unit="kg/m^3")},
                    models=MaterialModels(hyperelasticity=Hyperelasticity(**h)))  # fmt: skip


OGDEN = {"model": "ogden", "mu1": 0.63e6, "alpha1": 1.3, "mu2": 0.0012e6, "alpha2": 5.0,
         "mu3": -0.01e6, "alpha3": -2.0, "d1": 1e-9}  # fmt: skip


def test_an_older_rubber_is_stored_as_it_was():
    """The constants added later stay out of the file at 0, so its hash and run key hold."""
    h = Hyperelasticity(model="mooney_rivlin", c10=0.4e6, c01=0.1e6, d1=1e-9)
    assert h.model_dump() == {"model": "mooney_rivlin", "c10": 0.4e6, "c01": 0.1e6, "d1": 1e-9}
    assert Hyperelasticity.model_validate(h.model_dump()) == h
    y = Hyperelasticity(model="yeoh", c10=0.4e6, c20=-0.04e6, d1=1e-9)
    assert y.model_dump(mode="json")["c20"] == -0.04e6 and "c30" not in y.model_dump()


@pytest.mark.parametrize("bad, words", [
    ({"model": "neo_hookean", "c10": 0.0}, "C10 > 0"),
    ({"model": "yeoh", "c10": -1.0, "c20": 1.0}, "C10 > 0"),
    ({"model": "ogden", "mu1": 1e6, "alpha1": 0.0}, "alpha nonzero"),
    ({"model": "ogden", "mu1": -1e6, "alpha1": 2.0}, r"mu1 \+ mu2 \+ mu3 > 0"),
    ({"model": "arruda_boyce", "mu": 1e6, "lambda_m": 1.0}, "lambda_m > 1"),
    ({"model": "neo_hookean", "c10": 1e6, "d1": -1.0}, "D1 must be"),
])  # fmt: skip
def test_each_model_asks_for_its_constants(bad, words):
    with pytest.raises(ValidationError, match=words):
        Hyperelasticity(**bad)


def test_shear_moduli():
    assert Hyperelasticity(model="yeoh", c10=0.4e6, c20=5.0).shear_modulus() == 0.8e6
    assert Hyperelasticity(**OGDEN).shear_modulus() == pytest.approx(0.6212e6)
    ab = Hyperelasticity(model="arruda_boyce", mu=1.0, lambda_m=1e6)
    assert ab.shear_modulus() == pytest.approx(1.0)  # no locking: mu itself


def test_calculix_writes_each_card():
    from puzzle.adapters.calculix.inp import NO_VOLUME_TERM, _hyperelastic_cards

    yeoh = _hyperelastic_cards(Hyperelasticity(model="yeoh", c10=4e5, c20=-4e4, c30=1e4,
                                               d1=1e-9))  # fmt: skip
    assert yeoh[0] == "*HYPERELASTIC, YEOH"
    assert [float(v) for v in yeoh[1].split(",")] == [4e5, -4e4, 1e4, 1e-9, NO_VOLUME_TERM,
                                                       NO_VOLUME_TERM]  # fmt: skip
    ab = _hyperelastic_cards(Hyperelasticity(model="arruda_boyce", mu=8e5, lambda_m=3, d1=2e-9))
    assert ab == ["*HYPERELASTIC, ARRUDA-BOYCE", "800000, 3, 2e-09"]
    ogden = _hyperelastic_cards(Hyperelasticity(**OGDEN))
    assert ogden[0] == "*HYPERELASTIC, OGDEN, N=3"
    rows = [[float(v) for v in r.split(",")] for r in ogden[1:]]
    assert [len(r) for r in rows] == [8, 1]  # eight a line
    assert rows[0][:6] == [0.63e6, 1.3, 1200, 5, -1e4, -2] and rows[0][6] == 1e-9
    two = _hyperelastic_cards(Hyperelasticity(model="ogden", mu1=1e6, alpha1=2, d1=1e-9))
    assert two == ["*HYPERELASTIC, OGDEN, N=1", "1000000, 2, 1e-09"]


@pytest.mark.parametrize("h, ok", [
    ({"model": "yeoh", "c10": 4e5, "c20": 2e4, "d1": 1e-9}, True),
    ({"model": "yeoh", "c10": 4e5, "c20": 2e4, "c30": 1e4, "d1": 1e-9}, False),
    (OGDEN, False),
    ({"model": "arruda_boyce", "mu": 8e5, "lambda_m": 3, "d1": 1e-9}, False),
])  # fmt: skip
def test_code_aster_writes_yeoh_without_c30_only(h, ok):
    from puzzle.adapters.code_aster.comm import _material

    if ok:
        assert "C20=20000" in _material(rubber(**h), thermal=False)
    else:
        with pytest.raises(InputError, match="CalculiX solves it"):
            _material(rubber(**h), thermal=False)


def test_fenicsx_refuses_ogden_and_passes_the_others():
    from puzzle.adapters.fenicsx.case import _hyperelastic

    with pytest.raises(InputError, match="Ogden"):
        _hyperelastic(rubber(**OGDEN))
    y = _hyperelastic(rubber(model="yeoh", c10=4e5, c20=-4e4, c30=1e4, d1=1e-9))
    assert y["hyperelastic"] == {"c10": 4e5, "c01": 0.0, "d1": 1e-9, "c20": -4e4, "c30": 1e4}
    ab = _hyperelastic(rubber(model="arruda_boyce", mu=8e5, lambda_m=3, d1=0.0))
    assert ab["hyperelastic"]["lambda_m"] == 3 and ab["hyperelastic"]["mu"] == 8e5


def test_moose_refuses_the_other_forms():
    from puzzle.adapters.moose.inputfile import neo_hookean

    with pytest.raises(InputError, match="not Yeoh .written by CalculiX and FEniCSx"):
        neo_hookean(rubber(model="yeoh", c10=4e5, d1=1e-9), 1.0)
    with pytest.raises(InputError, match="CalculiX, Code_Aster and FEniCSx"):
        neo_hookean(rubber(model="mooney_rivlin", c10=4e5, c01=1e5, d1=1e-9), 1.0)
