"""Thermal expansion from tables (ADR 0117 step 1): cryogenic cool-downs and other
ranges where a single coefficient is wrong.

A material gives its expansion as one of:

- a `thermal_strain` table: the integrated strain (L - L0)/L0 against temperature, as
  cryogenic data are published (NIST's fits give (L - L293)/L293). Its zero may be
  anywhere: only differences are used.
- a `thermal_expansion` table of mean (secant) coefficients from the table's
  `reference_temperature` (293.15 K when unset): strain alpha_m(T) (T - T_m).

Both are used only when the structural physics sets `temperature_dependent_expansion`
(off by default, so a material's existing table never moves a result it gave before);
off, the single `thermal_expansion` value is used as before.

CalculiX and Code_Aster take the same form, secant coefficients alpha_i at
temperatures T_i from a zero temperature Z, interpolated linearly and held beyond the
ends: the strain at T from a reference T_ref is alpha(T)(T - Z) - alpha(T_ref)(T_ref -
Z) (CalculiX's *EXPANSION, ZERO=Z, `materialdata_me.f`; Code_Aster's ELAS_FO ALPHA with
TEMP_DEF_ALPHA = Z, turned to the reference VALE_REF in AFFE_MATERIAU). `secant` gives
that form: exact at every table temperature on both solvers (between points each
interpolates its own way). `strain` is what they then compute, for the hand checks and
for a beam bolt's free growth (`adapters.common.bolt_growth`).
"""

from __future__ import annotations

SETTING = "temperature_dependent_expansion"
STRAIN = "thermal_strain"
MEAN = "thermal_expansion"
ROOM_K = 293.15


def tables_on(component) -> bool:
    """Whether the component's structural physics uses expansion tables."""
    solid = next((ph for ph in component.physics if ph.type == "solid_mechanics"), None)
    return bool(solid is not None and solid.settings.get(SETTING, False))


def _si_curve(table) -> list[tuple[float, float]]:
    from puzzle.model.schema import Quantity

    scale = Quantity(value=1.0, unit=table.unit).to_si()
    return [(t, v * scale) for t, v in table.curve()]


def has_table(material) -> bool:
    """A table of strain, or of mean coefficients, with two points or more."""
    return any(
        k in material.tables and len(material.tables[k].curve()) >= 2 for k in (STRAIN, MEAN)
    )


CRYOGENIC_K = 200.0


def cryogenic(material) -> bool:
    """A table the single coefficient misses by a lot: a strain table (cryogenic data
    by its nature), or mean coefficients reaching below CRYOGENIC_K. What the unused
    table warning is for: the structural steel's EN 1993-1-2 table above room
    temperature stays quiet on every ordinary heated run."""
    if not has_table(material):
        return False
    if STRAIN in material.tables and len(material.tables[STRAIN].curve()) >= 2:
        return True
    return min(t for t, _ in _si_curve(material.tables[MEAN])) < CRYOGENIC_K


def secant(material) -> tuple[float, list[tuple[float, float]]] | None:
    """(Z, [(T, alpha)]) in K and 1/K, the form both solvers take, from the material's
    strain table (preferred) or mean-coefficient table; None without one.

    From a strain table Z is its point of least strain (the data's own zero, 293 K for
    NIST's), alpha_i = (eps_i - eps_Z)/(T_i - Z), and at Z itself the slope there (the
    instantaneous coefficient, a central difference), where it multiplies zero."""
    table = material.tables.get(STRAIN)
    if table is not None and len(table.curve()) >= 2:
        curve = _si_curve(table)
        k = min(range(len(curve)), key=lambda i: abs(curve[i][1]))
        z, ez = curve[k]
        lo, hi = curve[max(k - 1, 0)], curve[min(k + 1, len(curve) - 1)]
        slope = (hi[1] - lo[1]) / (hi[0] - lo[0])
        pairs = [(t, slope if i == k else (e - ez) / (t - z)) for i, (t, e) in enumerate(curve)]
        return z, pairs
    table = material.tables.get(MEAN)
    if table is not None and len(table.curve()) >= 2:
        return table.reference_temperature or ROOM_K, _si_curve(table)
    return None


def used(material, component) -> tuple[float, list[tuple[float, float]]] | None:
    """The secant table a solve writes for this material: None when the physics keeps
    single values or the material has no table."""
    return secant(material) if tables_on(component) else None


def _alpha(pairs, t: float) -> float:
    if t <= pairs[0][0]:
        return pairs[0][1]
    for (t0, a0), (t1, a1) in zip(pairs, pairs[1:], strict=False):
        if t <= t1:
            return a0 + (a1 - a0) * (t - t0) / (t1 - t0)
    return pairs[-1][1]


def secant_strain(form, t: float, reference: float) -> float:
    """The thermal strain at `t` from `reference` that a solver computes from a secant
    form (Z, pairs): alpha(T)(T - Z) - alpha(T_ref)(T_ref - Z)."""
    z, pairs = form
    return _alpha(pairs, t) * (t - z) - _alpha(pairs, reference) * (reference - z)


def strain(material, t: float, reference: float, tables: bool = True) -> float:
    """Thermal strain at `t` from the stress-free `reference` (K): from the tables when
    `tables` and the material has one, else the single coefficient times T - T_ref."""
    form = secant(material) if tables else None
    if form is not None:
        return secant_strain(form, t, reference)
    return material.properties[MEAN].to_si() * (t - reference)


def mean_strain(material, ta: float, tb: float, reference: float, tables: bool = True) -> float:
    """The strain averaged along a bar whose temperature runs linearly from `ta` to `tb`:
    exact for the secant form (quadratic between table points: Simpson's rule on each
    piece between them)."""
    if abs(tb - ta) < 1e-12:
        return strain(material, ta, reference, tables)
    form = secant(material) if tables else None
    if form is None:
        return material.properties[MEAN].to_si() * ((ta + tb) / 2 - reference)
    lo, hi = min(ta, tb), max(ta, tb)
    cuts = sorted({lo, hi, *(t for t, _ in form[1] if lo < t < hi)})
    total = 0.0
    for a, b in zip(cuts, cuts[1:], strict=False):
        m = (a + b) / 2
        f = [secant_strain(form, x, reference) for x in (a, m, b)]
        total += (b - a) * (f[0] + 4 * f[1] + f[2]) / 6
    return total / (hi - lo)


def nist_strain(coefficients, t: float, low: float | None = None, below: float | None = None):
    """NIST's cryogenic expansion fit (trc.nist.gov/cryogenics/materials): (L - L293)/L293
    x 1e5 = a + bT + cT^2 + dT^3 + eT^4, held at f below T_low; as a strain."""
    if low is not None and t < low:
        return below * 1e-5
    return sum(c * t**i for i, c in enumerate(coefficients)) * 1e-5
