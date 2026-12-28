"""Where a solver command runs: on the host, or inside a container image.

Selection (ADR 0013), per solver:
1. `PUZZLE_<SOLVER>_RUNTIME`, else `PUZZLE_RUNTIME`: "auto" (default), "native",
   "docker" or "podman".
2. "auto" runs natively when the solver's executable is found, otherwise in its
   container image when an engine (podman, then docker) has that image locally,
   otherwise natively (which reports the solver as missing). A solver listed in
   `CONTAINER_FIRST` for this platform tries its image first (FEniCSx on Windows).
3. For containers, `PUZZLE_<SOLVER>_IMAGE` overrides the default image.
4. For native runs, `PUZZLE_SOLVER_PATH` (os.pathsep-separated) is searched before PATH,
   then the pixi solver environments beside the one Puzzle runs in (`pixi_solver_dirs`).
"""

from __future__ import annotations

import atexit
import contextlib
import contextvars
import os
import shutil
import subprocess
import sys
import threading
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import cache
from pathlib import Path

# Images built from containers/<solver>/Dockerfile. MOOSE, Palace, OpenMC, Cardinal,
# Code_Saturne and Elmer are published on ghcr.io (ADR 0114 decision 7, 2026-12-13),
# FEniCSx, OpenFOAM and Code_Aster 2026-12-17, and pinned by digest after their tag:
# Docker and Podman resolve such a reference by the digest (all but Code_Aster's an index
# of Intel and ARM Linux, the machine's own pulled). CalculiX's isn't (it runs natively
# everywhere): `.github/workflows/images.yml` pushes one and prints the digest to pin.
DEFAULT_IMAGES = {
    "calculix": "ghcr.io/acmeanvil/puzzle-calculix:2.23",
    # linux/amd64 and linux/arm64 under one tag, each tested before it was pushed
    "elmer": "ghcr.io/acmeanvil/puzzle-elmer:26.2@sha256:"
    "9556da6e78a93cf871fd1902abc0b98d4e2e8b750135871127a92f8f71db7d85",
    # Intel only (conda-forge has no ARM Linux Code_Aster): Apple silicon runs it in Rosetta
    "code_aster": "ghcr.io/acmeanvil/puzzle-code-aster:18.1@sha256:"
    "66b9929cebae5691441d106b3d8c1a578d3fe8c57bd0fdd24a6829bbd1aa3043",
    "code_saturne": "ghcr.io/acmeanvil/puzzle-code-saturne:9.2@sha256:"
    "ef85247a27b74a80f134a89eb1a5884fcea60413a6e5811ff5fdddc1cc794275",
    "openfoam": "ghcr.io/acmeanvil/puzzle-openfoam:2412@sha256:"
    "1805ea7101c916785d30e73698835ae4fbc7d63b1603cbdcf6108b404a35deec",
    # Intel and ARM; first on Windows, where conda-forge's dolfinx has no PETSc
    "fenicsx": "ghcr.io/acmeanvil/puzzle-fenicsx:0.11@sha256:"
    "014f78ac3c4deeee5002cdfc76d031e91f454b260e4d7b17ca5a90b94ba6a6de",
    # ADR 0085: OpenCourant's own image (release latest-20261011), pinned by its digest
    # alone, which Docker, Podman and Apptainer (docker://) all take
    "opencourant": "docker.io/opencourant/opencourant@sha256:"
    "b3f042fe55bd856476bd1acc8ba9c55faa3f964e9d53b53eba3b3c7de5e4e874",
    # ADR 0111: a thin image over the official idaholab/moose (pinned by digest there),
    # and Palace built from its release
    "moose": "ghcr.io/acmeanvil/puzzle-moose:2026.08.15@sha256:"
    "c3836e6804853d7f44bd139e0ffc18fada80e21f85e39f9894d2e0fbafac8ab0",
    "palace": "ghcr.io/acmeanvil/puzzle-palace:0.20.0@sha256:"
    "2735bca21eee5227c36d08aaeaa4828de5848498e1d53de64ea2d8f0e87937d3",
    # ADR 0112: a thin image over the official openmc/openmc (pinned by digest there), adding
    # openmc-plasma-source and pymoab; the native route is the `openmc` pixi environment
    "openmc": "ghcr.io/acmeanvil/puzzle-openmc:0.15.3@sha256:"
    "8ffe62530d7d4bef62d71ce8aeb8b7b273bcbbff883f3c6d171ec0bbfd352ec7",
    # ADR 0112 decision 8: Cardinal (OpenMC inside MOOSE) built from source at v0.1, with
    # Double-Down
    "cardinal": "ghcr.io/acmeanvil/puzzle-cardinal:0.1@sha256:"
    "8de1cc9a2f1729b420d08af5b40b847bebc084406a7f2d77e21d1359e3592066",
}

