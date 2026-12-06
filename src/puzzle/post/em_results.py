"""A run's modes and matrices (ADR 0111): what the Modes and matrices panel and MCP
`em_results` show.

Modes are the run's modal steps: each one's frequency, and its quality factor where the
solver gives one (Palace's eigenmodes; a structural mode has none). Matrices are global
fields holding a square matrix row by row, components named `<row>-<column>` from 1:
Palace's Maxwell capacitance matrix (F) between its terminals and its inductance
matrix (H) between its surface currents.
"""

from __future__ import annotations

from math import isqrt

MATRICES = {"capacitance": "F", "inductance": "H"}  # field -> SI unit


def modes(results) -> list[dict]:
    """One row per modal step: its mode number, frequency (Hz) and quality factor."""
    rows = []
    for k, step in enumerate((s for s in results.steps if s.kind == "modal"), start=1):
        q = step.fields.get("quality_factor")
        rows.append({
            "mode": step.mode or k,
            "frequency_hz": float(step.value),
            "quality_factor": float(q.values[0, 0]) if q is not None else None,
        })  # fmt: skip
    return rows


def matrices(results) -> dict[str, dict]:
    """Each matrix in the run's last step: its unit and its rows."""
    if not results.steps:
        return {}
    out = {}
    for name, unit in MATRICES.items():
        field = results.steps[-1].fields.get(name)
        if field is None:
            continue
        values = [float(v) for v in field.values[0]]
        n = isqrt(len(values))
        out[name] = {"unit": unit, "rows": [values[i * n : (i + 1) * n] for i in range(n)]}
    return out


def summary(results) -> dict:
    return {"modes": modes(results), "matrices": matrices(results)}
