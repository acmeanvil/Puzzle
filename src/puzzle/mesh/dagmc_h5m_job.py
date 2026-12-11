"""DAGMC .h5m from Puzzle's facets, run in OpenMC's own Python (it has MOAB's pymoab; ADR
0112 step 2), without Puzzle: Puzzle copies this file next to the facets and runs it.

    python dagmc_h5m_job.py FOLDER [--materials JSON] [--check] [--volumes N]

FOLDER holds facets.npz (vertices in cm, surface_<id> triangles) and facets.json (each
surface's (forward, reverse) volumes; each volume's id). --materials names each volume's
material ({"<volume id>": "<name>"}: a DAGMC "mat:<name>" group); a volume without one is
void. Writes FOLDER/dagmc.h5m; --check runs DAGMC's check_watertight; --volumes N has
OpenMC locate N random points, each material's volume from the share in its cells
(proof it can track on it).
Prints "RESULT {json}".
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np


def write_h5m(folder, materials, filename="dagmc.h5m", reflecting=()):
    """`reflecting`: surface ids in DAGMC's "boundary:Reflecting" group (a mirror)."""
    from pymoab import core, types

    data = np.load(folder / "facets.npz")
    meta = json.loads((folder / "facets.json").read_text(encoding="utf-8"))
    mb = core.Core()
    tag = lambda name, size, kind, store: mb.tag_get_handle(  # noqa: E731
        name, size, kind, store, create_if_missing=True
    )
    t_cat = tag(
        types.CATEGORY_TAG_NAME, types.CATEGORY_TAG_SIZE, types.MB_TYPE_OPAQUE, types.MB_TAG_SPARSE
    )
    t_name = tag(
        types.NAME_TAG_NAME, types.NAME_TAG_SIZE, types.MB_TYPE_OPAQUE, types.MB_TAG_SPARSE
    )
    t_dim = tag(types.GEOM_DIMENSION_TAG_NAME, 1, types.MB_TYPE_INTEGER, types.MB_TAG_DENSE)
    t_gid = tag(types.GLOBAL_ID_TAG_NAME, 1, types.MB_TYPE_INTEGER, types.MB_TAG_DENSE)
    t_sense = tag("GEOM_SENSE_2", 2, types.MB_TYPE_HANDLE, types.MB_TAG_SPARSE)
    t_tol = tag("FACETING_TOL", 1, types.MB_TYPE_DOUBLE, types.MB_TAG_SPARSE)
    verts = mb.create_vertices(data["vertices"].ravel())
    volume_sets, surface_sets = {}, {}
    for v in meta["volumes"]:
        vs = mb.create_meshset()
        mb.tag_set_data(t_dim, vs, 3)
        mb.tag_set_data(t_cat, vs, "Volume")
        mb.tag_set_data(t_gid, vs, int(v["id"]))
        volume_sets[int(v["id"])] = vs
    for sid, (fw, rv) in meta["surfaces"].items():
        tri = data[f"surface_{sid}"]
        s = mb.create_meshset()
        mb.tag_set_data(t_dim, s, 2)
        mb.tag_set_data(t_cat, s, "Surface")
        mb.tag_set_data(t_gid, s, int(sid))
        surface_sets[int(sid)] = s
        conn = np.array([verts[int(i)] for i in tri.ravel()]).reshape(tri.shape)
        mb.add_entities(s, mb.create_elements(types.MBTRI, conn))
        mb.add_entities(s, [verts[int(i)] for i in np.unique(tri)])
        mb.add_parent_child(volume_sets[fw], s)
        reverse = 0
        if rv:
            mb.add_parent_child(volume_sets[rv], s)
            reverse = volume_sets[rv]
        mb.tag_set_data(t_sense, s, np.array([volume_sets[fw], reverse], dtype=np.uint64))
    groups = {}
    for vid, name in materials.items():
        groups.setdefault(name, []).append(volume_sets[int(vid)])
    for i, (name, members) in enumerate(sorted(groups.items()), 1):
        g = mb.create_meshset()
        mb.tag_set_data(t_cat, g, "Group")
        mb.tag_set_data(t_name, g, f"mat:{name}")
        mb.tag_set_data(t_gid, g, i)
        mb.add_entities(g, members)
    if reflecting:
        g = mb.create_meshset()
        mb.tag_set_data(t_cat, g, "Group")
        mb.tag_set_data(t_name, g, "boundary:Reflecting")
        mb.tag_set_data(t_gid, g, len(groups) + 1)
        mb.add_entities(g, [surface_sets[int(s)] for s in reflecting])
    root = mb.create_meshset()
    mb.add_entities(root, mb.get_entities_by_type(0, types.MBENTITYSET))
    mb.tag_set_data(t_tol, root, 1.0e-4)
    out = folder / filename
    mb.write_file(str(out))
    return out