# Named volumes mounted into a solver's container, kept between runs: FEniCSx's
# compiled forms (the image sets XDG_CACHE_HOME=/cache), compiled once, not per solve.
CONTAINER_CACHES = {"fenicsx": ("puzzle-fenicsx-cache", "/cache")}

# Solvers whose container beats the native build on a platform, so "auto" tries the
# container first there (and falls back to native without the image or an engine).
# Measured on Windows 11 (2026-11-08, each solver's integration tests both ways):
# - FEniCSx: conda-forge's win-64 dolfinx has no PETSc (single-threaded SuperLU
#   instead): 3D eddy-current cases ran over 27 min natively, 34-49 s in the image.
# - Elmer: the Windows build (26.2 installer) failed 19 of 31 (segfaults in 3D
#   magnetics, transient dynamics, body loads); the image passed them all, MPI included.
# - Code_Aster: both passed all 21; the image was 10-23 % faster on the larger runs.
# CalculiX stays native: both passed, the image about 1.4x slower (start-up costs).
# OpenCourant (ADR 0085) runs from its own image everywhere until native runs from its
# release zips are built (step 3).
# MOOSE and Palace (ADR 0111) have no native build of Puzzle's: their images first
# everywhere, a user's own install (PUZZLE_MOOSE_PATH, PUZZLE_PALACE_PATH) otherwise.
# OpenMC (ADR 0112 step 2, the maintainer's choice): its image first everywhere, since
# writing DAGMC needs pymoab and the mesh tally libMesh, which conda-forge's build lacks;
# native runs follow once Puzzle writes MOAB's HDF5 itself.
CONTAINER_FIRST = {
    "win32": (
        "fenicsx",
        "elmer",
        "code_aster",
        "opencourant",
        "moose",
        "palace",
        "cardinal",
        "openmc",
    ),  # fmt: skip
    "darwin": ("opencourant", "moose", "palace", "cardinal", "openmc"),
    "linux": ("opencourant", "moose", "palace", "cardinal", "openmc"),
}

# Solvers whose image is published (pulled on first use): with an engine here, "auto"
# takes the container even before the image is pulled (ADR 0085). Without one, a native
# run (OpenCourant fetches its release then, `adapters.opencourant.native`).
PUBLISHED_IMAGES = frozenset(
    {
        "opencourant",
        "moose",
        "palace",
        "openmc",
        "cardinal",
        "code_saturne",
        "elmer",
        "fenicsx",
        "openfoam",
        "code_aster",
    }
)

# The executable that proves a solver is installed natively.
EXECUTABLES = {
    "calculix": "ccx",
    "elmer": "ElmerSolver",
    "code_aster": "run_aster",
    "code_saturne": "code_saturne",
    "openfoam": "simpleFoam",
    "opencourant": "starter",
    "moose": "combined-opt",
    "palace": "palace",
    "openmc": "openmc",
    "cardinal": "cardinal-opt",
}

CONTAINER_WORKDIR = "/work"
ENGINES = ("podman", "docker")


class SolverNotFound(RuntimeError):
    pass


class Runtime(ABC):
    @abstractmethod
    def wrap(self, command: list[str], workdir: Path) -> list[str]:
        """The full argv that runs `command` with `workdir` as its working directory."""

    @abstractmethod
    def describe(self) -> str:
        """A short label recorded with each run, e.g. the image name."""

    @abstractmethod
    def available(self, executable: str) -> bool:
        """Whether `executable` can run here (on PATH, or the image is present locally)."""

    def environment(self, argv: list[str]) -> dict[str, str] | None:
        """Environment variables for the process; None inherits Puzzle's own."""
        return None

    def memory(self) -> int | None:
        """Bytes of memory a run can have here (the machine's, or a container VM's)."""
        from puzzle.machine import memory_bytes

        return memory_bytes()

    # A remote runtime (ADR 0021) stages the case before the job, fetches it after and
    # stops the far end on a cancel; here they do nothing.
    def prepare(self, command: list[str], workdir: Path, say=None) -> None:
        """Before the job: what the runtime needs in place."""
        return None

    def finish(self, workdir: Path, say=None) -> None:
        """After the job (run or failed): its files where the adapter reads them."""
        return None

    def cancel(self, workdir: Path) -> None:
        """On a cancel or a timeout, after the local process is stopped."""
        return None


