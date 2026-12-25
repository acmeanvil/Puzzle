"""ADR 0116 step 0: Apple's `container` against Docker Desktop on one Apple silicon Mac.

Answers the ADR's open questions before anything is built, and writes them to a JSON file
(default `container-engine.json` here) to be recorded in the ADR:

- versions (macOS, chip, `container`, Docker), `system status` and how long a start takes;
- a cold and a warm `run --rm <image> true` on each engine;
- what a container gets without `--cpus`/`--memory` (nproc, MemTotal);
- whether a bind mount keeps the user's ownership with `--user uid:gid`;
- whether `-v src:dst:ro` is accepted and read-only, and `--mount ...,readonly`;
- small-file and large-file writes through the bind mount (OpenFOAM's time folders,
  Elmer's VTU series);
- MPI in one container (`mpirun -np 2` in Elmer's image, as the user);
- NAFEMS LE1 solved by Elmer (an ARM image: native) and Code_Aster (Intel only: under
  Rosetta) through each engine, timed, with the answers compared.

Run on the Mac, with Docker Desktop running and `container system start` done:

    pixi run -e dev python scripts/measure_container_engine.py [--out FILE] [--skip-solves]

The solves on `container` go through a stand-in runtime defined here (the command line
ADR 0116 decision 2 describes); Puzzle itself is unchanged until these numbers are in.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ("container", "docker")


def sh(argv: list[str], timeout: float = 1800, **kw) -> dict:
    """Run `argv`; its exit code, seconds and the end of its output."""
    start = time.perf_counter()
    try:
        p = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **kw,
        )
        out = (p.stdout + p.stderr).strip()
        code = p.returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        out, code = f"{type(exc).__name__}: {exc}", None
    return {"argv": " ".join(argv), "code": code,
            "seconds": round(time.perf_counter() - start, 3), "output": out[-2000:]}  # fmt: skip


def images() -> dict[str, str]:
    from puzzle.jobs.runtime import DEFAULT_IMAGES

    return {"elmer": DEFAULT_IMAGES["elmer"], "code_aster": DEFAULT_IMAGES["code_aster"]}


def intel(solver: str) -> list[str]:
    """`container`'s flags for an Intel-only image (Code_Aster's)."""
    return ["--arch", "amd64", "--rosetta"] if solver == "code_aster" else []


def user() -> list[str]:
    return ["--user", f"{os.getuid()}:{os.getgid()}"]


def versions() -> dict:
    return {
        "macos": sh(["sw_vers", "-productVersion"])["output"],
        "machine": platform.machine(),
        "chip": sh(["sysctl", "-n", "machdep.cpu.brand_string"])["output"],
        "memory_bytes": int(sh(["sysctl", "-n", "hw.memsize"])["output"] or 0),
        "cores": os.cpu_count(),
        "container": sh(["container", "--version"])["output"],
        "docker": sh(["docker", "version", "--format", "{{.Server.Version}}"])["output"],
    }


def service() -> dict:
    """`system status` as it is now, then a stop and a timed start (the first start
    after boot is what a user meets)."""
    return {
        "status": sh(["container", "system", "status"]),
        "status_json": sh(["container", "system", "status", "--format", "json"]),
        "properties": sh(["container", "system", "property", "list", "--format", "json"]),
        "stop": sh(["container", "system", "stop"]),
        "status_stopped": sh(["container", "system", "status"]),
        "start": sh(["container", "system", "start"], timeout=600),
    }


def pulls() -> dict:
    out = {}
    for solver, image in images().items():
        arch = ["--arch", "amd64"] if solver == "code_aster" else []
        out[solver] = {"container": sh(["container", "image", "pull", *arch, image], 3600),
                       "docker": sh(["docker", "pull", image], 3600)}  # fmt: skip
    return out


def starts() -> dict:
    """Cold (first) and warm (second) `run --rm image true`, per engine and image."""
    out = {}
    for solver, image in images().items():
        for engine in ENGINES:
            extra = intel(solver) if engine == "container" else []
            runs = [sh([engine, "run", "--rm", *extra, "--entrypoint", "true", image])
                    for _ in range(3)]  # fmt: skip
            out[f"{solver}:{engine}"] = runs
    return out


def defaults() -> dict:
    image = images()["elmer"]
    probe = "nproc; grep MemTotal /proc/meminfo"
    return {e: sh([e, "run", "--rm", "--entrypoint", "sh", image, "-c", probe]) for e in ENGINES}


def mounts(scratch: Path) -> dict:
    """Ownership with --user, `:ro` on -v, and --mount readonly."""
    image, out = images()["elmer"], {}
    for engine in ENGINES:
        folder = scratch / f"mount-{engine}"
        folder.mkdir()
        (folder / "given.txt").write_text("x", encoding="utf-8")
        run = [engine, "run", "--rm", "--entrypoint", "sh", *user()]
        made = sh([*run, "-v", f"{folder}:/work", image, "-c", "echo y > /work/made.txt"])
        made_file = folder / "made.txt"
        owner = (made_file.stat().st_uid, made_file.stat().st_gid) if made_file.exists() else None
        ro = sh([*run, "-v", f"{folder}:/work:ro", image, "-c", "echo z > /work/ro.txt"])
        mount = sh([*run, "--mount", f"type=bind,source={folder},target=/work,readonly",
                    image, "-c", "cat /work/given.txt && echo z > /work/mount.txt"])  # fmt: skip
        out[engine] = {
            "write_as_user": made,
            "owner_is_user": owner == (os.getuid(), os.getgid()),
            "owner": owner,
            "dash_v_ro": ro,
            "dash_v_ro_blocked_write": not (folder / "ro.txt").exists(),
            "mount_readonly": mount,
            "mount_readonly_blocked_write": not (folder / "mount.txt").exists(),
        }
    return out


def file_speed(scratch: Path) -> dict:
    """2000 small files in 100 folders, and one 1 GiB file, through the bind mount."""
    image, out = images()["elmer"], {}
    small = "for d in $(seq 100); do mkdir -p /work/t$d; for f in $(seq 20); do " \
            "echo $d $f > /work/t$d/U$f; done; done"  # fmt: skip
    large = "dd if=/dev/zero of=/work/big bs=1M count=1024 2>&1 | tail -1"
    for engine in ENGINES:
        folder = scratch / f"speed-{engine}"
        folder.mkdir()
        run = [engine, "run", "--rm", "--entrypoint", "sh", *user(), "-v", f"{folder}:/work"]
        out[engine] = {"small_files": sh([*run, image, "-c", small]),
                       "one_gib": sh([*run, image, "-c", large])}  # fmt: skip
        shutil.rmtree(folder, ignore_errors=True)
    return out


def mpi() -> dict:
    image = images()["elmer"]
    cmd = "mpirun -np 2 hostname && mpirun -np 2 ElmerSolver_mpi --version | head -3"
    return {e: sh([e, "run", "--rm", "--entrypoint", "sh", *user(), "-e", "HOME=/tmp",
                   image, "-c", cmd]) for e in ENGINES}  # fmt: skip


def apple_runtime(solver: str):
    """ADR 0116 decision 2's command line, as a stand-in runtime for the solves."""
    from puzzle.jobs import runtime as rt

    @dataclass(frozen=True)
    class AppleRuntime(rt.ContainerRuntime):
        cpus: int = 4
        memory_gib: int = 8

        def wrap(self, command: list[str], workdir: Path) -> list[str]:
            name = rt._named("container", workdir)
            argv = ["container", "run", "--rm", "--name", name,
                    "--label", f"{rt.CONTAINER_LABEL}=1",
                    "-v", f"{workdir.resolve()}:{rt.CONTAINER_WORKDIR}",
                    "-w", rt.CONTAINER_WORKDIR, *user(), "-e", "HOME=/tmp",
                    "--cpus", str(self.cpus), "--memory", f"{self.memory_gib}G",
                    *intel(solver)]  # fmt: skip
            for folder, mount in self.mounts:
                argv += ["--mount", f"type=bind,source={folder},target={mount},readonly"]
            threads = rt.thread_environment()
            for key in (*rt.THREAD_VARIABLES, *rt.SERIAL_BLAS):
                argv += ["-e", f"{key}={threads[key]}"]
            return [*argv, self.image, *command]

        def available(self, executable: str) -> bool:
            return sh(["container", "image", "inspect", self.image])["code"] == 0

        def environment(self, argv):
            return None

        def memory(self):
            return self.memory_gib * 2**30

        def cancel(self, workdir: Path) -> None:
            name = rt._named("container", workdir)
            sh(["container", "kill", name])
            sh(["container", "delete", "--force", name])

    cores = int(rt.thread_environment()["OMP_NUM_THREADS"])
    return AppleRuntime(image=images()[solver], engine="container", cpus=cores)


