"""Cracks on Code_Aster (ADR 0111): G and K_I, K_II, K_III along each front.

The mesher gives each crack its lips (`~lower`, `~upper`) and fronts (`~front<k>`).
The front's mid-side nodes are moved to the quarter points (MODI_MAILLAGE NOEUD_QUART),
each front is a DEFI_FOND_FISS, and CALC_G's theta method gives G and K along it on two
rings, 2h to 4h and 3h to 6h (h the front's element length; the mesher keeps the
elements that size to 6h). Measured on tet10 with the front at a tenth of the crack
(2026-12-12, tests/integration/test_cracks.py): a half penny's K_I −0.06 % of Sneddon's,
an edge crack's +0.48 % of Tada's, an inclined crack's K_I and K_II within 0.42 %;
CALC_G's own K read 4-8 % high on
the curved front while its G held, so `read` scales the K to give G back
(G = (1 - ν²)(K_I² + K_II²)/E + (1 + ν) K_III²/E, Code_Aster's G_IRWIN), which leaves a
straight front's K as they were. K_II and K_III are in Code_Aster's front frame: e1
ahead of the front, e2 toward the upper lip, e3 = e1 × e2.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError

MARKER = "cracks.json"
FIRST_UNIT = 100  # two tables per front from here (the two rings)
COMPONENTS = ["crack", "front", "s", "x", "y", "z", "K_I", "K_II", "K_III", "G", "G_outer"]


def check(comp, step, thermal: bool, nonlinear: bool, mesh) -> None:
    """Cracks are read in a linear static structural step on second-order solids."""
    if not comp.cracks:
        return
    if thermal or step.type != "stationary":
        raise InputError("Code_Aster reads cracks' G and K in static structural steps only so far",
                         code="unsupported")  # fmt: skip
    if nonlinear:
        raise InputError(
            "Code_Aster reads cracks' G and K in a linear static step only so far: no contact, "
            "plasticity, large deflection, pretension or initial stress beside a crack",
            code="unsupported")  # fmt: skip
    if not any(b.element == "tet10" for b in mesh.blocks if b.dim == 3):
        raise InputError(
            "a crack's G and K need second-order tetrahedra (first order read 2-4 % low on an "
            "edge crack): set the mesh recipe's element order to 2",
            code="unsupported")  # fmt: skip


def groups(comp, mesh) -> list[str]:
    """The cracks' lips and fronts, every one meshed."""
    out = []
    for c in comp.cracks:
        mine = [c.group("lower"), c.group("upper"), *fronts(c, mesh)]
        lost = [g for g in mine[:2] if g not in mesh.groups]
        if lost or len(mine) == 2:
            raise InputError(f"crack '{c.name}' has no lips or front in the mesh: mesh it again")
        out += mine
    return out


def fronts(c, mesh) -> list[str]:
    out, k = [], 1
    while c.group(f"front{k}") in mesh.groups:
        out.append(c.group(f"front{k}"))
        k += 1
    return out


def front_length(group, mesh) -> float:
    """The front's mean element length (corner to corner)."""
    lengths = []
    for b in group.blocks(mesh):
        xyz = mesh.node_coords(b.connectivity[:, :2].ravel()).reshape(-1, 2, 3)
        lengths += np.linalg.norm(xyz[:, 1] - xyz[:, 0], axis=1).tolist()
    if not lengths:
        raise InputError(f"the crack front '{group.name}' has no elements")
    return float(np.mean(lengths))


def prelude(comp, mesh, names: dict[str, str]) -> list[str]:
    """Each front's nodes as a node group, its mid-side nodes moved to the quarter points."""
    lines = []
    for c in comp.cracks:
        for g in fronts(c, mesh):
            lines += [
                "mesh = DEFI_GROUP(reuse=mesh, MAILLAGE=mesh, "
                f"CREA_GROUP_NO=_F(GROUP_MA='{names[g]}'))",
                "mesh = MODI_MAILLAGE(reuse=mesh, MAILLAGE=mesh, MODI_MAILLE=_F(OPTION="
                f"'NOEUD_QUART', GROUP_NO_FOND='{names[g]}'))",
            ]  # fmt: skip
    return lines


