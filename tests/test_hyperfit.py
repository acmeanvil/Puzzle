"""Hyperelastic constants fitted to test data (ADR 0111, puzzle.materials.hyperfit)."""

from __future__ import annotations

import numpy as np
import pytest

from puzzle.materials import hyperfit
from puzzle.materials.hyperfit import AB_SERIES, MODES
from puzzle.model.schema import Hyperelasticity

MPA = 1e6
RUBBERS = {
    "neo_hookean": Hyperelasticity(model="neo_hookean", c10=0.4 * MPA),
    "mooney_rivlin": Hyperelasticity(model="mooney_rivlin", c10=0.3 * MPA, c01=0.05 * MPA),
    "yeoh": Hyperelasticity(model="yeoh", c10=0.4 * MPA, c20=-0.01 * MPA, c30=0.002 * MPA),
    "ogden": Hyperelasticity(
        model="ogden",
        mu1=0.63 * MPA,
        alpha1=1.3,
        mu2=0.0012 * MPA,
        alpha2=5.0,
        mu3=-0.01 * MPA,
        alpha3=-2.0,
    ),  # fmt: skip
    "arruda_boyce": Hyperelasticity(model="arruda_boyce", mu=0.4 * MPA, lambda_m=2.8),
}
# Each test's principal stretches, and how many faces the stretch does work on
PATHS = {
    "uniaxial": (lambda s: (s, s**-0.5, s**-0.5), 1),
    "equibiaxial": (lambda s: (s, s, s**-2), 2),
    "planar": (lambda s: (s, 1.0, 1 / s), 1),
}


def energy(h: Hyperelasticity, l1, l2, l3) -> float:
    """The incompressible strain energy from principal stretches, written out apart from
    hyperfit's stress formulas."""
    i1 = l1**2 + l2**2 + l3**2
    i2 = (l1 * l2) ** 2 + (l2 * l3) ** 2 + (l3 * l1) ** 2
    if h.model == "neo_hookean":
        return h.c10 * (i1 - 3)
    if h.model == "mooney_rivlin":
        return h.c10 * (i1 - 3) + h.c01 * (i2 - 3)
    if h.model == "yeoh":
        return h.c10 * (i1 - 3) + h.c20 * (i1 - 3) ** 2 + h.c30 * (i1 - 3) ** 3
    if h.model == "arruda_boyce":
        return h.mu * sum(c / h.lambda_m ** (2 * i - 2) * (i1**i - 3**i)
                          for i, c in enumerate(AB_SERIES, 1))  # fmt: skip
    return sum(2 * m / a**2 * (l1**a + l2**a + l3**a - 3) for m, a in h.ogden_terms())


@pytest.mark.parametrize("model", list(RUBBERS))
@pytest.mark.parametrize("mode", MODES)
def test_each_tests_stress_is_the_work_of_its_strain_energy(model, mode):
    """P = dW/dl over the faces pulled: the stress formulas follow from the energy."""
    h = RUBBERS[model]
    path, faces = PATHS[mode]
    for s in (0.6, 0.9, 1.3, 2.0, 3.5):
        d = 1e-6 * s
        work = (energy(h, *path(s + d)) - energy(h, *path(s - d))) / (2 * d) / faces
        assert hyperfit.nominal_stress(h, mode, s)[0] == pytest.approx(work, rel=1e-7)


def data_of(h: Hyperelasticity, modes=MODES) -> list[hyperfit.TestCurve]:
    s = {"uniaxial": np.linspace(0.7, 4.0, 15), "equibiaxial": np.linspace(1.05, 2.5, 10),
         "planar": np.linspace(1.05, 3.0, 10)}  # fmt: skip
    return [hyperfit.TestCurve(m, s[m], hyperfit.nominal_stress(h, m, s[m])) for m in modes]