def solve(solver: str, engine: str, scratch: Path) -> dict:
    """LE1 on `solver` through `engine`: seconds, σyy at D, the run's folder."""
    from unittest import mock

    from puzzle.model import Study
    from puzzle.project import load_project
    from puzzle.solve import run_study

    folder = scratch / f"le1-{solver}-{engine}"
    shutil.copytree(ROOT / "benchmarks" / "nafems_le1", folder,
                    ignore=shutil.ignore_patterns("results", ".puzzle", "__pycache__"))  # fmt: skip
    project = load_project(folder)
    study = next(s for s in project.of_type(Study) if s.name == "LE1")
    study.solver = solver  # LE1 is CalculiX's; a copy, so the repository's stays
    study_id = study.id
    env = {f"PUZZLE_{solver.upper()}_RUNTIME": "docker"} if engine == "docker" else {}
    start = time.perf_counter()
    try:
        with mock.patch.dict(os.environ, env):
            if engine == "container":
                with mock.patch("puzzle.solve.runtime_for", lambda s: apple_runtime(solver)):
                    run = run_study(project, study_id, folder, folder / "run")
            else:
                run = run_study(project, study_id, folder, folder / "run")
        seconds = time.perf_counter() - start
        syy = run.results.steps[-1].fields.get("stress")  # xx, yy, zz, xy, yz, zx
        peak = float(abs(syy.values[:, 1]).max()) if syy is not None else None
        return {"ok": True, "seconds": round(seconds, 1), "max_abs_syy_pa": peak}
    except Exception as exc:  # noqa: BLE001 - a failure is a finding here
        return {"ok": False, "seconds": round(time.perf_counter() - start, 1),
                "error": f"{type(exc).__name__}: {exc}"[-2000:]}  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="container-engine.json")
    parser.add_argument("--skip-solves", action="store_true")
    args = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("run this on an Apple silicon Mac (ADR 0116 step 0)")
    os.environ.setdefault("PUZZLE_USER_DIR", tempfile.mkdtemp(prefix="puzzle-user-"))
    os.environ.setdefault("PUZZLE_RUNNER", "off")  # the solves in this process, timed
    report: dict = {"when": time.strftime("%Y-%m-%d %H:%M:%S %z")}
    out = Path(args.out).resolve()

    def save():
        out.write_text(json.dumps(report, indent=1), encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="adr0116-") as tmp:
        scratch = Path(tmp)
        steps = [("versions", versions), ("service", service), ("pulls", pulls),
                 ("starts", starts), ("defaults", defaults),
                 ("mounts", lambda: mounts(scratch)), ("file_speed", lambda: file_speed(scratch)),
                 ("mpi", mpi)]  # fmt: skip
        if not args.skip_solves:
            steps += [(f"le1:{s}:{e}", lambda s=s, e=e: solve(s, e, scratch))
                      for s in ("elmer", "code_aster") for e in ENGINES]  # fmt: skip
        for name, step in steps:
            print(f"{name} ...", flush=True)
            report[name] = step()
            save()
    print(f"written: {out}")


if __name__ == "__main__":
    main()
