"""Where NJOY processing runs: OpenMC's own Python, native or in its image (ADR 0112 step 1).

In order: PUZZLE_OPENMC_PYTHON (a Python with openmc and NJOY); Puzzle's `openmc`
environment (conda-forge, Linux and macOS); the pinned official OpenMC image through
Docker or Podman (Windows, and anywhere the environment is missing). The library's folder
is the job's working folder (mounted at /work in a container), so every input the job
reads is staged inside it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from puzzle.nuclear_data.store import NuclearDataError

# The official image step 0 measured (OpenMC 0.15.3 with DAGMC, libMesh and NJOY), by
# digest; its Python is the image's venv. `PUZZLE_OPENMC_IMAGE` overrides it.
OPENMC_IMAGE = (
    "openmc/openmc@sha256:7dc2e35019dd45ec8808f5964e2721a2862e811b2f2e55b8f72b6aacc81919a6"
)
IMAGE_PYTHON = "/openmc_venv/bin/python"
JOB = "njoy_job.py"


@dataclass(frozen=True)
class Runner:
    kind: str  # "native" or the engine's name
    python: str  # the interpreter, on the host or in the image
    image: str = ""

    def describe(self) -> str:
        return f"{self.kind}: {self.image or self.python}"

    def path(self, p: Path, workdir: Path) -> str:
        """`p` (inside `workdir`) as the job sees it."""
        if self.kind == "native":
            return str(p)
        from puzzle.jobs.runtime import CONTAINER_WORKDIR

        return f"{CONTAINER_WORKDIR}/{p.resolve().relative_to(workdir.resolve()).as_posix()}"

    def argv(self, args: list[str], workdir: Path, script: Path | None = None) -> list[str]:
        script = script or workdir / "_staging" / JOB
        command = [self.python, self.path(script, workdir), *args]
        if self.kind == "native":
            return command
        from puzzle.jobs.runtime import ContainerRuntime

        return ContainerRuntime(image=self.image, engine=self.kind).wrap(command, workdir)


def _native_python() -> str | None:
    if os.environ.get("PUZZLE_OPENMC_PYTHON"):
        return os.environ["PUZZLE_OPENMC_PYTHON"]
    from puzzle.jobs.runtime import environment

    env = environment("openmc")
    if env is not None:
        exe = env / ("python.exe" if os.name == "nt" else "bin/python")
        if exe.is_file():
            return str(exe)
    return None


def runner() -> Runner:
    """How NJOY jobs run here (PUZZLE_NUCLEAR_DATA_RUNTIME: auto, native, docker, podman)."""
    want = os.environ.get("PUZZLE_NUCLEAR_DATA_RUNTIME", "auto")
    if want in ("auto", "native"):
        python = _native_python()
        if python:
            return Runner("native", python)
        if want == "native":
            raise NuclearDataError(
                "no native OpenMC: set PUZZLE_OPENMC_PYTHON or install "
                "Puzzle's openmc environment (`pixi install -e openmc`)"
            )
    from puzzle.jobs.runtime import ENGINES, ContainerRuntime, _engine_up, find_engine

    engines = [want] if want in ENGINES else list(ENGINES)
    for engine in engines:
        if find_engine(engine) and _engine_up(ContainerRuntime(image=OPENMC_IMAGE, engine=engine)):
            return Runner(engine, IMAGE_PYTHON, _image(engine))
    raise NuclearDataError(
        "nowhere to run NJOY: no native OpenMC (Puzzle's openmc environment, Linux and macOS, "
        "or PUZZLE_OPENMC_PYTHON) and no running Docker or Podman for OpenMC's image"
    )


def _image(engine: str) -> str:
    """PUZZLE_OPENMC_IMAGE; else Puzzle's OpenMC image when built here (its Python is the same
    venv); else the official image by digest, which the engine pulls."""
    if os.environ.get("PUZZLE_OPENMC_IMAGE"):
        return os.environ["PUZZLE_OPENMC_IMAGE"]
    from puzzle.jobs.runtime import DEFAULT_IMAGES, ContainerRuntime

    ours = DEFAULT_IMAGES["openmc"]
    return ours if ContainerRuntime(image=ours, engine=engine).available("") else OPENMC_IMAGE


def native_environment(python: str) -> dict[str, str]:
    """The variables an activated environment would have: its program folders first on PATH,
    where NJOY is (openmc.data runs `njoy` from PATH; started by its interpreter alone, the
    environment isn't activated and NJOY isn't found, as the native Linux run showed), and on
    Windows what its activation scripts set."""
    from puzzle.jobs.runtime import activation_variables, conda_prefix, env_bin_dirs

    env = dict(os.environ)
    prefix = conda_prefix(Path(python))
    if prefix is not None:
        bins = [str(d) for d in env_bin_dirs(prefix) if d.is_dir()]
        env["PATH"] = os.pathsep.join([*bins, env.get("PATH", "")])
        env["CONDA_PREFIX"] = str(prefix)
        env.update(activation_variables(prefix, env))
    return env


def stage_job(workdir: Path) -> None:
    staging = workdir / "_staging"
    staging.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(__file__).with_name(JOB), staging / JOB)


def run_job(run: Runner, args: list[str], workdir: Path, say=None) -> dict:
    """Run the NJOY job; relays its progress lines, returns its RESULT summary."""
    stage_job(workdir)
    return run_script(run, workdir / "_staging" / JOB, args, workdir, say)


def run_script(run: Runner, script: Path, args: list[str], workdir: Path, say=None) -> dict:
    """Run `script` (inside `workdir`) in OpenMC's Python: lines starting "PROGRESS " are
    relayed, one starting "RESULT " (JSON) is returned."""
    import json

    argv = run.argv(args, workdir, script)
    if run.kind == "native":
        env = native_environment(run.python)
    else:
        from puzzle.jobs.runtime import ContainerRuntime

        env = ContainerRuntime(image=run.image, engine=run.kind).environment(argv)
    if say:
        say(f"running {script.name} ({run.describe()})")
    result: dict = {}
    tail: list[str] = []
    proc = subprocess.Popen(
        argv,
        cwd=workdir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line.startswith("PROGRESS ") and say:
                say(line[len("PROGRESS ") :])
            elif line.startswith("RESULT "):
                result = json.loads(line[len("RESULT ") :])
            elif line:
                tail = (tail + [line])[-20:]
        code = proc.wait()
    except BaseException:
        _stop(run, workdir, proc)
        raise
    if run.kind != "native":
        from puzzle.jobs.runtime import _forget

        _forget(workdir)
    if code != 0 and not result:
        raise NuclearDataError(f"{script.name} failed:\n  " + "\n  ".join(tail))
    return result


def _stop(run: Runner, workdir: Path, proc: subprocess.Popen) -> None:
    if run.kind != "native":
        from puzzle.jobs.runtime import stop_container

        stop_container(run.kind, workdir)
    if proc.poll() is None:
        proc.kill() if sys.platform == "win32" else proc.terminate()