# Threads a run may use, for OpenMP solvers and CalculiX's own counters. Without them
# CalculiX factors on one core (a frictional contact took hours instead of minutes).
THREAD_VARIABLES = (
    "OMP_NUM_THREADS",
    "CCX_NPROC_EQUATION_SOLVER",
    "CCX_NPROC_STIFFNESS",
    "CCX_NPROC_RESULTS",
)

# BLAS kept to one thread where the solver threads above it: conda-forge's Linux
# FEniCSx environment links BLIS (pthreads), which also reads OMP_NUM_THREADS, so each
# of MUMPS's OpenMP threads started its own BLIS threads. NAFEMS LE1 on 16 cores took
# 8 s with this and never finished (> 5 min) without it.
SERIAL_BLAS = {"BLIS_NUM_THREADS": "1"}


def _setting(key: str, fallback: int) -> int:
    try:
        from puzzle.settings import current

        return int(current().get(key) or fallback)
    except Exception:  # noqa: BLE001 - no settings (a bare script)
        return fallback


def thread_count() -> int:
    """Settings > Solvers > Cores per run: 0 (the default) means automatic,
    `machine.default_cores` (4, or one fewer than the physical cores on smaller machines)."""
    from puzzle.machine import default_cores

    wanted = _setting("solvers.threads", 0)
    return wanted if wanted > 0 else default_cores()


def process_count() -> int:
    """Settings > Solvers > Parallel processes per run (MPI, where a solver can split)."""
    return max(1, min(_setting("solvers.processes", 1), thread_count()))


