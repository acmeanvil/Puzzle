"""Hyperelastic constants fitted to test data (ADR 0111): uniaxial, equibiaxial and planar
(pure shear) tests of an incompressible rubber, nominal stress against stretch.

Every strain energy Puzzle writes is linear in its moduli once its shape constants are
fixed (Ogden's exponents, Arruda-Boyce's locking stretch), so each fit is linear least
squares for the moduli inside a search over the shape constants (variable projection):
exact for Neo-Hookean, Mooney-Rivlin and Yeoh, a few starts for Ogden. The error is
relative by default (Abaqus's choice: small strains count as much as large ones).

Incompressible homogeneous tests, lateral faces free (Treloar's three):

    uniaxial     l1 = l, l2 = l3 = l^-1/2   P = 2 (l - l^-2)(W1 + W2 / l)
    equibiaxial  l1 = l2 = l, l3 = l^-2     P = 2 (l - l^-5)(W1 + l^2 W2)
    planar       l1 = l, l2 = 1, l3 = 1/l   P = 2 (l - l^-3)(W1 + W2)

with W1, W2 the derivatives of the strain energy by I1b and I2b; Ogden's principal form
P = sum 2 mu/alpha (l^(alpha-1) - l3^alpha / l). Stability is Drucker's, as Abaqus checks
it: the true stress must rise with the logarithmic strain in each test, reported as the
range of stretches about 1 (within 0.1 to 10) where it does.

D1 is not in these tests (incompressible); give it, or a Poisson's ratio for it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np

from puzzle.model.schema import Hyperelasticity

MODES = ("uniaxial", "equibiaxial", "planar")
MODE_LABELS = {
    "uniaxial": "Uniaxial",
    "equibiaxial": "Equibiaxial",
    "planar": "Planar (pure shear)",
}
MODELS = ("neo_hookean", "mooney_rivlin", "yeoh", "ogden", "arruda_boyce")
STRAINS = ("engineering", "stretch", "true")  # how a test's first column is given
AB_SERIES = (1 / 2, 1 / 20, 11 / 1050, 19 / 7000, 519 / 673750)
# Ogden exponents tried as starts (in combinations of the terms asked for)
OGDEN_STARTS = (-4.0, -2.0, 1.3, 2.0, 3.0, 5.0, 8.0)
STABLE_RANGE = (0.1, 10.0)


@dataclass
class TestCurve:
    """One test: nominal stress (Pa) against stretch."""

    mode: str
    stretch: np.ndarray
    stress: np.ndarray

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"a test is uniaxial, equibiaxial or planar, not '{self.mode}'")
        self.stretch = np.asarray(self.stretch, float)
        self.stress = np.asarray(self.stress, float)
        if self.stretch.shape != self.stress.shape or self.stretch.ndim != 1:
            raise ValueError("a test needs as many stresses as strains")
        if np.any(self.stretch <= 0):
            raise ValueError("a stretch must be positive (an engineering strain above -1)")


@dataclass
class Fit:
    """A fit: the material and how well it follows each test."""

    material: Hyperelasticity
    r2: dict[str, float]  # each test's coefficient of determination
    error: dict[str, float]  # each test's RMS relative error
    stable: dict[str, tuple[float, float]]  # stretches about 1 where Drucker holds
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "model": self.material.model,
            "constants": self.material.model_dump(exclude={"model"}),
            "r2": {m: round(v, 6) for m, v in self.r2.items()},
            "rms_relative_error": {m: round(v, 6) for m, v in self.error.items()},
            "stable_stretch": {m: [round(a, 4), round(b, 4)] for m, (a, b) in self.stable.items()},
            "warnings": self.warnings,
        }


def curve(mode: str, strain, stress, *, strain_kind: str = "engineering",
          true_stress: bool = False) -> TestCurve:  # fmt: skip
    """A test from strains (engineering by default, or stretches, or true strains) and
    stresses in Pa (nominal by default; true stress is nominal times the stretch)."""
    if strain_kind not in STRAINS:
        raise ValueError(f"strain is one of {', '.join(STRAINS)}, not '{strain_kind}'")
    e = np.asarray(strain, float)
    stretch = {"engineering": 1 + e, "stretch": e, "true": np.exp(e)}[strain_kind]
    s = np.asarray(stress, float)
    return TestCurve(mode, stretch, s / stretch if true_stress else s)


_NUMBER = re.compile(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")
_UNIT = re.compile(r"\[([^\]]+)\]")


def read_curve(text: str, mode: str, *, stress_unit: str = "MPa",
               strain_kind: str = "engineering",
               true_stress: bool = False) -> TestCurve:  # fmt: skip
    """A test from text: two columns, strain then stress (comma, tab, semicolon or spaces
    between). A header line may name the stress's unit in brackets ("stress [psi]"),
    which wins over `stress_unit`; other lines that aren't two numbers are skipped."""
    from puzzle.model.units import known, to_si

    strains, stresses = [], []
    unit = stress_unit
    for line in text.splitlines():
        cells = [c for c in re.split(r"[,\t;]|\s+", line.strip()) if c]
        if len(cells) >= 2 and all(_NUMBER.fullmatch(c) for c in cells[:2]):
            strains.append(float(cells[0]))
            stresses.append(float(cells[1]))
        elif not strains:  # a header: the stress column's "[unit]"
            heads = [c for c in re.split(r"[,\t;]", line.strip()) if c.strip()]
            if len(heads) < 2:
                heads = [c for c in re.split(r"\s+(?![^\[]*\])", line.strip()) if c]
            found = _UNIT.search(heads[1]) if len(heads) >= 2 else None
            if found and known(found.group(1).strip()):
                unit = found.group(1).strip()
    if len(strains) < 2:
        raise ValueError(f"the {mode} test has fewer than two rows of strain and stress")
    if not known(unit):
        raise ValueError(f"'{unit}' is not a unit of stress")
    scale = to_si(1.0, unit)
    return curve(mode, strains, np.array(stresses) * scale, strain_kind=strain_kind,
                 true_stress=true_stress)  # fmt: skip


