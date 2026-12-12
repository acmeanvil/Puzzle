"""The level set's own geometry (ADR 0111, `adapters/moose/levelset.py`): the signed
distance it starts from and the volume, centroid and content it reports, on a box of
Kuhn tetrahedra against exact values."""

import numpy as np
import pytest

from puzzle.adapters.moose import levelset

KUHN = [(0, 1, 3, 7), (0, 1, 5, 7), (0, 2, 3, 7), (0, 2, 6, 7), (0, 4, 5, 7), (0, 4, 6, 7)]


def _box(n: int, side: float = 1.0):
    """A cube of n³ cells, each six tetrahedra about its diagonal: (coords, tets)."""
    g = np.linspace(0.0, side, n + 1)
    x, y, z = np.meshgrid(g, g, g, indexing="ij")
    coords = np.column_stack([x.ravel(), y.ravel(), z.ravel()])

    def at(i, j, k):
        return (i * (n + 1) + j) * (n + 1) + k

    tets = []
    for i in range(n):
        for j in range(n):
            for k in range(n):
                corner = [at(i + (c >> 2 & 1), j + (c >> 1 & 1), k + (c & 1)) for c in range(8)]
                tets += [[corner[a] for a in t] for t in KUHN]
    return coords, np.array(tets)


def test_the_enclosed_volume_is_cut_where_phi_crosses_a_half():
    """phi linear in a plane x + y/2 = c crosses tetrahedra anywhere: the volume on its
    side, its centroid and the content are exact (piecewise linear is linear there)."""
    coords, tets = _box(4)
    s = coords[:, 0] + 0.5 * coords[:, 1]
    phi = 0.5 + (0.61 - s)  # > 1/2 where x + y/2 < 0.61
    got = levelset.enclosed(coords, tets, phi)
    # the region x + y/2 < 0.61 in the unit cube: a trapezoid in (x, y), times z
    y = np.linspace(0, 1, 200001)
    width = np.clip(0.61 - 0.5 * y, 0, 1)
    area = np.trapezoid(width, y)
    assert got["volume"] == pytest.approx(area, rel=1e-9)
    cx = np.trapezoid(width**2 / 2, y) / area
    cy = np.trapezoid(width * y, y) / area
    assert got["centroid"] == pytest.approx([cx, cy, 0.5], rel=1e-8)
    # ∫ phi dV of a linear phi: the cube's volume times phi at its centre
    assert got["content"] == pytest.approx(0.5 + 0.61 - 0.75, rel=1e-12)


def test_the_starting_distance_is_to_the_marked_cells_faces():
    """A block of cells marked inside: each node's signed distance is the exact one to
    the block (positive inside, 0 on its faces), and the profile 1/2 there."""
    n = 8
    coords, tets = _box(n)
    centres = coords[tets].mean(axis=1)
    lo, hi = 0.25, 0.75
    inside = ((centres > lo) & (centres < hi)).all(axis=1)
    d = levelset.signed_distance(coords, tets, inside)
    outside = np.maximum(np.maximum(lo - coords, coords - hi), 0.0)
    exact_out = np.linalg.norm(outside, axis=1)
    exact_in = np.min(np.minimum(coords - lo, hi - coords), axis=1)
    within = ((coords > lo) & (coords < hi)).all(axis=1)
    exact = np.where(within, exact_in, -exact_out)
    assert d == pytest.approx(exact, abs=1e-12)
    phi = levelset.profile(d, 0.05)
    on = np.isclose(d, 0)
    assert phi[on] == pytest.approx(0.5)
    assert (phi[within & ~on] > 0.5).all() and (phi[~within & ~on] < 0.5).all()


def test_a_typed_velocity_is_taken_at_the_midpoint_under_crank_nicolson():
    """Only the time t moves, half a step back; names holding a t stay."""
    from puzzle.model import Quantity, SolveStep

    def step(scheme):
        return SolveStep(type="transient", settings={
            "time_step": Quantity(value=0.01, unit="s"), "end_time": Quantity(value=1, unit="s"),
            "time_scheme": scheme})  # fmt: skip

    shift = levelset._midpoint(step("crank_nicolson"))
    assert shift == pytest.approx(0.005)
    assert levelset._midpoint(step("bdf2")) == 0.0
    got = levelset._at_time("-1e-3*sin(3.14*x)*cos(3.14*t/2)+tan(t)+sqrt(t)", shift)
    assert got == "-1e-3*sin(3.14*x)*cos(3.14*(t-0.005)/2)+tan((t-0.005))+sqrt((t-0.005))"
    assert levelset._at_time("1e-3", shift) == "1e-3"


def test_the_clipped_volume_of_one_tetrahedron_adds_up():
    """Each case of corners inside (1, 2, 3) and its complement add to the whole."""
    p = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    whole = 1 / 6
    for s in ([1, -1, -2, -3], [1, 2, -1, -3], [1, 2, 3, -1], [0.3, -0.2, 0.5, -0.7]):
        s = np.array(s, float)
        v1, m1 = levelset._clip(p, s)
        v2, m2 = levelset._clip(p, -s)
        assert v1 + v2 == pytest.approx(whole, rel=1e-12)
        assert (m1 + m2) / whole == pytest.approx(p.mean(axis=0), rel=1e-12)
