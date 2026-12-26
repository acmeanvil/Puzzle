"""Preloaded bolts cooled to 77 K and 4 K (ADR 0117 step 1), with expansion from NIST's
integrated-strain tables, on CalculiX and Code_Aster, against the two-spring joint.

The joint is `bolt_thermal_joint.py`'s (a sleeve 40 mm long clamped by one bolt), its
structural physics with `temperature_dependent_expansion` on. A free length mismatch
delta changes the bolt force by delta / C, C = 1/k_b + 1/k_c; cooled uniformly from
293.15 K to T, delta = (eps_c(T) - eps_b(T)) L, each eps the material's integrated
strain from 293.15 K: the generic library's NIST tables, read at their own points (77 K
and 4 K are table points, where both solvers' secant forms are exact). The stiffnesses
as in `test_bolt_thermal.py`: a beam bolt's k_b = E A / L exactly and k_c from the
preload step; a modelled bolt's C from an adjustment run.

The joints: a 304 stainless bolt on a 6061-T6 aluminium sleeve, preloaded to 20 kN,
which loses most of it (aluminium contracts 0.39 % to 77 K, stainless 0.28 %); a 304
bolt on a Ti-6Al-4V sleeve, which gains (titanium contracts 0.16 %).
"""

import numpy as np
import pytest
from bolt_thermal_joint import D_BEAM, T_REF, L, heat, joint
from solvers import over
from test_bolt_thermal import _beam_force, _by_step, _modelled_force, _run, _stretch

from puzzle.materials import library_material
from puzzle.materials.expansion import SETTING, strain
from puzzle.model.schema import Feature, SolveStep

COLD = (77.0, 4.0)  # K
E_SS = 193e9  # 304 stainless, Pa (generic.toml)
# the weak springs per area, times E/L: Code_Aster natively on Windows calls the preload
# step singular at 1e-6 (as `test_bolt_thermal.py`'s beam tests there); 1e-4 solves
SPRINGS = {"calculix": 1e-6, "code_aster": 1e-4}


def _eps(key: str, t: float) -> float:
    """The material's integrated strain at t from the reference, from its table."""
    return strain(library_material(key), t, T_REF)


def _cooled(p, study, comp, selections):
    """Steps: the preload, then each temperature of COLD on `selections`, tables on."""
    comp.physics[0].settings[SETTING] = True
    for k, t in enumerate(COLD, start=2):
        comp.physics[0].features += [heat(s, t, steps=[k]) for s in selections]
    study.steps = [SolveStep(type="stationary") for _ in range(len(COLD) + 1)]


@over("calculix", "code_aster")
@pytest.mark.parametrize("sleeve", ["aluminium_6061_t6", "titanium_ti6al4v"])
def test_a_beam_bolt_cooled_to_77_and_4_kelvin(tmp_path, solver, sleeve):
    """A 304 beam bolt preloaded to 20 kN, then cooled to 77 K and 4 K: each force is
    F0 + (eps_c - eps_b) L / C from the tables' strains, the change to 5e-4 (measured:
    CalculiX 1.7e-5 of it; Code_Aster 2.7e-4 on aluminium, 1.1e-4 on titanium, its
    stiffer weak springs holding the sleeve a little). On aluminium the bolt keeps half
    its preload at 77 K (9992 N of 20 kN on CalculiX); room coefficients would have
    said 7478 N, a change 25 % too large, and 3249 N at 4 K (58 %); on titanium it gains
    12.8 kN, which room coefficients make 20.5 kN (60 %) and at 4 K 27.4 against 13.8
    (99 %)."""
    f0 = 20e3
    p, study, comp = joint(solver, "beam", sleeve=sleeve, steel="stainless_steel_304",
                           preload=f0, springs=SPRINGS[solver])  # fmt: skip
    _cooled(p, study, comp, ["S/Body"])
    run = _run(tmp_path, f"beam-{sleeve}", p, study)
    first, *cold = _by_step(run)
    k_b = E_SS * np.pi * D_BEAM**2 / 4 / L
    k_c = f0 / -_stretch(run, first)
    c = 1 / k_b + 1 / k_c
    want = [f0 + (_eps(sleeve, t) - _eps("stainless_steel_304", t)) * L / c for t in COLD]
    got = [_beam_force(s) for s in cold]
    room = [f0 + (library_material(sleeve).properties["thermal_expansion"].to_si()
                  - 17.3e-6) * (t - T_REF) * L / c for t in COLD]  # fmt: skip
    print(f"{solver} {sleeve} beam bolt: preload {_beam_force(first):.6g} N; at 77 K "
          f"{got[0]:.6g} N ({want[0]:.6g}), 4 K {got[1]:.6g} N ({want[1]:.6g}); single room "
          f"coefficients {room[0]:.6g}, {room[1]:.6g} N")  # fmt: skip
    assert _beam_force(first) == pytest.approx(f0, rel=1e-6)
    for g, w in zip(got, want, strict=True):
        assert g - f0 == pytest.approx(w - f0, rel=5e-4)


def _compliance(tmp_path, solver, sleeve) -> float:
    d = 6e-5
    p, study, _ = joint(solver, "modelled", adjustment=d, contact="frictionless",
                        sleeve=sleeve, steel="stainless_steel_304")  # fmt: skip
    run = _run(tmp_path, "compliance", p, study)
    return d / _modelled_force(run, run.results.steps[-1])


