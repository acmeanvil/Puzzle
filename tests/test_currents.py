"""Current density and terminal currents from a potential (ADR 0111, `post.currents`):
a bar with V across its length carries J = σV/L everywhere and I = σVA/L through each
end, on tet4 and tet10."""

import itertools

import numpy as np
import pytest

from puzzle.mesh.mesh import CellBlock, Group, Mesh
from puzzle.post.currents import fields
from puzzle.post.estimates import EDGES10
from puzzle.results.model import Field

SIGMA, VOLTS = 5.8e7, 0.01
L, W = 0.2, 0.01
KUHN = [(0, 1, 3, 7), (0, 1, 5, 7), (0, 2, 3, 7), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 6, 7)]


def _bar(order: int, n=(8, 2, 2)) -> Mesh:
    """A 200 × 10 × 10 mm bar of cubes, six tetrahedra each (Kuhn), tet10 by midpoints."""
    nx, ny, nz = n
    grid = np.array(list(itertools.product(range(nx + 1), range(ny + 1), range(nz + 1))))
    coords = grid * [L / nx, W / ny, W / nz]
    index = {tuple(p): i for i, p in enumerate(grid)}
    tets = []
    for i, j, k in itertools.product(range(nx), range(ny), range(nz)):
        # corner c: bit 0 along x, bit 1 along y, bit 2 along z
        corner = [index[(i + (c & 1), j + (c >> 1 & 1), k + (c >> 2 & 1))] for c in range(8)]
        tets.extend([[corner[t] for t in tet] for tet in KUHN])
    conn = np.array(tets)
    if order == 2:
        mids: dict[tuple, int] = {}
        extra = []
        rows = []
        for tet in conn:
            row = list(tet)
            for a, b in EDGES10:
                key = tuple(sorted((tet[a], tet[b])))
                if key not in mids:
                    mids[key] = len(coords) + len(extra)
                    extra.append((coords[key[0]] + coords[key[1]]) / 2)
                row.append(mids[key])
            rows.append(row)
        coords = np.vstack([coords, extra])
        conn = np.array(rows)
    ids = np.arange(1, len(coords) + 1, dtype=np.int64)
    mesh = Mesh(node_ids=ids, coords=coords)
    mesh.blocks = [CellBlock("tet4" if order == 1 else "tet10", 3, (3, 1),
                             np.arange(1, len(conn) + 1), conn + 1)]  # fmt: skip
    root = ids[np.isclose(coords[:, 0], 0)]
    tip = ids[np.isclose(coords[:, 0], L)]
    mesh.groups = {"Bar/Body": Group("Bar/Body", 3, [(3, 1)], ids),
                   "Bar/Root": Group("Bar/Root", 2, [(2, 1)], root),
                   "Bar/Tip": Group("Bar/Tip", 2, [(2, 2)], tip)}  # fmt: skip
    return mesh


@pytest.mark.parametrize("order", [1, 2])
def test_a_bar_carries_sigma_v_over_l(order):
    mesh = _bar(order)
    v = Field("electric_potential", "node", [""], mesh.node_ids,
              (VOLTS * (1 - mesh.coords[:, 0] / L))[:, None])  # fmt: skip
    ends = {name: mesh.groups[name].node_ids for name in ("Bar/Root", "Bar/Tip")}
    got = fields(mesh, v, lambda block: SIGMA, ends)
    j = got["current_density"].values
    expected = SIGMA * VOLTS / L  # 2.9e6 A/m²
    assert np.allclose(j[:, 0], expected, rtol=1e-10)
    assert np.allclose(j[:, 1:], 0, atol=1e-6 * expected)
    current = SIGMA * VOLTS * W * W / L  # 290 A
    root, tip = got["terminal_current"].values[0]
    assert root == pytest.approx(current, rel=1e-10)  # in at the high end
    assert tip == pytest.approx(-current, rel=1e-10)  # out at ground


def test_without_terminals_only_the_density_comes_back():
    mesh = _bar(1, n=(2, 1, 1))
    v = Field("electric_potential", "node", [""], mesh.node_ids,
              (VOLTS * (1 - mesh.coords[:, 0] / L))[:, None])  # fmt: skip
    got = fields(mesh, v, lambda block: SIGMA, {})
    assert "terminal_current" not in got
    assert len(got["current_density"].ids) == len(mesh.node_ids)
