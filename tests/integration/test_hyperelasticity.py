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


# The other strain energies' constants (Pa): Yeoh's softening then stiffening terms,
# "yeoh2" without C30 (all Code_Aster takes); Treloar's rubber as Ogden fitted it, three
# pairs (nine constants with the D's: two lines of the card); Arruda-Boyce locking at 3
FORMS = {
    "yeoh": {"model": "yeoh", "c10": 0.4e6, "c20": -0.04e6, "c30": 0.01e6},
    "yeoh2": {"model": "yeoh", "c10": 0.4e6, "c20": 0.02e6},
    "ogden": {
        "model": "ogden",
        "mu1": 0.63e6,
        "alpha1": 1.3,
        "mu2": 0.0012e6,
        "alpha2": 5.0,
        "mu3": -0.01e6,
        "alpha3": -2.0,
    },  # fmt: skip
    "arruda_boyce": {"model": "arruda_boyce", "mu": 0.8e6, "lambda_m": 3.0},
}
AB_SERIES = (1 / 2, 1 / 20, 11 / 1050, 19 / 7000, 519 / 673750)


def constants(model: str) -> dict:
    if model in FORMS:
        return dict(FORMS[model])
    return {"model": model, "c10": C10, "c01": C01 if model == "mooney_rivlin" else 0.0}


def rubber_bar(solver: str, model: str, stretch: float, increments: int = 20):
    from puzzle.model.schema import Hyperelasticity, Material, MaterialModels, Quantity

    p = plastic_bar(solver, increments=increments, strain=stretch - 1, large=True)
    rubber = next(o for o in p.objects.values() if isinstance(o, Material))
    rubber.name = "Rubber"
    h = Hyperelasticity(**constants(model), d1=1.0)
    h.d1 = 2 / (1000 * h.shear_modulus())  # the bulk modulus 1000 times the shear modulus
    rubber.properties = {"density": Quantity(value=1100, unit="kg/m^3")}
    rubber.models = MaterialModels(hyperelasticity=h)
    return p


def nominal(model: str, stretch: float) -> float:
    """Incompressible uniaxial tension's nominal stress, P = dW/dlambda."""
    c = constants(model)
    lam = stretch
    i1 = lam**2 + 2 / lam
    if c["model"] == "ogden":
        pairs = [(c[f"mu{i}"], c[f"alpha{i}"]) for i in (1, 2, 3)]
        return sum(2 * m / a * (lam ** (a - 1) - lam ** (-a / 2 - 1)) for m, a in pairs)
    if c["model"] == "arruda_boyce":  # 2 (lambda - lambda^-2) dW/dI1
        dw = c["mu"] * sum((i + 1) * k / c["lambda_m"] ** (2 * i) * i1**i
                           for i, k in enumerate(AB_SERIES))  # fmt: skip
        return 2 * (lam - lam**-2) * dw
    if c["model"] == "yeoh":
        x = i1 - 3
        return 2 * (lam - lam**-2) * (c["c10"] + 2 * c.get("c20", 0) * x
                                      + 3 * c.get("c30", 0) * x**2)  # fmt: skip
    return 2 * (c["c10"] + c["c01"] / lam) * (lam - lam**-2)


@over("calculix", "code_aster", "moose", "fenicsx")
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


# Which solver writes which of the other forms (the rest refuse them up front)
SOLVES = {
    "calculix": {"yeoh", "yeoh2", "ogden", "arruda_boyce"},
    "fenicsx": {"yeoh", "yeoh2", "arruda_boyce"},
    "code_aster": {"yeoh2"},
}


@over("calculix", "code_aster", "fenicsx")
@pytest.mark.parametrize("model", list(FORMS))
@pytest.mark.parametrize("stretch", [1.5, 0.7])
def test_the_other_strain_energies_follow_their_closed_forms(solver, model, stretch, tmp_path):
    """Yeoh, Ogden and Arruda-Boyce (ADR 0111): the same bar, nearly incompressible."""
    if model not in SOLVES[solver]:
        pytest.skip(f"{solver} refuses {model} (tests/test_hyperelastic_forms.py)")
    p = rubber_bar(solver, model, stretch)
    study = next(s for s in p.objects.values() if s.name == "Pull")
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    last = run.results.steps[-1].fields
    tip = run.mesh.groups["Bar/Tip"].node_ids
    force = float(last["reaction_force"].at(tip)[:, 0].sum())
    expected = nominal(model, stretch) * AREA
    print(f"{solver} {model} at {stretch}: force {force:.6g} N ({expected:.6g}), "
          f"{force / expected - 1:+.3%}")  # fmt: skip
    assert force == pytest.approx(expected, rel=1e-3)


@over("fenicsx")
@pytest.mark.parametrize("model", ["neo_hookean", "mooney_rivlin", "yeoh", "arruda_boyce"])
@pytest.mark.parametrize("stretch", [1.5, 0.7])
def test_a_fully_incompressible_bar_is_the_closed_form(solver, model, stretch, tmp_path):
    """D1 = 0 (ADR 0111): FEniCSx solves displacement and pressure (Taylor-Hood), J = 1
    held exactly, so the closed form above is the answer itself: the stretch is
    homogeneous and quadratic elements hold it whole. The sides draw in by
    lambda^-1/2. CalculiX and Code_Aster refuse D1 = 0 (Code_Aster's mixed elements,
    3D_INCO_UPG, don't take ELAS_HYPER's Green-Lagrange strain)."""
    from puzzle.model.schema import Material

    p = rubber_bar(solver, model, stretch)
    rubber = next(o for o in p.objects.values() if isinstance(o, Material))
    rubber.models.hyperelasticity.d1 = 0.0
    study = next(s for s in p.objects.values() if s.name == "Pull")
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    last = run.results.steps[-1].fields
    tip = run.mesh.groups["Bar/Tip"].node_ids
    force = float(last["reaction_force"].at(tip)[:, 0].sum())
    expected = nominal(model, stretch) * AREA
    ids = last["displacement"].ids
    xyz = run.mesh.node_coords(ids)
    side = np.abs(last["displacement"].values[:, 1] - (stretch**-0.5 - 1) * xyz[:, 1]).max()
    print(f"{model} at {stretch}, incompressible: force {force:.12g} N ({expected:.12g}), "
          f"{force / expected - 1:+.2e}; sides off lambda^-1/2 by {side:.2e} m")  # fmt: skip
    # measured at most 2.9e-15 (Arruda-Boyce at 0.7), the sides 8e-18 m
    assert force == pytest.approx(expected, rel=1e-10)
    assert side < 1e-12