def post(comp, mesh, names: dict[str, str], workdir: Path, format_r: str) -> tuple[list, list]:
    """After the solve: each front's DEFI_FOND_FISS and CALC_G on two rings, their tables,
    and the marker the reader follows. Returns (.comm lines, (file, unit) pairs)."""
    lines, files, marker = [], [], []
    unit = FIRST_UNIT
    for i, c in enumerate(comp.cracks, start=1):
        for k, g in enumerate(fronts(c, mesh), start=1):
            h = front_length(mesh.groups[g], mesh)
            fond = f"fond{i}_{k}"
            lines.append(
                f"{fond} = DEFI_FOND_FISS(MAILLAGE=mesh, FOND_FISS=_F(GROUP_MA='{names[g]}'), "
                f"SYME='NON', LEVRE_SUP=_F(GROUP_MA='{names[c.group('upper')]}'), "
                f"LEVRE_INF=_F(GROUP_MA='{names[c.group('lower')]}'))"
            )
            tables = []
            for ring, (r_in, r_out) in enumerate(((2 * h, 4 * h), (3 * h, 6 * h))):
                name = f"crack{i}_{k}_{ring}.csv"
                lines.append(
                    f"IMPR_TABLE(TABLE=CALC_G(RESULTAT=res, OPTION=('G', 'K'), THETA=_F("
                    f"FISSURE={fond}, R_INF={r_in:.10g}, R_SUP={r_out:.10g})), UNITE={unit}, "
                    f"FORMAT='TABLEAU', SEPARATEUR=',', FORMAT_R='{format_r}')"
                )
                files.append((name, unit))
                tables.append(name)
                unit += 1
            marker.append({"crack": i, "name": c.name, "front": k, "tables": tables, "size": h})
    (workdir / f"job.{MARKER}").write_text(json.dumps(marker), encoding="utf-8")
    return lines, files


def _table(path: Path) -> dict[str, np.ndarray]:
    rows = [line.strip().split(",") for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]  # fmt: skip
    head = [h.strip() for h in rows[0]]
    data = [r for r in rows[1:] if len(r) == len(head)]
    out = {}
    for j, h in enumerate(head):
        try:
            out[h] = np.array([float(r[j]) for r in data])
        except ValueError:
            continue
    return out


def read(results, input_file: Path) -> None:
    """The global field `crack_front`: a row per front point (crack and front numbers,
    the curvilinear abscissa s, the position, K_I, K_II, K_III scaled to give G back, G
    on the inner ring and on the outer, a check of the inner's)."""
    from puzzle.results.model import Field

    marker = input_file.with_name(f"job.{MARKER}")
    if not marker.exists() or not results.steps:
        return
    rows = []
    for entry in json.loads(marker.read_text(encoding="utf-8")):
        inner = _table(input_file.with_name(entry["tables"][0]))
        outer = _table(input_file.with_name(entry["tables"][1]))
        G, irwin = inner["G"], inner["G_IRWIN"]
        scale = np.sqrt(np.divide(G, irwin, out=np.ones_like(G), where=irwin > 0))
        G2 = np.interp(inner["ABSC_CURV"], outer["ABSC_CURV"], outer["G"])
        for j in range(len(G)):
            rows.append([entry["crack"], entry["front"], inner["ABSC_CURV"][j],
                         inner["COOR_X"][j], inner["COOR_Y"][j], inner["COOR_Z"][j],
                         inner["K1"][j] * scale[j], inner["K2"][j] * scale[j],
                         inner["K3"][j] * scale[j], G[j], G2[j]])  # fmt: skip
    if not rows:
        return
    values = np.asarray(rows, dtype=float)
    results.steps[-1].fields["crack_front"] = Field(
        "crack_front", "global", COMPONENTS, np.arange(1, len(values) + 1), values
    )
