"""Two runs of one model on two nuclear data libraries, compared (ADR 0112 decision 2:
"libraries side by side"; step 4: FENDL-3.2c against TENDL-2025).

A Monte Carlo result carries its own statistical error, so a difference between two
libraries is called significant only beyond `SIGMAS` times the two runs' combined
uncertainty, sqrt(sa² + sb²): anything less could be the histories, not the data.

- `compare(a, b)`: every global result both runs have with an error beside it (a
  `<name>_std_dev` or a `<name>_rel_error` field), component by component: the two
  values, their difference relative to the first, the combined uncertainty in the same
  terms, and whether the difference is significant.
- `difference(a, b, name)`: an element field's difference b - a and its combined
  standard deviation, on the elements both runs share (one mesh), for the view.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SIGMAS = 3.0


@dataclass(frozen=True)
class Row:
    field: str
    component: str
    a: float
    b: float
    sd_a: float
    sd_b: float

    @property
    def difference(self) -> float:
        """(b - a) / |a|; 0 when both are 0."""
        return (self.b - self.a) / abs(self.a) if self.a else 0.0

    @property
    def sigma(self) -> float:
        """The combined standard deviation in the same terms as `difference`."""
        return float(np.hypot(self.sd_a, self.sd_b)) / abs(self.a) if self.a else 0.0

    @property
    def significant(self) -> bool:
        return abs(self.b - self.a) > SIGMAS * float(np.hypot(self.sd_a, self.sd_b))

    def words(self) -> str:
        name = self.field + (f" [{self.component}]" if self.component else "")
        mark = "significant" if self.significant else "within the statistics"
        return (f"{name}: {self.a:.5g} -> {self.b:.5g}, {self.difference:+.2%} "
                f"(+/- {self.sigma:.2%}): {mark}")  # fmt: skip


def _errors(fields: dict, name: str) -> np.ndarray | None:
    """A global field's standard deviations, from its companion field."""
    value = np.asarray(fields[name].values[0], float)
    if f"{name}_std_dev" in fields:
        return np.asarray(fields[f"{name}_std_dev"].values[0], float)
    if f"{name}_rel_error" in fields:
        return np.asarray(fields[f"{name}_rel_error"].values[0], float) * np.abs(value)
    return None


def compare(a: dict, b: dict) -> list[Row]:
    """Rows for each global result in both runs' fields (StepResult.fields) that has an
    error, component by component (components both have)."""
    rows = []
    for name in sorted(set(a) & set(b)):
        fa, fb = a[name], b[name]
        if fa.location != "global" or name.endswith(("_std_dev", "_rel_error")):
            continue
        sa, sb = _errors(a, name), _errors(b, name)
        if sa is None or sb is None:
            continue
        where = {c: i for i, c in enumerate(fb.components)}
        for i, comp in enumerate(fa.components):
            if comp not in where:
                continue
            j = where[comp]
            rows.append(Row(name, comp, float(fa.values[0][i]), float(fb.values[0][j]),
                            float(sa[i]), float(sb[j])))  # fmt: skip
    return rows


def difference(a: dict, b: dict, name: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(ids, b - a, combined standard deviation) of element field `name` on the elements
    both runs hold; each run's error from `<name>_rel_error`."""
    fa, fb = a[name], b[name]
    ra, rb = a[f"{name}_rel_error"], b[f"{name}_rel_error"]
    ids = np.intersect1d(fa.ids, fb.ids)

    def on(field, rel):
        row = {int(i): k for k, i in enumerate(field.ids)}
        pick = np.array([row[int(i)] for i in ids], dtype=int)
        value = field.values[pick, 0]
        return value, np.abs(value) * rel.values[pick, 0]

    va, sa = on(fa, ra)
    vb, sb = on(fb, rb)
    return ids, vb - va, np.hypot(sa, sb)