# --- the strain energies' nominal stresses ------------------------------------------------


def _third(mode: str, s: np.ndarray) -> np.ndarray:
    """The free (thickness) stretch l3 of each test."""
    return {"uniaxial": s**-0.5, "equibiaxial": s**-2.0, "planar": 1 / s}[mode]


def _invariant(mode: str, s: np.ndarray) -> np.ndarray:
    return {"uniaxial": s**2 + 2 / s, "equibiaxial": 2 * s**2 + s**-4.0,
            "planar": s**2 + 1 + s**-2.0}[mode]  # fmt: skip


def _factors(mode: str, s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """P = g W1 + h W2 in each test."""
    if mode == "uniaxial":
        return 2 * (s - s**-2.0), 2 * (1 - s**-3.0)
    if mode == "equibiaxial":
        g = 2 * (s - s**-5.0)
        return g, g * s**2
    g = 2 * (s - s**-3.0)
    return g, g


def _basis(model: str, shape: tuple[float, ...], mode: str, s: np.ndarray) -> np.ndarray:
    """Columns of nominal stress per unit of each modulus, given the shape constants."""
    g, h = _factors(mode, s)
    if model == "neo_hookean":
        return g[:, None]
    if model == "mooney_rivlin":
        return np.column_stack([g, h])
    if model == "yeoh":
        x = _invariant(mode, s) - 3
        return np.column_stack([g, g * 2 * x, g * 3 * x**2])
    if model == "arruda_boyce":
        (lm,) = shape
        i1 = _invariant(mode, s)
        w1 = sum(c * i * i1 ** (i - 1) / lm ** (2 * i - 2) for i, c in enumerate(AB_SERIES, 1))
        return w1[:, None] * g[:, None]
    l3 = _third(mode, s)
    return np.column_stack([2 / a * (s ** (a - 1) - l3**a / s) for a in shape])


def _moduli(h: Hyperelasticity) -> tuple[tuple[float, ...], list[float]]:
    if h.model == "neo_hookean":
        return (), [h.c10]
    if h.model == "mooney_rivlin":
        return (), [h.c10, h.c01]
    if h.model == "yeoh":
        return (), [h.c10, h.c20, h.c30]
    if h.model == "arruda_boyce":
        return (h.lambda_m,), [h.mu]
    pairs = h.ogden_terms()
    return tuple(a for _m, a in pairs), [m for m, _a in pairs]


def nominal_stress(h: Hyperelasticity, mode: str, stretch) -> np.ndarray:
    """A material's nominal stress (Pa) in an incompressible test at these stretches."""
    shape, moduli = _moduli(h)
    s = np.atleast_1d(np.asarray(stretch, float))
    return _basis(h.model, shape, mode, s) @ np.asarray(moduli)


def true_stress(h: Hyperelasticity, mode: str, stretch) -> np.ndarray:
    s = np.atleast_1d(np.asarray(stretch, float))
    return nominal_stress(h, mode, s) * s


def stability(h: Hyperelasticity) -> dict[str, tuple[float, float]]:
    """Each test's stretches about 1 (within STABLE_RANGE) where the true stress rises with
    the logarithmic strain (Drucker's condition in that test)."""
    lo, hi = np.log(STABLE_RANGE[0]), np.log(STABLE_RANGE[1])
    e = np.concatenate([np.linspace(lo, 0, 2001), np.linspace(0, hi, 2001)[1:]])
    centre = 2000
    out = {}
    with np.errstate(over="ignore", invalid="ignore"):
        for mode in MODES:
            sigma = true_stress(h, mode, np.exp(e))
            rising = np.gradient(sigma, e) > 0
            rising &= np.isfinite(sigma)
            down = centre
            while down > 0 and rising[down - 1]:
                down -= 1
            up = centre
            while up < len(e) - 1 and rising[up + 1]:
                up += 1
            out[mode] = (float(np.exp(e[down])), float(np.exp(e[up])))
    return out


# --- fitting -------------------------------------------------------------------------------


def _system(model, shape, curves, relative):
    rows, rhs, weights = [], [], []
    for c in curves:
        keep = np.abs(c.stretch - 1) > 1e-9  # the unloaded point carries nothing
        s, p = c.stretch[keep], c.stress[keep]
        w = 1 / np.abs(p) if relative else np.ones_like(p)
        if relative and np.any(~np.isfinite(w)):
            raise ValueError("a relative fit needs every stress away from 1 nonzero")
        rows.append(_basis(model, shape, c.mode, s))
        rhs.append(p)
        weights.append(w)
    a, b, w = np.vstack(rows), np.concatenate(rhs), np.concatenate(weights)
    return a * w[:, None], b * w


def _solve(model, shape, curves, relative):
    a, b = _system(model, shape, curves, relative)
    with np.errstate(all="ignore"):
        if not np.all(np.isfinite(a)):
            return None, np.inf
        moduli, *_ = np.linalg.lstsq(a, b, rcond=None)
    r = a @ moduli - b
    return moduli, float(r @ r)


def _ogden(curves, terms, relative):
    from scipy.optimize import least_squares

    def residual(alpha):
        a, b = _system("ogden", tuple(alpha), curves, relative)
        if not np.all(np.isfinite(a)):
            return np.full(len(b), 1e10)
        moduli, *_ = np.linalg.lstsq(a, b, rcond=None)
        return a @ moduli - b

    best = None
    for start in combinations(OGDEN_STARTS, terms):
        try:
            sol = least_squares(residual, np.array(start), bounds=(-30, 30), xtol=1e-12,
                                ftol=1e-14, max_nfev=400)  # fmt: skip
        except ValueError:
            continue
        alpha = tuple(float(x) for x in sol.x)
        if min(abs(x) for x in alpha) < 1e-3 or len({round(x, 6) for x in alpha}) < terms:
            continue  # a vanishing or repeated exponent: the same term twice
        moduli, cost = _solve("ogden", alpha, curves, relative)
        if moduli is not None and (best is None or cost < best[2]):
            best = (alpha, moduli, cost)
    if best is None:
        raise ValueError("no Ogden fit was found; try fewer terms")
    return best


def _arruda_boyce(curves, relative):
    from scipy.optimize import minimize_scalar

    def cost(log_excess):  # lambda_m = 1 + e^x: always past 1
        return _solve("arruda_boyce", (1 + np.exp(log_excess),), curves, relative)[1]

    grid = np.linspace(-6, 6, 49)
    x0 = grid[int(np.argmin([cost(x) for x in grid]))]
    sol = minimize_scalar(cost, bounds=(x0 - 0.5, x0 + 0.5), method="bounded",
                          options={"xatol": 1e-10})  # fmt: skip
    lm = 1 + float(np.exp(sol.x))
    moduli, c = _solve("arruda_boyce", (lm,), curves, relative)
    return lm, moduli, c


def _d1(material: Hyperelasticity, d1: float | None, poisson: float | None) -> float:
    if poisson is None:
        return float(d1 or 0.0)
    if not 0 <= poisson < 0.5:
        raise ValueError("Poisson's ratio for D1 must be at least 0 and below 0.5")
    mu0 = material.shear_modulus()
    bulk = 2 * mu0 * (1 + poisson) / (3 * (1 - 2 * poisson))
    return 2 / bulk


def fit(curves: list[TestCurve], model: str, *, terms: int = 2, relative: bool = True,
        d1: float | None = None, poisson: float | None = None) -> Fit:  # fmt: skip
    """The material of a strain energy best following the tests (least squares, relative
    errors by default). `terms` is Ogden's number of pairs (1-3). D1 from `d1` or from
    a Poisson's ratio (K = 2 mu0 (1 + nu) / (3 (1 - 2 nu)), D1 = 2/K), else 0."""
    if model not in MODELS:
        raise ValueError(f"the strain energy is one of {', '.join(MODELS)}, not '{model}'")
    if not curves:
        raise ValueError("give at least one test")
    unknowns = {"neo_hookean": 1, "mooney_rivlin": 2, "yeoh": 3, "arruda_boyce": 2,
                "ogden": 2 * terms}[model]  # fmt: skip
    points = sum(int(np.sum(np.abs(c.stretch - 1) > 1e-9)) for c in curves)
    if points < unknowns:
        raise ValueError(f"a {model.replace('_', '-')} fit needs at least {unknowns} points")
    if model == "ogden":
        if terms not in (1, 2, 3):
            raise ValueError("Ogden takes one to three terms")
        alpha, moduli, _ = _ogden(curves, terms, relative)
        data = {}
        for i, (m, a) in enumerate(zip(moduli, alpha, strict=True), 1):
            data[f"mu{i}"], data[f"alpha{i}"] = float(m), a
    elif model == "arruda_boyce":
        lm, moduli, _ = _arruda_boyce(curves, relative)
        data = {"mu": float(moduli[0]), "lambda_m": lm}
    else:
        moduli, _ = _solve(model, (), curves, relative)
        names = {"neo_hookean": ["c10"], "mooney_rivlin": ["c10", "c01"],
                 "yeoh": ["c10", "c20", "c30"]}[model]  # fmt: skip
        data = {n: float(v) for n, v in zip(names, moduli, strict=True)}
    try:
        material = Hyperelasticity(model=model, **data)
    except ValueError as exc:
        raise ValueError(f"the best fit isn't a usable material: {_first(exc)}") from None
    material = material.model_copy(update={"d1": _d1(material, d1, poisson)})
    Hyperelasticity.model_validate(material.model_dump())
    r2, error = {}, {}
    for c in curves:
        p = nominal_stress(material, c.mode, c.stretch)
        ss = float(np.sum((c.stress - c.stress.mean()) ** 2))
        r2[c.mode] = 1 - float(np.sum((p - c.stress) ** 2)) / ss if ss > 0 else 1.0
        keep = np.abs(c.stress) > 0
        error[c.mode] = float(np.sqrt(np.mean(((p[keep] - c.stress[keep]) / c.stress[keep]) ** 2)))
    stable = stability(material)
    warnings = []
    if len({c.mode for c in curves}) == 1 and unknowns > 1:
        warnings.append(
            "fitted to one kind of test: the constants may not follow the others "
            "(give uniaxial with equibiaxial or planar data where you can)"
        )
    for c in curves:
        lo, hi = stable[c.mode]
        if c.stretch.min() < lo or c.stretch.max() > hi:
            warnings.append(
                f"unstable inside the {c.mode} test's own stretches (stable from {lo:.3g} "
                f"to {hi:.3g})"
            )
    for mode, (lo, hi) in stable.items():
        if lo > 0.5 or hi < 2:
            warnings.append(f"stable in {mode} only from a stretch of {lo:.3g} to {hi:.3g}")
    return Fit(material=material, r2=r2, error=error, stable=stable, warnings=warnings)


def _first(exc: Exception) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            return str(errors()[0]["msg"]).removeprefix("Value error, ")
        except Exception:  # noqa: BLE001 - only for its words
            pass
    return str(exc)
