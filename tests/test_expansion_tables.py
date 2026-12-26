"""Expansion tables (ADR 0117 step 1): integrated strain or mean coefficients turned into
the secant form CalculiX and Code_Aster take, exact at every table temperature; NIST's
cryogenic fits in the generic library; what each writer writes or refuses. The solves are
`tests/integration/test_cryogenic_bolts.py`."""

import re
import sys
from pathlib import Path

import numpy as np
import pytest

from puzzle.materials import expansion as ex
from puzzle.materials import library_material
from puzzle.model.schema import Material, PropertyTable, Quantity, TablePoint

sys.path.insert(0, str(Path(__file__).parent / "integration"))


def _material(**tables) -> Material:
    return Material(name="M", properties={"thermal_expansion": Quantity(value=1e-5, unit="1/K")},
                    tables={k: PropertyTable(unit=u, reference_temperature=ref, points=[
                        TablePoint(temperature=t, value=v) for t, v in pts])
                        for k, (u, ref, pts) in tables.items()})  # fmt: skip


STRAINS = [(4.0, -3.0e-3), (77.0, -2.8e-3), (150.0, -2.0e-3), (293.15, 0.0), (400.0, 1.9e-3)]


@pytest.mark.parametrize("reference", [293.15, 77.0, 400.0])
def test_a_strain_table_is_exact_at_its_points_from_any_reference(reference):
    """eps(T) - eps(T_ref) at every table temperature, whatever the stress-free one."""
    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    zero, pairs = ex.secant(m)
    assert zero == 293.15  # the point of least strain
    assert pairs[3][1] == pytest.approx((1.9e-3 - (-2.0e-3)) / (400 - 150))  # the slope there
    eps = dict(STRAINS)
    for t, e in STRAINS:
        assert ex.strain(m, t, reference) == pytest.approx(e - eps[reference], abs=1e-15)


def test_a_strain_table_s_zero_may_be_anywhere():
    """Only differences count: the same table shifted by a constant gives the same strains."""
    shifted = [(t, e + 7e-4) for t, e in STRAINS]
    a = _material(thermal_strain=("dimensionless", None, STRAINS))
    b = _material(thermal_strain=("dimensionless", None, shifted))
    for t, _ in STRAINS:
        assert ex.strain(b, t, 293.15) == pytest.approx(ex.strain(a, t, 293.15), abs=1e-15)


def test_a_mean_coefficient_table_is_written_as_given():
    """Mean coefficients from 293.15 K are already the secant form: strain at T from a
    reference T_r is a(T)(T - 293.15) - a(T_r)(T_r - 293.15); the table's unit is kept."""
    pts = [(77.0, 9e-6), (293.15, 12e-6), (500.0, 13e-6)]
    m = _material(thermal_expansion=("1/K", 293.15, pts))
    zero, pairs = ex.secant(m)
    assert zero == 293.15
    assert [v for pair in pairs for v in pair] == pytest.approx([v for pair in pts for v in pair])
    assert ex.strain(m, 77.0, 500.0) == pytest.approx(9e-6 * (77 - 293.15) - 13e-6 * (500 - 293.15))
    micro = _material(thermal_expansion=("1/MK", 293.15, [(t, a * 1e6) for t, a in pts]))
    flat = [v for pair in ex.secant(micro)[1] for v in pair]
    assert flat == pytest.approx([v for pair in pts for v in pair])


def test_tables_are_used_only_when_the_physics_says_so():
    from types import SimpleNamespace

    from puzzle.model.schema import Physics

    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    off = SimpleNamespace(physics=[Physics(type="solid_mechanics")])
    on = SimpleNamespace(physics=[Physics(type="solid_mechanics", settings={ex.SETTING: True})])
    assert ex.used(m, off) is None and ex.used(m, on) is not None
    assert ex.strain(m, 77.0, 293.15, tables=False) == pytest.approx(1e-5 * (77 - 293.15))


