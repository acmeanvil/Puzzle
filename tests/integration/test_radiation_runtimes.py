"""The radiation-transport runtimes end to end (ADR 0112 step 1; solvers.yml jobs `openmc`,
`openmc_image` and `cardinal`).

- NJOY through Puzzle's nuclear-data install makes a library (TENDL-2025 Li-7, fetched from
  TENDL), and OpenMC runs on it: a 14.1 MeV source in lithium-7 scores reactions and heating
  (NJOY's HEATR KERMA, so the processing made usable data). Native (the openmc environment)
  or in the image.
- Cardinal's own regression tutorials (lwr_solid: CSG pincell with cell tallies and heat
  conduction; dagmc: a DAGMC pincell with a mesh tally) agree with their gold CSVs, on
  ENDF/B-VII.1 installed by `puzzle nuclear-data install endf-b-vii.1`.
"""

from __future__ import annotations

import subprocess

import pytest
from solvers import available

from puzzle import nuclear_data as nd
from puzzle.nuclear_data import process

CHECK = """\
import json, sys
from pathlib import Path
import openmc

xs, work = sys.argv[1], Path(sys.argv[2])
work.mkdir(parents=True, exist_ok=True)
li = openmc.Material()
li.add_nuclide("Li7", 1.0)
li.set_density("g/cm3", 0.5)
mats = openmc.Materials([li])
mats.cross_sections = xs
cell = openmc.Cell(fill=li, region=-openmc.Sphere(r=20.0, boundary_type="vacuum"))
settings = openmc.Settings(run_mode="fixed source", batches=5, particles=2000,
    source=openmc.IndependentSource(energy=openmc.stats.Discrete([14.1e6], [1.0])))
tally = openmc.Tally()
tally.scores = ["flux", "total", "heating"]
model = openmc.Model(openmc.Geometry([cell]), mats, settings, openmc.Tallies([tally]))
sp = model.run(cwd=work, output=False)
with openmc.StatePoint(sp) as p:
    flux, total, heating = p.tallies[tally.id].mean.ravel()
result = {"flux": float(flux), "total": float(total), "heating": float(heating)}
print("RESULT " + json.dumps(result))
"""


@pytest.mark.skipif(not available("openmc"), reason="openmc not available")
def test_njoy_makes_a_library_openmc_runs_on(tmp_path, monkeypatch):
    monkeypatch.setenv("PUZZLE_NUCLEAR_DATA", str(tmp_path / "nd"))
    e = nd.install("tendl-2025", nuclides=["Li7"], say=print)
    assert e.nuclides == ["Li7"] and e.counts == {"neutron": 1}
    index = e.cross_sections.read_text(encoding="utf-8")
    assert 'path="neutron/Li7.h5"' in index and "<directory>" not in index  # usable anywhere
    assert nd.check("tendl-2025")[0]
    script = e.path / "_staging" / "check_li7.py"  # scratch: outside the checksum
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(CHECK, encoding="utf-8")
    run = process.runner()
    args = [run.path(e.cross_sections, e.path), run.path(e.path / "_staging" / "run", e.path)]
    result = process.run_script(run, script, args, e.path, say=print)
    assert result["flux"] > 0 and result["total"] > 0 and result["heating"] > 0, result


TUTORIAL = """\
set -e
export OPENMC_CROSS_SECTIONS=/data/cross_sections.xml
case=$1; shift
rm -rf /tmp/$case && cp -r /opt/cardinal/tutorials/$case /tmp/$case && cd /tmp/$case
cardinal-opt -i mesh.i --mesh-only mesh_in.e > mesh.log 2>&1
mpirun -np 2 cardinal-opt -i solid.i "$@" > run.log 2>&1 || { tail -30 run.log; exit 1; }
python3 /opt/cardinal/contrib/moose/python/mooseutils/csvdiff.py \\
    solid_out_openmc0.csv gold/solid_out_openmc0.csv
"""


@pytest.mark.skipif(not available("cardinal"), reason="cardinal not available")
@pytest.mark.parametrize(
    ("case", "args"),
    [
        ("lwr_solid", ["Executioner/num_steps=1", "openmc:Problem/particles=1000",
                       "openmc:Problem/inactive_batches=5", "openmc:Problem/batches=10"]),
        ("dagmc", []),
    ],
)  # fmt: skip
def test_cardinal_tutorials_match_their_gold_files(case, args, tmp_path):
    from puzzle.jobs.runtime import DEFAULT_IMAGES, find_engine

    library = nd.get("endf-b-vii.1")
    if library is None:
        pytest.skip("ENDF/B-VII.1 not installed: `puzzle nuclear-data install endf-b-vii.1`")
    engine = find_engine("docker") or find_engine("podman")
    script = tmp_path / "tutorial.sh"
    script.write_text(TUTORIAL, encoding="utf-8", newline="\n")
    argv = [engine, "run", "--rm", "-v", f"{library.path}:/data:ro", "-v", f"{tmp_path}:/step",
            DEFAULT_IMAGES["cardinal"], "sh", "/step/tutorial.sh", case, *args]  # fmt: skip
    done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=3600)
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "Files are the same" in out, out[-3000:]
