"""A component's geometry as DAGMC facets (ADR 0112 decision 4, step 2): the mesher's
assembly re-read, surfaces refined by curvature, oriented by the geometry, each shared
face once with both volumes' senses, every volume closed and its volume against the
B-rep's."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from puzzle.mesh import dagmc

sys.path.insert(0, str(Path(__file__).parent))

GODIVA_R = 0.087407  # m: Godiva's radius (HEU-MET-FAST-001)


def _assembly(folder: Path, build) -> Path:
    """An assembly as the mesher leaves one: `build()` makes OCC volumes, each grouped."""
    import gmsh

    from puzzle.geometry import gmsh_session
    from puzzle.mesh.generate import _write_assembly

    with gmsh_session("test-assembly"):
        names = build()
        gmsh.model.occ.synchronize()
        for (_, tag), name in zip(gmsh.model.getEntities(3), names, strict=True):
            gmsh.model.setPhysicalName(3, gmsh.model.addPhysicalGroup(3, [tag]), name)
        _write_assembly(folder)
    return folder


def _sphere():
    import gmsh

    gmsh.model.occ.addSphere(0, 0, 0, GODIVA_R)
    return ["Godiva"]


def test_a_sphere_is_closed_and_its_volume_kept(tmp_path):
    folder = _assembly(tmp_path, _sphere)
    fine = dagmc.facets(folder, facet_angle=1.0)
    (vol,) = fine.volumes.values()
    assert vol.groups == ["Godiva"] and list(fine.senses.values()) == [(vol.id, 0)]
    assert abs(vol.error) < 2e-4, vol.error  # chord error of a 1-degree faceting
    assert vol.faceted_volume < vol.brep_volume  # facets cut corners: inside the sphere
    coarse = dagmc.facets(folder, facet_angle=10.0)
    assert abs(coarse.worst_error()) > abs(fine.worst_error())
    assert coarse.triangles < fine.triangles


def test_two_boxes_share_their_face_once(tmp_path):
    def boxes():
        import gmsh

        a = gmsh.model.occ.addBox(0, 0, 0, 0.1, 0.1, 0.1)
        b = gmsh.model.occ.addBox(0.1, 0, 0, 0.1, 0.1, 0.1)
        gmsh.model.occ.fragment([(3, a)], [(3, b)])
        return ["Left", "Right"]

    f = dagmc.facets(_assembly(tmp_path, boxes))
    assert len(f.surfaces) == 11  # 6 + 6 faces, the shared one once
    shared = [s for s, (fw, rv) in f.senses.items() if rv]
    assert len(shared) == 1 and set(f.senses[shared[0]]) == set(f.volumes)
    for v in f.volumes.values():
        assert v.faceted_volume == pytest.approx(1e-3, rel=1e-9)  # flat faces: exact
    assert sorted(g for v in f.volumes.values() for g in v.groups) == ["Left", "Right"]


def test_a_shell_round_a_core_shares_a_centre_and_has_a_cavity(tmp_path):
    """ADR 0112 step 4: nested bodies (a tokamak's wall round its chamber, the LiD
    sphere's shells) share a centre of mass, so the re-read volumes are matched by volume
    too; the shell's boundary is two closed surfaces, the outside and the cavity, each
    turned to point out of the shell."""

    def nested():
        import gmsh

        outer = gmsh.model.occ.addSphere(0, 0, 0, 0.1)
        inner = gmsh.model.occ.addSphere(0, 0, 0, 0.06)
        gmsh.model.occ.fragment([(3, outer)], [(3, inner)])
        return ["Core", "Shell"]

    f = dagmc.facets(_assembly(tmp_path, nested), facet_angle=2.0)
    volumes = {v.groups[0]: v for v in f.volumes.values()}
    import math

    core = 4 / 3 * math.pi * 0.06**3
    assert volumes["Core"].brep_volume == pytest.approx(core, rel=1e-6)
    assert volumes["Shell"].brep_volume == pytest.approx(4 / 3 * math.pi * 0.1**3 - core, rel=1e-6)
    for v in f.volumes.values():  # positive and close: every face pointing out of its body
        assert abs(v.error) < 2e-3, (v.groups, v.error)
    (shared,) = [s for s, (fw, rv) in f.senses.items() if rv]
    assert set(f.senses[shared]) == set(f.volumes)


def test_from_the_mesher_to_the_files(tmp_path):
    from conftest_geometry import bar_project, write_bar_step

    from puzzle.mesh.generate import generate_mesh
    from puzzle.model import Physics

    step = write_bar_step(tmp_path / "bar.step", size=(0.1, 0.02, 0.02))
    project, comp = bar_project(step, [Physics(type="heat_transfer")], mesh_size_mm=10.0)
    result = generate_mesh(project, comp.id, tmp_path, tmp_path / "mesh",
                           assembly_to=tmp_path / "assembly")  # fmt: skip
    assert len(result.mesh.node_ids) == 0  # no mesh made: the geometry only
    saved = json.loads((tmp_path / "assembly" / "volumes.json").read_text(encoding="utf-8"))
    (volume,) = saved["volumes"]
    assert volume["volume"] == pytest.approx(0.1 * 0.02 * 0.02, rel=1e-9) and volume["groups"]
    f = dagmc.facets(tmp_path / "assembly")
    report = dagmc.write(f, tmp_path / "dagmc")
    assert abs(report["worst_volume_error"]) < 1e-9 and report["triangles"] > 0
    import numpy as np

    data = np.load(tmp_path / "dagmc" / "facets.npz")
    assert np.ptp(data["vertices"][:, 0]) == pytest.approx(10.0)  # 0.1 m in cm