def test_mean_strain_along_a_linear_temperature_is_exact():
    """A bolt from 77 K to 293.15 K: the average of the secant form's strain, against a
    fine trapezoid sum (the strain is quadratic between table points)."""
    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    form = ex.secant(m)
    ts = np.linspace(77.0, 350.0, 200001)
    fine = np.trapezoid([ex.secant_strain(form, t, 293.15) for t in ts], ts) / (350 - 77)
    assert ex.mean_strain(m, 77.0, 350.0, 293.15) == pytest.approx(fine, rel=1e-9)
    assert ex.mean_strain(m, 350.0, 77.0, 293.15) == pytest.approx(fine, rel=1e-9)


@pytest.mark.parametrize(("key", "at_4k", "at_77k"), [
    ("stainless_steel_304", -300.04, -279.890),  # NIST: -300.04 below 23 K
    ("aluminium_6061_t6", -415.45, -388.732),
    ("titanium_ti6al4v", -173.61, -162.324),
])  # fmt: skip
def test_the_library_carries_nist_s_cryogenic_contraction(key, at_4k, at_77k):
    """The generic 304, 6061-T6 and Ti-6Al-4V carry NIST's fits as strain tables, each
    point crediting the NIST source: (L - L293)/L293 x 1e5 at 4 and 77 K, the fit's
    values to the table's five digits; read from 293.15 K (the fit's 0.3e-5 there)."""
    m = library_material(key)
    table = m.tables["thermal_strain"]
    assert "NIST" in m.sources[table.points[0].source]
    assert table.at(4.0) * 1e5 == pytest.approx(at_4k, abs=5e-3)
    assert table.at(77.0) * 1e5 == pytest.approx(at_77k, abs=5e-3)
    eps293 = table.at(293.15)
    assert ex.strain(m, 77.0, 293.15) == pytest.approx(table.at(77.0) - eps293, rel=1e-12)


def test_the_nist_fit_is_held_below_its_low_temperature():
    c = [-2.9554e2, -3.9811e-1, 9.2683e-3, -2.0261e-5, 1.7127e-8]
    assert ex.nist_strain(c, 10.0, 23.0, -300.04) == pytest.approx(-300.04e-5, rel=1e-12)
    assert ex.nist_strain(c, 23.0, 23.0, -300.04) == pytest.approx(-300.04e-5, rel=1e-4)


def test_a_strain_table_answers_for_the_coefficient():
    """A material with only a strain table is not missing its expansion (registry)."""
    from puzzle.materials.registry import missing

    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    del m.properties["thermal_expansion"]
    assert missing(m, {"thermal_expansion"}) == []


def test_a_bolt_s_growth_follows_the_table():
    from puzzle.adapters.common import bolt_growth

    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    assert bolt_growth(m, 0.04, 77.0, 77.0, 293.15, tables=True) == pytest.approx(0.04 * -2.8e-3)
    assert bolt_growth(m, 0.04, 77.0, 77.0, 293.15) == pytest.approx(0.04 * 1e-5 * (77 - 293.15))


# The writers, through `run_study` stopped before the solver (tests/written_or_refused.py)


def _written(tmp_path, solver, tables=True):
    pytest.importorskip("OCP")
    import written_or_refused as wor
    from bolt_thermal_joint import heat, joint

    from puzzle.project import save_project
    from puzzle.solve import run_study

    p, study, comp = joint(solver, "beam", sleeve="titanium_ti6al4v", steel="stainless_steel_304")
    comp.physics[0].settings[ex.SETTING] = tables
    comp.physics[0].features.append(heat("S/Body", 77.0))
    root, work = tmp_path / "p", tmp_path / "w"
    save_project(p, root)
    with wor.no_solver(), pytest.raises(wor._Stopped):
        run_study(p, study.id, root, work)
    return work