def threads_per_process(processes: int | None = None) -> int:
    """The cores per run shared out among a run's processes, at least one each."""
    return max(1, thread_count() // (processes or 1))


def thread_environment(base: dict[str, str] | None = None, processes: int = 1) -> dict[str, str]:
    """`base` (else Puzzle's own environment) with the thread counts added, keeping any
    the user set themselves; `processes` share the cores (an MPI run)."""
    env = dict(os.environ if base is None else base)
    n = str(threads_per_process(processes))
    for name in THREAD_VARIABLES:
        env.setdefault(name, n)
    for name, value in SERIAL_BLAS.items():
        env.setdefault(name, value)
    return env


@dataclass(frozen=True)
class NativeRuntime(Runtime):
    search_path: str | None = None

    def wrap(self, command: list[str], workdir: Path) -> list[str]:
        exe = shutil.which(command[0], path=self._path())
        if exe is None:
            from puzzle import solver_setup

            if solver_setup.waiting():  # macOS: linked on first launch, not there yet
                raise SolverNotFound(
                    f"'{command[0]}' isn't set up yet: Puzzle is still setting up its "
                    "solvers after installing (Settings > Solvers shows how far it is; "
                    "`puzzle solvers --setup` does it now)"
                )
            raise SolverNotFound(
                f"'{command[0]}' was not found: not on PUZZLE_SOLVER_PATH or PATH, not in the "
                "pixi solver environments, and no Docker or Podman with the solver's image. "
                "Install the solver natively (e.g. pixi install -e calculix), or start Docker "
                "and build its image from containers/"
            )
        return [exe, *command[1:]]

    def describe(self) -> str:
        return "native"

    def available(self, executable: str) -> bool:
        return shutil.which(executable, path=self._path()) is not None

    def environment(self, argv: list[str]) -> dict[str, str] | None:
        """Activate the solver's conda/pixi environment, if it lives in one.

        Puzzle runs solver binaries directly. Without activation, Windows can't find
        the environment's DLLs (exit 0xC0000135), and some solvers can't find their
        data files, so put the environment's directories first on PATH and set
        CONDA_PREFIX, as `conda activate` would.
        """
        prefix = conda_prefix(Path(argv[0]))
        if prefix is None:
            return thread_environment()
        env = thread_environment()
        env["PATH"] = os.pathsep.join([*map(str, env_bin_dirs(prefix)), env.get("PATH", "")])
        env["CONDA_PREFIX"] = str(prefix)
        env.update(activation_variables(prefix, env))
        if sys.platform.startswith("linux"):
            # MPICH over UCX opens every network device it finds as MPI starts, even
            # for one process: on GitHub's ARM machines (Azure's MANA adapter) its
            # ud_verbs transport failed there and dolfinx's import aborted. A native
            # run is on this machine, so shared memory and TCP do.
            env.setdefault("UCX_TLS", "self,sm,tcp")
        if (prefix / "share" / "elmersolver").is_dir():
            # Relocated conda Elmer can't find its files from the compiled-in prefix.
            env["ELMER_HOME"] = str(prefix)
        return env

    def _path(self) -> str:
        parts = [self.search_path, os.environ.get("PATH"), *map(str, pixi_solver_dirs())]
        return os.pathsep.join(p for p in parts if p)


# The pixi solver environments (pixi.toml), and where each keeps its programs.
# calculix-pardiso first: a CalculiX built with PARDISO, when one was built there.
PIXI_SOLVER_ENVS = ("calculix-pardiso", "calculix", "fenicsx", "code-aster", "netgen", "openmc")


def environment(name: str) -> Path | None:
    """Puzzle's own environment `name` (a solver's, netgen, mmg, scripts, runner), if
    it is beside the one Puzzle runs in.

    Two layouts: a pixi checkout's `.pixi/envs/<name>`, siblings of Puzzle's; and the
    installer's (ADR 0068), where Puzzle is the base environment and the others are its
    `envs/<name>`, as conda constructor lays them out. Anything else gives none. So does
    an installed environment still waiting to be linked (macOS, `puzzle.solver_setup`):
    its folder holds a package list and nothing to run.
    """
    here = Path(sys.prefix).resolve()
    if (here / "pkgs" / "envs-later" / name).is_dir():
        return None
    found = [here / "envs" / name]
    if here.parent.name == "envs" and here.parent.parent.name == ".pixi":
        found.append(here.parent / name)
    return next((env for env in found if env.is_dir()), None)


def pixi_solver_dirs() -> list[Path]:
    """The solver environments' program folders beside the environment Puzzle runs in.

    `pixi run -e dev` puts them on PUZZLE_SOLVER_PATH, but Puzzle started any other way
    (the dev env's own `puzzle`, an editor's Python, an MCP client, the installed app)
    gets no activation, and solvers went missing (`environment` says where they are).
    """
    subdirs = ["Library/bin", ""] if os.name == "nt" else ["bin"]
    envs = [env for e in PIXI_SOLVER_ENVS if (env := environment(e)) is not None]
    return [env / d for env in envs for d in subdirs if (env / d).is_dir()]


def conda_prefix(executable: Path) -> Path | None:
    """The conda/pixi environment containing `executable` (the folder with conda-meta)."""
    for parent in list(executable.resolve().parents)[:3]:
        if (parent / "conda-meta").is_dir():
            return parent
    return None


def activation_variables(prefix: Path, env: dict[str, str]) -> dict[str, str]:
    """What the environment's own activation scripts set, on Windows.

    Some packages need theirs: Intel MPI's sets I_MPI_ROOT and its libfabric folders,
    without which FEniCSx's MPI won't start (ADR 0068's Windows smoke test). `conda
    activate` runs `etc/conda/activate.d/*.bat`; so does this, once per environment, in
    cmd, keeping the variables they change. Elsewhere (no such scripts that solvers
    need yet) and on any failure, nothing.
    """
    if os.name != "nt":
        return {}
    scripts = sorted((prefix / "etc" / "conda" / "activate.d").glob("*.bat"))
    if not scripts:
        return {}
    return dict(_activated(str(prefix), tuple(map(str, scripts)), env.get("PATH", "")))


@cache
def _activated(prefix: str, scripts: tuple[str, ...], path: str) -> tuple[tuple[str, str], ...]:
    import tempfile

    lines = ["@echo off", f'set "CONDA_PREFIX={prefix}"', f'set "PATH={path}"']
    lines += [f'call "{s}"' for s in scripts]
    lines += ["echo ===puzzle-activated===", "set"]
    before = {**os.environ, "CONDA_PREFIX": prefix, "PATH": path}
    with tempfile.TemporaryDirectory() as tmp:
        bat = Path(tmp) / "activate.bat"
        bat.write_text("\r\n".join(lines) + "\r\n", newline="", encoding="utf-8")  # no \r\r\n
        try:
            out = subprocess.run(["cmd", "/d", "/c", str(bat)], capture_output=True, text=True,
                                 errors="replace", timeout=60, env=before).stdout  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            return ()
    return tuple(_changed(before, out.split("===puzzle-activated===", 1)[-1]))


def _changed(before: dict[str, str], listing: str) -> list[tuple[str, str]]:
    """The variables in `set`'s listing that differ from `before` (names as Windows
    compares them, ignoring case)."""
    old = {k.upper(): v for k, v in before.items()}
    out = []
    for line in listing.splitlines():
        name, eq, value = line.partition("=")
        if eq and name and old.get(name.upper()) != value:
            out.append((name, value))
    return out


def env_bin_dirs(prefix: Path) -> list[Path]:
    """The directories `conda activate` puts on PATH for an environment."""
    if os.name == "nt":
        subdirs = ["", "Library/mingw-w64/bin", "Library/usr/bin", "Library/bin", "Scripts", "bin"]
    else:
        subdirs = ["bin"]
    return [prefix / d for d in subdirs]


# Where Docker and Podman install their command when it isn't on PATH: an app started
# from the Dock or an editor doesn't get the shell's PATH (Docker Desktop on macOS).
ENGINE_DIRS = [
    "~/.docker/bin",
    "/Applications/Docker.app/Contents/Resources/bin",
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "/opt/podman/bin",
    "~/.rd/bin",
    r"C:\Program Files\Docker\Docker\resources\bin",
    r"C:\Program Files\RedHat\Podman",
]


def find_engine(engine: str) -> str | None:
    """The container engine's executable: on PATH, else where its installer puts it."""
    extra = os.pathsep.join(str(Path(d).expanduser()) for d in ENGINE_DIRS)
    return shutil.which(engine) or shutil.which(engine, path=extra)


@dataclass(frozen=True)
class ContainerRuntime(Runtime):
    image: str
    engine: str = "docker"
    caches: tuple[tuple[str, str], ...] = ()  # (named volume, mount point), kept between runs
    # (folder here, path inside) read-only: data a run reads in place (ADR 0112)
    mounts: tuple[tuple[str, str], ...] = ()

    def wrap(self, command: list[str], workdir: Path) -> list[str]:
        exe = find_engine(self.engine) or self.engine
        name = _named(self.engine, workdir)  # so a stop reaches the container itself
        argv = [exe, "run", "--rm", "--name", name, "--label", f"{CONTAINER_LABEL}=1",
                "-v", f"{workdir.resolve()}:{CONTAINER_WORKDIR}"]  # fmt: skip
        for volume, mount in self.caches:
            argv += ["-v", f"{volume}:{mount}"]
        for folder, mount in self.mounts:
            argv += ["-v", f"{folder}:{mount}:ro"]
        argv += ["-w", CONTAINER_WORKDIR]
        if hasattr(os, "getuid"):  # keep output files owned by the user
            # That user has no home directory in the image; some solvers need one.
            argv += ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
        threads = thread_environment()
        for name in (*THREAD_VARIABLES, *SERIAL_BLAS):  # it sees none of Puzzle's environment
            argv += ["-e", f"{name}={threads[name]}"]
        return [*argv, self.image, *command]

    def describe(self) -> str:
        return f"{self.engine}:{self.image}"

    def cancel(self, workdir: Path) -> None:
        """Stop the run's container (ADR 0090, BE-3): stopping `docker run` itself
        leaves it running (on Windows the client forwards no signal)."""
        stop_container(self.engine, workdir)

    def finish(self, workdir: Path, say=None) -> None:
        _forget(workdir)

    def memory(self) -> int | None:
        """The engine's own memory (Docker Desktop's VM has less than the Mac)."""
        return _engine_memory(self.engine)

    def available(self, executable: str) -> bool:
        exe = find_engine(self.engine)
        if exe is None:
            return False
        probe = [exe, "image", "inspect", self.image]
        env = self.environment(probe)
        return subprocess.run(probe, capture_output=True, env=env).returncode == 0

    def environment(self, argv: list[str]) -> dict[str, str] | None:
        """The engine's own folder on PATH: Docker's command calls its helpers
        (credential stores, the desktop bridge) from there."""
        exe = find_engine(self.engine)
        if exe is None or shutil.which(self.engine):
            return None
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(Path(exe).parent), env.get("PATH", "")])
        return env