@pytest.mark.parametrize("model", ["neo_hookean", "mooney_rivlin", "yeoh"])
def test_forms_linear_in_their_constants_are_recovered_exactly(model):
    h = RUBBERS[model]
    got = hyperfit.fit(data_of(h), model).material
    for name in ("c10", "c01", "c20", "c30"):
        assert getattr(got, name) == pytest.approx(getattr(h, name), rel=1e-9, abs=1e-3)


def test_arruda_boyce_finds_its_locking_stretch():
    h = RUBBERS["arruda_boyce"]
    got = hyperfit.fit(data_of(h), "arruda_boyce").material
    # measured 1.2e-9 and 7.2e-10: the bounded search's own tolerance
    assert got.lambda_m == pytest.approx(2.8, rel=1e-8)
    assert got.mu == pytest.approx(0.4 * MPA, rel=1e-8)


def test_ogden_recovers_its_three_pairs():
    """Ogden's three pairs for Treloar's rubber, as usually quoted (0.63, 0.0012, -0.01 MPa;
    1.3, 5, -2): found again, in some order (measured to 1.4e-15 in stress). Those
    constants are unstable in equibiaxial tension past a stretch of about 4, as said."""
    h = RUBBERS["ogden"]
    data = data_of(h)
    result = hyperfit.fit(data, "ogden", terms=3)
    for c in data:
        p = hyperfit.nominal_stress(result.material, c.mode, c.stretch)
        np.testing.assert_allclose(p, c.stress, rtol=1e-12)
    pairs = sorted(result.material.ogden_terms(), key=lambda t: t[1])
    np.testing.assert_allclose(pairs, sorted(h.ogden_terms(), key=lambda t: t[1]), rtol=1e-9)
    assert result.stable["equibiaxial"][1] == pytest.approx(3.98, rel=0.01)
    assert result.stable["uniaxial"] == pytest.approx(hyperfit.STABLE_RANGE)


def test_a_rubber_fitted_to_uniaxial_data_alone_is_warned_of():
    h = RUBBERS["mooney_rivlin"]
    result = hyperfit.fit(data_of(h, ["uniaxial"]), "mooney_rivlin")
    assert any("one kind of test" in w for w in result.warnings)
    one = hyperfit.fit(data_of(h, ["uniaxial"]), "neo_hookean")
    assert not any("one kind of test" in w for w in one.warnings)


def test_relative_and_absolute_errors_weigh_points_differently():
    """Neo-Hookean through Mooney-Rivlin data: the relative fit follows small strains,
    the absolute one large strains."""
    data = data_of(RUBBERS["mooney_rivlin"], ["uniaxial"])
    rel = hyperfit.fit(data, "neo_hookean").material.c10
    absolute = hyperfit.fit(data, "neo_hookean", relative=False).material.c10
    assert 0.3 * MPA < absolute < rel < 0.35 * MPA


def test_neo_hookean_is_stable_everywhere_and_a_softening_yeoh_is_not():
    stable = hyperfit.stability(RUBBERS["neo_hookean"])
    assert all(v == pytest.approx(hyperfit.STABLE_RANGE) for v in stable.values())
    soft = Hyperelasticity(model="yeoh", c10=0.4 * MPA, c20=-0.05 * MPA, c30=0.0)
    lo, hi = hyperfit.stability(soft)["uniaxial"]
    # dσ/dlnλ = 0 at the limit, worked out here on a fine grid of its own
    s = np.linspace(1.0, hi * 1.2, 200001)
    sigma = hyperfit.true_stress(soft, "uniaxial", s)
    first_fall = s[np.argmax(np.diff(sigma) <= 0)]
    assert hi == pytest.approx(first_fall, rel=3e-3)
    data = data_of(soft, ["uniaxial"])
    assert any("unstable inside" in w for w in hyperfit.fit(data, "yeoh").warnings)


def test_d1_from_a_poisson_ratio():
    data = data_of(RUBBERS["neo_hookean"])
    got = hyperfit.fit(data, "neo_hookean", poisson=0.49).material
    mu0 = 0.8 * MPA
    assert got.d1 == pytest.approx(2 / (2 * mu0 * 1.49 / (3 * 0.02)), rel=1e-9)
    assert hyperfit.fit(data, "neo_hookean", d1=1e-9).material.d1 == 1e-9
    with pytest.raises(ValueError, match="below 0.5"):
        hyperfit.fit(data, "neo_hookean", poisson=0.5)


