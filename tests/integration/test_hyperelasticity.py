"""Hyperelasticity (ADR 0111, item 3): a rubber bar stretched in uniaxial tension, against
the closed form for an incompressible material.

The bar of plastic_bar.py (10 x 10 x 100 mm, symmetry supports, the +x end moved) is
stretched to lambda = 1 + strain. For an incompressible Mooney-Rivlin material the
nominal stress (force over the original area) is

    P = 2 (C10 + C01 / lambda) (lambda - lambda^-2)

Neo-Hookean is C01 = 0. The material here is nearly incompressible (2/D1, the bulk
modulus, 1000 times the initial shear modulus 2 (C10 + C01)), which moves the answer by
about the ratio of the two. Stretched and compressed, since rubber stiffens one way and
softens the other.
"""

import numpy as np
import pytest
from plastic_bar import L, plastic_bar
from solvers import over

from puzzle.solve import run_study

C10, C01 = 0.4e6, 0.1e6
AREA = 1e-4


def rubber_bar(solver: str, model: str, stretch: float, increments: int = 20):
    from puzzle.model.schema import Hyperelasticity, Material, MaterialModels, Quantity

    p = plastic_bar(solver, increments=increments, strain=stretch - 1, large=True)
    rubber = next(o for o in p.objects.values() if isinstance(o, Material))
    rubber.name = "Rubber"
    c01 = C01 if model == "mooney_rivlin" else 0.0
    mu = 2 * (C10 + c01)
    rubber.properties = {"density": Quantity(value=1100, unit="kg/m^3")}
    rubber.models = MaterialModels(
        hyperelasticity=Hyperelasticity(model=model, c10=C10, c01=c01, d1=2 / (1000 * mu))
    )
    return p


def nominal(model: str, stretch: float) -> float:
    c01 = C01 if model == "mooney_rivlin" else 0.0
    return 2 * (C10 + c01 / stretch) * (stretch - stretch**-2)


@over("calculix", "code_aster", "moose")
@pytest.mark.parametrize("model", ["neo_hookean", "mooney_rivlin"])
@pytest.mark.parametrize("stretch", [1.5, 0.7])
def test_a_rubber_bar_stretches_as_the_closed_form_says(solver, model, stretch, tmp_path):
    if solver == "moose" and model == "mooney_rivlin":
        pytest.skip("MOOSE has no Mooney-Rivlin material: refused (inputfile.neo_hookean)")
    p = rubber_bar(solver, model, stretch)
    study = next(s for s in p.objects.values() if s.name == "Pull")
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    last = run.results.steps[-1].fields
    tip = run.mesh.groups["Bar/Tip"].node_ids
    force = float(last["reaction_force"].at(tip)[:, 0].sum())
    reach = float(np.mean(last["displacement"].at(tip)[:, 0]))
    expected = nominal(model, stretch) * AREA
    print(f"{solver} {model} at {stretch}: force {force:.6g} N ({expected:.6g}), "
          f"{force / expected - 1:+.3%}; tip {reach * 1e3:.4f} mm")  # fmt: skip
    assert reach == pytest.approx((stretch - 1) * L, rel=1e-6)
    assert force == pytest.approx(expected, rel=1e-3)  # measured within 0.06 %