CONTAINER_LABEL = "puzzle.run"
CONTAINER_NAME = ".puzzle-container"  # in the run folder: the name its container runs under
_RUNNING: dict[str, tuple[str, str]] = {}  # run folder -> (engine, container), this process's
_RUNNING_LOCK = threading.Lock()


def _named(engine: str, workdir: Path) -> str:
    """A new container name for a run in `workdir`, kept in the folder (another Puzzle
    can stop it too) and in this process (stopped when Puzzle exits)."""
    name = f"puzzle-run-{uuid.uuid4().hex[:12]}"
    with contextlib.suppress(OSError):
        (Path(workdir) / CONTAINER_NAME).write_text(name, encoding="utf-8")
    with _RUNNING_LOCK:
        if not _RUNNING:
            atexit.register(stop_all_containers)
        _RUNNING[str(Path(workdir).resolve())] = (engine, name)
    return name


def _forget(workdir: Path) -> None:
    with _RUNNING_LOCK:
        _RUNNING.pop(str(Path(workdir).resolve()), None)
    with contextlib.suppress(OSError):
        (Path(workdir) / CONTAINER_NAME).unlink(missing_ok=True)


def stop_container(engine: str, workdir: Path) -> bool:
    """Kill and remove the container a run in `workdir` started; whether one was named."""
    with _RUNNING_LOCK:
        known = _RUNNING.get(str(Path(workdir).resolve()))
    name = known[1] if known else None
    if name is None:
        try:
            name = (Path(workdir) / CONTAINER_NAME).read_text(encoding="utf-8").strip()
        except OSError:
            return False
    _kill(known[0] if known else engine, name)
    _forget(workdir)
    return True