def check(h5m):
    exe = shutil.which("check_watertight") or next(
        (str(p) for p in Path("/root").glob("**/bin/check_watertight")), None
    )
    if exe is None:
        return {"watertight": None, "check": "check_watertight not found"}
    done = subprocess.run(
        [exe, str(h5m)], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    text = done.stdout + done.stderr
    leaky = [line for line in text.splitlines() if "unsealed" in line or "unmatched" in line]
    ok = done.returncode == 0 and all(line.strip().startswith("0/") for line in leaky)
    return {"watertight": ok, "check": leaky[-3:]}


def volumes(h5m, folder, n, materials):
    """Each cell's volume as OpenMC finds it: n random points in the bounding box, each
    located by OpenMC itself (openmc.lib in plot mode: no nuclear data needed)."""
    import os

    import openmc
    import openmc.lib

    names = sorted(set(materials.values()))
    mats = []
    for name in names:  # placeholders: plot mode reads no cross sections
        m = openmc.Material(name=name)
        m.add_nuclide("H1", 1.0)
        m.set_density("g/cm3", 1.0)
        mats.append(m)
    dag = openmc.DAGMCUniverse(str(h5m), auto_geom_ids=True)
    root = dag.bounded_universe(padding_distance=1.0)
    (lo, hi) = dag.bounding_box
    work = folder / "volume"
    work.mkdir(exist_ok=True)
    model = openmc.Model(openmc.Geometry(root), openmc.Materials(mats), openmc.Settings())
    model.settings.run_mode = "plot"
    model.export_to_model_xml(work / "model.xml")
    rng = np.random.default_rng(1)
    points = lo + (hi - lo) * rng.random((n, 3))
    counts = {}
    here = os.getcwd()
    os.chdir(work)
    try:
        openmc.lib.init(["-p"], output=False)
        for xyz in points:
            try:
                cell, _ = openmc.lib.find_cell(xyz)
            except openmc.lib.exc.GeometryError:
                continue
            fill = cell.fill
            if fill is None or not hasattr(fill, "name"):  # void: the implicit complement
                continue
            counts[fill.name] = counts.get(fill.name, 0) + 1
        openmc.lib.finalize()
    finally:
        os.chdir(here)
    box = float(np.prod(hi - lo))
    out = {}
    for name, k in counts.items():  # by material: OpenMC renumbers DAGMC's cells
        p_hit = k / n
        out[name] = [p_hit * box, box * (p_hit * (1 - p_hit) / n) ** 0.5]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--materials", default="{}")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--volumes", type=int, default=0)
    ap.add_argument("--reflecting", default="[]")  # surface ids, a JSON list
    a = ap.parse_args(argv)
    folder = Path(a.folder)
    h5m = write_h5m(folder, json.loads(a.materials), reflecting=json.loads(a.reflecting))
    result = {"h5m": h5m.name, "bytes": h5m.stat().st_size}
    if a.check:
        result.update(check(h5m))
    if a.volumes:
        result["openmc_volumes_cm3"] = volumes(h5m, folder, a.volumes, json.loads(a.materials))
    print("RESULT " + json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