def test_calculix_writes_the_secant_table(tmp_path):
    """*EXPANSION, ZERO=293.15 then "alpha, T" lines, the 77 K one (eps(77) - eps(293.15))
    / (77 - 293.15); off, the single coefficient alone."""
    deck = (_written(tmp_path / "on", "calculix") / "job.inp").read_text(encoding="utf-8")
    cards = re.findall(r"\*EXPANSION, ZERO=([0-9.]+)\n((?:[-0-9.eE+]+, [0-9.]+\n)+)", deck)
    assert len(cards) == 1  # the sleeve: the beam bolt's growth is its growth node's
    m = library_material("titanium_ti6al4v")
    table = m.tables["thermal_strain"]
    want = (table.at(77.0) - table.at(293.15)) / (77.0 - 293.15)
    rows = {float(t): float(a) for a, t in (r.split(", ") for r in cards[0][1].split("\n") if r)}
    assert float(cards[0][0]) == 293.15
    assert rows[77.0] == pytest.approx(want, rel=1e-9)
    deck = (_written(tmp_path / "off", "calculix", tables=False) / "job.inp").read_text(
        encoding="utf-8")  # fmt: skip
    assert "*EXPANSION, ZERO=293.15\n8.6e-06\n" in deck


def test_code_aster_writes_elas_fo(tmp_path):
    """ELAS_FO with ALPHA a function of TEMP and TEMP_DEF_ALPHA its zero, the other
    constants DEFI_CONSTANTE; the bolt's beam material too."""
    comm = (_written(tmp_path, "code_aster") / "job.comm").read_text(encoding="utf-8")
    assert comm.count("ELAS_FO=_F(") == 2
    assert "TEMP_DEF_ALPHA=293.15" in comm
    assert "E=DEFI_CONSTANTE(VALE=113800000000)" in comm
    assert "PROL_GAUCHE='CONSTANT', PROL_DROITE='CONSTANT'" in comm


def test_a_strain_table_stands_in_only_with_tables_on():
    """Off, the writers want the single coefficient, so a material with a table alone is
    an incomplete material before the run, not a writer's late refusal (review)."""
    from puzzle.materials.registry import missing

    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    del m.properties["thermal_expansion"]
    assert missing(m, {"thermal_expansion"}, expansion_tables=False) == ["thermal_expansion"]
    mean = _material(thermal_expansion=("1/K", 293.15, [(100.0, 9e-6), (293.15, 1e-5)]))
    assert missing(mean, {"thermal_expansion"}, expansion_tables=False) == []  # its value


def test_only_a_cryogenic_table_warns_when_unused():
    """The structural steel's EN table above room temperature stays quiet."""
    assert ex.cryogenic(_material(thermal_strain=("dimensionless", None, STRAINS)))
    assert ex.cryogenic(
        _material(thermal_expansion=("1/K", 293.15, [(77.0, 8e-6), (293.15, 1e-5)]))
    )
    assert not ex.cryogenic(library_material("structural_steel"))
    assert not ex.cryogenic(_material())


@pytest.mark.parametrize("beside", ["plasticity", "shells"])
def test_a_table_beside_what_was_not_measured_is_refused(beside):
    from types import SimpleNamespace

    from puzzle.adapters.common import InputError, check_expansion_scope
    from puzzle.model.schema import HardeningCurve, Physics, Plasticity

    m = _material(thermal_strain=("dimensionless", None, STRAINS))
    on = [Physics(type="solid_mechanics", settings={ex.SETTING: True})]
    comp = SimpleNamespace(physics=on, shell_sections=[])
    check_expansion_scope(m, comp, "CalculiX")  # elastic solids: written
    if beside == "plasticity":
        m.models.plasticity = Plasticity(curves=[HardeningCurve(points=[(0.0, 2.5e8)])])
    else:
        comp.shell_sections = [object()]
    with pytest.raises(InputError) as err:
        check_expansion_scope(m, comp, "CalculiX")
    assert err.value.code == "unsupported" and beside in str(err.value)
    comp.physics = [Physics(type="solid_mechanics")]
    check_expansion_scope(m, comp, "CalculiX")  # off: the single value, as before