def _kill(engine: str, name: str) -> None:
    exe = find_engine(engine) or engine
    for argv in ([exe, "kill", name], [exe, "rm", "-f", name]):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(argv, capture_output=True, timeout=60)


def stop_all_containers() -> None:
    """Every container this process started and still runs, stopped: Puzzle is exiting
    (atexit), and a solve's container must not outlive it unseen."""
    with _RUNNING_LOCK:
        running = list(_RUNNING.items())
        _RUNNING.clear()
    for folder, (engine, name) in running:
        _kill(engine, name)
        with contextlib.suppress(OSError):
            (Path(folder) / CONTAINER_NAME).unlink(missing_ok=True)


@cache
def _engine_memory(engine: str) -> int | None:
    exe = find_engine(engine)
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, "info", "--format", "{{.MemTotal}}"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=20,
                             check=True).stdout  # fmt: skip
        return int(out.strip()) or None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


# The remote host a run goes to (ADR 0021): set by run_study around a study's jobs, so
# adapters asking runtime_for (Elmer's MPI check, Code_Aster's memory) see that host.
_REMOTE: contextvars.ContextVar = contextvars.ContextVar("puzzle_remote", default=None)


@contextlib.contextmanager
def on_host(host, resources=None):
    """Runtimes inside are the host's (`host` None: this machine's, as usual)."""
    token = _REMOTE.set((host, resources) if host is not None else None)
    try:
        yield
    finally:
        _REMOTE.reset(token)


def remote_host() -> str | None:
    """The name of the remote host runs go to now (`on_host`), or None for this one."""
    remote = _REMOTE.get()
    if remote is None:
        return None
    return getattr(remote[0], "name", None) or str(remote[0])


