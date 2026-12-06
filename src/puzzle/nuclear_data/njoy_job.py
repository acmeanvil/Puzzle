"""ENDF -> OpenMC HDF5 with NJOY, run in OpenMC's own Python (its environment or image),
without Puzzle: Puzzle copies this file next to the data and runs it (ADR 0112 step 1).

    python njoy_job.py --out DIR [--neutron DIR] [--photon DIR --relax DIR]
                       [--temperatures 250 294 ...] [--workers N]

Neutron ENDF files (*.endf, *.tendl) are processed at the temperatures, largest first;
photo-atomic files with their element's atomic relaxation file (photon data without it
crashes OpenMC 0.15 in photon transport, step 0). Work already done (`done.json` in OUT)
is skipped, so a stopped run continues. Then OUT/cross_sections.xml lists every file.
Progress lines start with "PROGRESS " for Puzzle to relay.
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from multiprocessing import Pool
from pathlib import Path

import openmc.data


def _neutron(job):
    path, out, temps = job
    t0 = time.perf_counter()
    try:
        work = Path(out) / "_njoy" / str(os.getpid())
        work.mkdir(parents=True, exist_ok=True)
        os.chdir(work)
        nuc = openmc.data.IncidentNeutron.from_njoy(path, temperatures=temps)
        h5 = Path(out) / "neutron" / f"{nuc.name}.h5"
        nuc.export_to_hdf5(h5, "w")
        return {
            "file": Path(path).name,
            "ok": True,
            "name": nuc.name,
            "s": round(time.perf_counter() - t0, 1),
        }
    except Exception as exc:
        return {
            "file": Path(path).name,
            "ok": False,
            "s": round(time.perf_counter() - t0, 1),
            "error": f"{type(exc).__name__}: {exc}",
            "tb": traceback.format_exc()[-600:],
        }


def _relaxation(relax_dir):
    found = {}
    for p in Path(relax_dir).glob("*.endf"):
        m = re.match(r"atom-(\d+)_", p.name)
        if m:
            found[int(m.group(1))] = p
    return found


def _photon_z(path):
    m = re.match(r"ph_(\d+)00_", path.name) or re.match(r"photoat-(\d+)_", path.name)
    return int(m.group(1)) if m else None


def _index(out):
    """OUT/cross_sections.xml, every path relative to OUT. (DataLibrary.export_to_xml
    writes the files' common folder as an absolute <directory>, which with neutron files
    alone is /work/neutron: a folder only the container has.)"""
    from xml.sax.saxutils import quoteattr

    lib = openmc.data.DataLibrary()
    for h5 in sorted((out / "neutron").glob("*.h5")) + sorted((out / "photon").glob("*.h5")):
        lib.register_file(h5)
    lines = ["<?xml version='1.0' encoding='UTF-8'?>", "<cross_sections>"]
    for entry in lib.libraries:
        rel = Path(entry["path"]).resolve().relative_to(out.resolve()).as_posix()
        lines.append(
            f"  <library materials={quoteattr(' '.join(entry['materials']))} "
            f"path={quoteattr(rel)} type={quoteattr(entry['type'])}/>"
        )
    lines.append("</cross_sections>")
    (out / "cross_sections.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--neutron")
    ap.add_argument("--photon")
    ap.add_argument("--relax")
    ap.add_argument("--temperatures", type=float, nargs="+", default=[294.0])
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    a = ap.parse_args(argv)
    out = Path(a.out)
    for d in ("neutron", "photon"):
        (out / d).mkdir(parents=True, exist_ok=True)
    done_file = out / "done.json"
    done = json.loads(done_file.read_text(encoding="utf-8")) if done_file.is_file() else {}

    def save():
        tmp = done_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(done, indent=1), encoding="utf-8")
        tmp.replace(done_file)

    failed = []
    if a.neutron:
        files = [p for p in Path(a.neutron).iterdir() if p.suffix in (".endf", ".tendl")]
        todo = sorted((p for p in files if p.name not in done), key=lambda p: -p.stat().st_size)
        print(
            f"PROGRESS neutron 0/{len(todo)} to process ({len(files) - len(todo)} done before), "
            f"{a.workers} workers, {len(a.temperatures)} temperatures",
            flush=True,
        )
        jobs = [(str(p), str(out), a.temperatures) for p in todo]
        with Pool(min(a.workers, max(1, len(jobs)))) as pool:
            for i, r in enumerate(pool.imap_unordered(_neutron, jobs), 1):
                if r["ok"]:
                    done[r["file"]] = {"name": r["name"], "s": r["s"]}
                    save()
                else:
                    failed.append(r)
                print(
                    f"PROGRESS neutron {i}/{len(jobs)} {r['file']} "
                    f"{'ok' if r['ok'] else 'FAILED ' + r['error']} {r['s']} s",
                    flush=True,
                )
    if a.photon:
        relax = _relaxation(a.relax) if a.relax else {}
        files = sorted(Path(a.photon).glob("*.endf"))
        for i, p in enumerate(files, 1):
            z = _photon_z(p)
            if z not in relax:
                failed.append(
                    {"file": p.name, "error": "no atomic relaxation file for Z=" + str(z)}
                )
                print(f"PROGRESS photon {i}/{len(files)} {p.name} FAILED no relaxation", flush=True)
                continue
            data = openmc.data.IncidentPhoton.from_endf(p, relax[z])
            data.export_to_hdf5(out / "photon" / f"{data.name}.h5", "w")
            print(f"PROGRESS photon {i}/{len(files)} {p.name} ok", flush=True)
    _index(out)
    summary = {
        "failed": [{k: f.get(k) for k in ("file", "error")} for f in failed],
        "neutron_cpu_s": round(sum(v["s"] for v in done.values()), 1),
    }
    print("RESULT " + json.dumps(summary), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