def test_a_test_read_from_text_takes_its_header_unit_and_strain_kind():
    text = "strain, stress [psi]\n0.0, 0\n0.5, 100\n1.0, 180\n"
    c = hyperfit.read_curve(text, "uniaxial")
    np.testing.assert_allclose(c.stretch, [1.0, 1.5, 2.0])
    np.testing.assert_allclose(c.stress, np.array([0, 100, 180]) * 6894.757293168, rtol=1e-9)
    c = hyperfit.read_curve("1.5\t2\n2.0\t4\n", "planar", stress_unit="MPa",
                            strain_kind="stretch", true_stress=True)  # fmt: skip
    np.testing.assert_allclose(c.stress, [2e6 / 1.5, 2e6])
    with pytest.raises(ValueError, match="fewer than two"):
        hyperfit.read_curve("strain stress\n0.1 1\n", "uniaxial")


def test_an_agent_fits_a_rubber_and_submits_its_constants(tmp_path):
    """MCP material_fit_hyperelastic: the fit from pasted text and a file in the project,
    and the edit it returns sets the material's hyperelasticity when submitted."""
    import asyncio

    from puzzle.agent.mcp import build_server
    from puzzle.commands.session import Session
    from puzzle.model.schema import Material, Project
    from puzzle.project import load_project, save_project

    h = RUBBERS["mooney_rivlin"]
    uni = np.array([1.2, 1.5, 2.0, 3.0])
    rows = lambda s, mode: "\n".join(  # noqa: E731
        f"{a - 1:.17g}, {p / MPA:.17g}" for a, p in zip(s, hyperfit.nominal_stress(h, mode, s),
                                                        strict=True))  # fmt: skip
    (tmp_path / "planar.csv").write_text("strain, stress [MPa]\n" + rows(uni, "planar"),
                                         encoding="utf-8")  # fmt: skip
    p = Project(name="rubber")
    p.add(Material(name="Rubber"))
    save_project(p, tmp_path)
    server = build_server(tmp_path, "test")

    def call(name, args):
        return asyncio.run(server.call_tool(name, args)).structured_content

    out = call("material_fit_hyperelastic", {
        "tests": [{"mode": "uniaxial", "data": rows(uni, "uniaxial")},
                  {"mode": "planar", "file": "planar.csv"}],
        "model": "mooney_rivlin", "poisson": 0.49, "material": "Rubber"})  # fmt: skip
    assert out["constants"]["c01"] == pytest.approx(0.05 * MPA, rel=1e-9)
    assert out["r2"]["planar"] == pytest.approx(1.0)
    assert Session(tmp_path).submit(out["command"]).status == "applied"
    got = next(iter(load_project(tmp_path).of_type(Material))).models.hyperelasticity
    assert (got.model, got.c10) == ("mooney_rivlin", pytest.approx(0.3 * MPA, rel=1e-9))
    assert got.d1 > 0
    outside = [{"mode": "uniaxial", "file": "../outside.csv"}]
    with pytest.raises(Exception, match="no file '../outside.csv' in the project"):
        call("material_fit_hyperelastic", {"tests": outside, "model": "yeoh"})


def test_too_few_points_and_unknown_models_are_refused():
    one = [hyperfit.TestCurve("uniaxial", [1.0, 1.5, 2.0], [0, 1e5, 2e5])]
    with pytest.raises(ValueError, match="at least 3 points"):
        hyperfit.fit(one, "yeoh")
    with pytest.raises(ValueError, match="strain energy is one of"):
        hyperfit.fit(one, "gent")
    with pytest.raises(ValueError, match="uniaxial, equibiaxial or planar"):
        hyperfit.TestCurve("shear", [1.1], [1.0])