def with_mounts(rt: Runtime, mounts: list[tuple[Path, str]]) -> Runtime:
    """`rt` reading `mounts` (folder, path inside) read-only: a container run gets them
    bound in (a warm batch container, started without them, gives way to a run of its
    own); a native run reads the folders in place; a remote host has its own (ADR 0112:
    nuclear data at a configured path there)."""
    if not mounts or not isinstance(rt, ContainerRuntime):
        return rt
    given = tuple((str(Path(f).resolve()), m) for f, m in mounts)
    return ContainerRuntime(image=rt.image, engine=rt.engine, caches=rt.caches,
                            mounts=rt.mounts + given)  # fmt: skip


def runtime_for(solver: str) -> Runtime:
    """How `solver` runs now: on the remote host a run is on, else in its container or
    natively (PUZZLE_RUNTIME, CONTAINER_FIRST); inside a batch (`jobs.warm.batch`), a
    container run is exec'd into the batch's warm container (ADR 0072)."""
    from puzzle.jobs.warm import warm

    return warm(_runtime_for(solver))


def _runtime_for(solver: str) -> Runtime:
    remote = _REMOTE.get()
    if remote is not None:
        from puzzle.jobs.remote import RemoteRuntime, Resources

        host, resources = remote
        return RemoteRuntime(host, solver, resources or Resources())
    key = solver.upper()
    kind = os.environ.get(f"PUZZLE_{key}_RUNTIME") or os.environ.get("PUZZLE_RUNTIME", "auto")
    # A solver's own install (PUZZLE_MOOSE_PATH: the folder holding its programs) is
    # searched before PUZZLE_SOLVER_PATH (ADR 0111).
    search = [os.environ.get(f"PUZZLE_{key}_PATH"), os.environ.get("PUZZLE_SOLVER_PATH")]
    native = NativeRuntime(search_path=os.pathsep.join(s for s in search if s) or None)
    if kind == "native":
        return native
    if kind == "wsl":  # Puzzle's Linux machine (ADR 0068 step 5)
        from puzzle.jobs import machine

        found = machine.runtime(solver)
        if found is None:
            raise SolverNotFound(f"no Linux machine for {solver}: `puzzle machine install "
                                 f"{solver}` makes one")  # fmt: skip
        return found
    image = os.environ.get(f"PUZZLE_{key}_IMAGE") or DEFAULT_IMAGES.get(solver)
    caches = (CONTAINER_CACHES[solver],) if solver in CONTAINER_CACHES else ()
    if kind in ENGINES:
        if image is None:
            raise SolverNotFound(f"no container image known for {solver}")
        return ContainerRuntime(image=image, engine=kind, caches=caches)
    if kind == "auto":
        executable = EXECUTABLES.get(solver)
        containers = [ContainerRuntime(image=image, engine=e, caches=caches) for e in ENGINES]
        if image and solver in CONTAINER_FIRST.get(sys.platform, ()):
            for container in containers:
                if container.available(executable or ""):
                    return container
            if solver in PUBLISHED_IMAGES:  # an engine but no image yet: it pulls it
                for container in containers:
                    if _engine_up(container):
                        return container
            if (vm := _machine(solver)) is not None:  # no engine running: the machine
                return vm
        if executable is None or native.available(executable):
            return native
        for container in containers if image else []:
            if container.available(executable):
                return container
        if image and solver in PUBLISHED_IMAGES:  # no native build, no image yet: pull it
            for container in containers:
                if _engine_up(container):
                    return container
        return _machine(solver) or native
    raise ValueError(f"PUZZLE_RUNTIME must be auto, native, docker, podman or wsl, not '{kind}'")


def _engine_up(container) -> bool:
    """Whether the container engine answers and runs Linux containers (Docker Desktop
    installed but not started doesn't; Docker on Windows in Windows-container mode, as
    on GitHub's Windows machines, answers but can't pull a Linux image)."""
    exe = find_engine(container.engine)
    if exe is None:
        return False
    field = "{{.Host.OS}}" if container.engine == "podman" else "{{.OSType}}"
    probe = [exe, "info", "--format", field]
    try:
        done = subprocess.run(probe, capture_output=True, text=True, errors="replace",
                              env=container.environment(probe), timeout=20)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and done.stdout.strip().lower() == "linux"


def _machine(solver: str):
    """Puzzle's Linux machine for `solver` on Windows, when installed (ADR 0068)."""
    if sys.platform != "win32":
        return None
    from puzzle.jobs import machine

    return machine.runtime(solver)