@over("calculix")
def test_a_modelled_bolt_cooled_to_77_and_4_kelvin(tmp_path, solver):
    """A modelled 304 bolt (frictionless heads) on a Ti-6Al-4V sleeve, preloaded to 10
    kN, cooled to 77 K and 4 K, bolt and sleeve both: (eps_c - eps_b) L / C, to 1e-3
    (measured 4e-5 at 77 K and 3.5e-4 at 4 K: 20792.9 and 21598.3 N against 20793.7
    and 21605.8)."""
    sleeve = "titanium_ti6al4v"
    compliance = _compliance(tmp_path, solver, sleeve)
    p, study, comp = joint(solver, "modelled", contact="frictionless", sleeve=sleeve,
                           steel="stainless_steel_304")  # fmt: skip
    _cooled(p, study, comp, ["S/Body", "B/Body"])
    run = _run(tmp_path, "modelled", p, study)
    f = [_modelled_force(run, s) for s in _by_step(run)]
    want = [f[0] + (_eps(sleeve, t) - _eps("stainless_steel_304", t)) * L / compliance
            for t in COLD]  # fmt: skip
    print(f"{solver} modelled bolt: C {compliance:.5g} m/N, preload {f[0]:.6g} N; 77 K "
          f"{f[1]:.6g} ({want[0]:.6g}), 4 K {f[2]:.6g} ({want[1]:.6g})")  # fmt: skip
    assert f[0] == pytest.approx(10e3, rel=1e-4)
    assert f[1] == pytest.approx(want[0], rel=1e-3)
    assert f[2] == pytest.approx(want[1], rel=1e-3)


def test_calculix_and_code_aster_cool_the_same_joint_alike(tmp_path):
    """The modelled bolt with tied heads (both solvers converge it) on a Ti-6Al-4V sleeve,
    preloaded and cooled to 77 K and 4 K: CalculiX and Code_Aster give the same force to
    5e-5 (measured 9e-6: 20678.45 and 20678.31 N at 77 K; the same mesh, ties, cut and
    strains: *EXPANSION's and ELAS_FO's secant forms agree at table points); and a joint
    of one material on the same tables (a 304 sleeve) keeps its preload to 1e-5
    (measured 2e-6) on both."""
    from solvers import available

    if not all(available(s) for s in ("calculix", "code_aster")):
        pytest.skip("needs CalculiX and Code_Aster")
    forces, same = {}, {}
    for solver in ("calculix", "code_aster"):
        for sleeve, out in (("titanium_ti6al4v", forces), ("stainless_steel_304", same)):
            p, study, comp = joint(solver, "modelled", contact="bonded", sleeve=sleeve,
                                   steel="stainless_steel_304")  # fmt: skip
            _cooled(p, study, comp, ["S/Body", "B/Body"])
            run = _run(tmp_path / solver, sleeve, p, study)
            out[solver] = [_modelled_force(run, s) for s in _by_step(run)]
    print(f"tied modelled bolt cooled: {forces}; one material: {same}")
    for k in range(3):
        assert forces["code_aster"][k] == pytest.approx(forces["calculix"][k], rel=5e-5)
    assert forces["calculix"][1] > 1.5 * forces["calculix"][0]  # titanium shrinks less
    for solver in same:
        assert same[solver][2] == pytest.approx(same[solver][0], rel=1e-5)


@over("calculix", "code_aster")
def test_a_mean_coefficient_table_gives_the_same_preload(tmp_path, solver):
    """The same 304-on-aluminium beam joint with each material's expansion given as mean
    coefficients from 293.15 K (eps / (T - 293.15), the 293.15 K point the slope) instead
    of strains: the forces equal the strain tables' (measured equal to every digit
    printed, on both solvers)."""
    from puzzle.model.schema import PropertyTable, TablePoint

    forces = {}
    for form in ("strain", "mean"):
        p, study, comp = joint(solver, "beam", sleeve="aluminium_6061_t6",
                               steel="stainless_steel_304", preload=20e3,
                               springs=SPRINGS[solver])  # fmt: skip
        if form == "mean":
            from puzzle.materials.expansion import secant

            for m in [o for o in p.objects.values() if o.kind == "material"]:
                zero, pairs = secant(m)
                m.tables["thermal_expansion"] = PropertyTable(
                    unit="1/K", reference_temperature=zero,
                    points=[TablePoint(temperature=t, value=a) for t, a in pairs])  # fmt: skip
                del m.tables["thermal_strain"]
        _cooled(p, study, comp, ["S/Body"])
        forces[form] = [_beam_force(s) for s in _by_step(_run(tmp_path, form, p, study))]
    print(f"{solver} strain table {forces['strain']}, mean coefficients {forces['mean']}")
    assert forces["mean"] == pytest.approx(forces["strain"], rel=1e-9)


@over("elmer", "fenicsx")
def test_an_expansion_table_is_refused_where_not_written(tmp_path, solver):
    """Elmer and FEniCSx write a single coefficient: a table in use is refused
    (`unsupported`), never dropped."""
    from puzzle.errors import PuzzleError

    p, study, comp = joint(solver, "beam", sleeve="titanium_ti6al4v", preload=0.0)
    comp.connectors.clear()
    comp.physics[0].features = [Feature(type="fixed", selection="S/Bottom")]
    comp.physics[0].settings[SETTING] = True
    comp.physics[0].features.append(heat("S/Body", 77.0))
    with pytest.raises(PuzzleError) as err:
        _run(tmp_path, "refused", p, study)
    assert err.value.code == "unsupported"
    assert "expansion table" in str(err.value)
