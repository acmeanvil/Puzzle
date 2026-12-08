"""DAGMC .h5m from Puzzle's facets in OpenMC's runtime (ADR 0112 step 2): written by MOAB,
watertight by DAGMC's own check, and tracked by OpenMC: its stochastic volume of each cell
matches the faceted volume (a Godiva-sized sphere; two boxes sharing a face)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from solvers import available

sys.path.insert(0, str(Path(__file__).parents[1]))

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")


def test_sphere_and_boxes_become_watertight_h5m_openmc_tracks(tmp_path):
    import gmsh
    from test_dagmc_facets import GODIVA_R, _assembly

    from puzzle.mesh import dagmc

    def build():
        gmsh.model.occ.addSphere(0, 0, 0, GODIVA_R)
        a = gmsh.model.occ.addBox(0.2, 0, 0, 0.1, 0.1, 0.1)
        b = gmsh.model.occ.addBox(0.3, 0, 0, 0.1, 0.1, 0.1)
        gmsh.model.occ.fragment([(3, a)], [(3, b)])
        return ["Godiva", "Left", "Right"]

    f = dagmc.facets(_assembly(tmp_path / "assembly", build), facet_angle=2.0)
    report = dagmc.write(f, tmp_path / "dagmc")
    materials = {v.id: v.groups[0].lower() for v in f.volumes.values()}
    result = dagmc.build_h5m(tmp_path / "dagmc", materials, volumes=300_000, say=print)
    assert result["watertight"] is True, result
    faceted = {materials[v.id]: v.faceted_volume * 1e6 for v in f.volumes.values()}  # cm^3
    estimated = result["openmc_volumes_cm3"]  # by material: OpenMC renumbers the cells
    assert set(estimated) == set(faceted) == {"godiva", "left", "right"}
    for name, (mean, sd) in estimated.items():
        assert abs(mean - faceted[name]) < 4 * sd + 1e-3 * faceted[name], (name, mean, sd)
    assert abs(report["worst_volume_error"]) < 1e-3
