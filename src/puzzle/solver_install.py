"""Solvers fetched in the background after installing (ADR 0114 decision 3).

The installer ships the core's conda environments. What it can't hold is fetched here,
in a process of its own (so closing Puzzle doesn't stop it), one solver at a time:

- core solvers with no native build on this system (Elmer, Code_Saturne, OpenFOAM;
  Code_Aster on macOS), without asking;
- the extended solvers the user chose (`solver_catalog`), in the catalogue's order;
- the nuclear data chosen with OpenMC or Cardinal (decision 4).

How each comes:

- **a conda environment** (PyNite) from the explicit list the installer carries,
  `<prefix>/solver-lists/<env>.txt`, created by the app's conda under a temporary name
  and renamed when complete;
- **an image** pulled by digest with Docker or Podman when one answers; on Windows with
  neither, read from its registry into a root file system (`jobs.registry`) and imported
  as Puzzle's WSL distribution for it (`jobs.machine`);
- **OpenCourant** by its image, else its release (`adapters.opencourant.native.fetch`).

Each solver's state is a file in `<user data dir>/solver-install/<solver>.json`
(queued, installing with a fraction, installed, failed with the reason), read by
`solver_catalog.state` and the Solvers page; its lines go to `progress.txt`. A failure
leaves that solver failed and the rest go on; Retry (`queue` again) tries it once more.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STALE_S = 6 * 3600  # an install marked running longer than this has died
LISTS = "solver-lists"  # the installer's explicit package lists, in the prefix
PENDING = ("queued", "installing")


@dataclass(frozen=True)
class Job:
    solver: str
    state: str  # none, queued, installing, installed, failed
    detail: str = ""
    fraction: float | None = None


def _dir() -> Path:
    from puzzle.materials import user_data_dir

    return user_data_dir() / "solver-install"


def _file(solver: str) -> Path:
    return _dir() / f"{solver}.json"


def _write(solver: str, **values) -> None:
    from puzzle.project.atomic import write_text

    _dir().mkdir(parents=True, exist_ok=True)
    write_text(_file(solver), json.dumps({"solver": solver, "at": time.time(), **values}),
               durable=False)  # fmt: skip


def _read(solver: str) -> dict:
    try:
        return json.loads(_file(solver).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _alive(pid) -> bool:
    from puzzle.jobs.pending import alive

    return bool(pid) and alive(int(pid))


def status(solver: str) -> Job:
    raw = _read(solver)
    state = raw.get("state", "none")
    if state == "installing" and (time.time() - raw.get("at", 0) > STALE_S
                                  or not _alive(raw.get("pid"))):  # fmt: skip
        state = "failed"
        raw["detail"] = "the install stopped (Puzzle's background process ended)"
    return Job(solver, state, raw.get("detail", ""), raw.get("fraction"))


def running() -> bool:
    try:
        raw = json.loads((_dir() / "runner.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return _alive(raw.get("pid"))


def last_line() -> str:
    try:
        lines = (_dir() / "progress.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    return lines[-1] if lines else ""


# --- what to fetch --------------------------------------------------------------------


def present(solver: str) -> bool:
    """Whether a solve would find `solver` here now (the Solvers page's detection)."""
    from puzzle.solver_builds import solvers

    return any(r.solver == solver and r.how != "missing" for r in solvers())


def plan(detect=present) -> list[str]:
    """The solvers to fetch now: the core's images not here, then the chosen extended
    ones not here, each once (a failed one waits for Retry)."""
    from puzzle import solver_catalog as cat

    choice = cat.load()
    wanted = [s for s in cat.CORE if cat.CATALOG[s].how != "env"]
    wanted += [s for s in cat.EXTENDED if s in choice.chosen]
    out = []
    for s in wanted:
        if status(s).state == "failed":
            continue
        if detect(s):  # here already (an image built or pulled before, say)
            if _read(s).get("state") not in (None, "installed"):
                _write(s, state="installed", detail="found here")
            continue
        out.append(s)
    return out


def data_plan() -> list[str]:
    """Nuclear data libraries chosen and not installed, each with its chain."""
    from puzzle import solver_catalog as cat
    from puzzle.nuclear_data import store

    choice = cat.load()
    if not any(s in choice.chosen and cat.CATALOG[s].data for s in cat.EXTENDED):
        return []
    libs = []
    for lib, _label, _default, chains in cat.NUCLEAR_DATA:
        if lib in choice.data:
            libs += [lib, *chains]
    return [lib for lib in libs if store.get(lib) is None]


def queue(solvers: list[str]) -> None:
    """Mark `solvers` to fetch (Retry, or a new choice); `start` fetches them."""
    for s in solvers:
        _write(s, state="queued", detail="")


# --- fetching -------------------------------------------------------------------------


class InstallError(RuntimeError):
    pass


def _engine() -> str | None:
    """Docker or Podman, when one answers."""
    from puzzle.jobs.runtime import ENGINES, ContainerRuntime, _engine_up

    for e in ENGINES:
        if _engine_up(ContainerRuntime(image="", engine=e)):
            return e
    return None


def _say_to(solver: str, say):
    def line(text: str) -> None:
        say(f"{solver}: {text}")
        _write(solver, state="installing", detail=text, pid=os.getpid(),
               fraction=_read(solver).get("fraction"))  # fmt: skip

    return line


def install_env(env: str, say, prefix: Path | None = None) -> Path:
    """A conda environment from the installer's explicit list, made under a temporary
    name and renamed when complete."""
    from puzzle.solver_setup import _environment, conda

    base = prefix or Path(sys.prefix)
    listed = base / LISTS / f"{env}.txt"
    if not listed.is_file():
        raise InstallError(f"no package list for {env} ({listed}): in a checkout, "
                           f"`pixi install -e {env}`")  # fmt: skip
    exe = conda(base)
    if exe is None:
        raise InstallError("the installed app's conda isn't there")
    final, part = base / "envs" / env, base / "envs" / f"{env}.part"
    shutil.rmtree(part, ignore_errors=True)
    argv = [str(exe), "create", "--file", str(listed), "-yp", str(part), "--no-shortcuts"]
    if exe.name.startswith("_conda"):
        argv.append("--no-rc")
    say(f"downloading and installing its packages ({listed.name})")
    done = subprocess.run(argv, env=_environment(base, ""), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=7200,
                          stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)  # fmt: skip
    if done.returncode != 0:
        shutil.rmtree(part, ignore_errors=True)
        tail = " | ".join((done.stderr or done.stdout).strip().splitlines()[-3:])
        raise InstallError(tail or "conda failed")
    shutil.rmtree(final, ignore_errors=True)
    part.rename(final)
    return final


def install_image(solver: str, say, fraction=None) -> str:
    """The solver's image by digest: pulled by the engine, else (Windows) read from the
    registry into Puzzle's WSL distribution for it."""
    from puzzle.jobs.runtime import DEFAULT_IMAGES, find_engine

    image = DEFAULT_IMAGES.get(solver)
    if image is None:
        raise InstallError(f"no image known for {solver}")
    engine = _engine()
    if engine is not None:
        say(f"pulling {image} with {engine}")
        done = subprocess.run([find_engine(engine) or engine, "pull", image],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=6 * 3600,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)  # fmt: skip
        if done.returncode != 0:
            tail = (done.stderr or done.stdout).strip().splitlines()[-2:]
            raise InstallError(" | ".join(tail) or f"{engine} pull failed")
        return f"{engine} image {image}"
    if sys.platform != "win32":
        raise InstallError("it runs in a container: install Docker or Podman, then Retry")
    from puzzle.jobs import machine, registry

    if machine.wsl() is None or not machine.wsl_ready():
        raise InstallError("it runs in Puzzle's Linux machine, which needs WSL: turn it on "
                           "in Settings > Solvers (Turn on WSL…), then Retry")  # fmt: skip
    work = _dir() / "work" / solver
    try:
        rootfs, config = registry.pull_rootfs(image, work, say=say, fraction=fraction)
        if machine.distro_for(solver) in machine.distros():
            machine.remove(solver)
        say("importing it into WSL")
        machine.install_from_tarball(solver, rootfs, config["entrypoint"], config["env"],
                                     config["workdir"], image)  # fmt: skip
    except registry.RegistryError as exc:
        raise InstallError(str(exc)) from None
    except machine.MachineError as exc:
        raise InstallError(str(exc)) from None
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return f"WSL distribution {machine.distro_for(solver)}"


def install(solver: str, say=print) -> str:
    """Fetch one solver; returns where it now is. Raises InstallError in words."""
    from puzzle import solver_catalog as cat

    entry = cat.CATALOG[solver]
    line = _say_to(solver, say)

    def fraction(f: float) -> None:
        raw = _read(solver)
        raw.update(fraction=round(f, 3))
        _write(solver, **{k: v for k, v in raw.items() if k not in ("solver", "at")})

    _write(solver, state="installing", detail="starting", pid=os.getpid(), fraction=0.0)
    if entry.how == "env":
        return str(install_env(entry.env, line))
    if entry.how == "image_or_release" and _engine() is None:
        from puzzle.adapters.opencourant import native

        if native.platform_key() is None:
            raise InstallError("no release for this system: install Docker or Podman")
        return str(native.fetch(say=line))
    return install_image(solver, line, fraction)


def run(say=print) -> dict[str, str]:
    """Fetch everything `plan` and `data_plan` name; -> {solver or library: outcome}."""
    from puzzle.project.atomic import write_text

    _dir().mkdir(parents=True, exist_ok=True)
    write_text(_dir() / "runner.json", json.dumps({"pid": os.getpid(), "at": time.time()}),
               durable=False)  # fmt: skip
    out: dict[str, str] = {}
    for solver in plan():
        try:
            where = install(solver, say)
        except Exception as exc:  # each its own: the rest go on
            _write(solver, state="failed", detail=str(exc))
            say(f"{solver}: failed: {exc}")
            out[solver] = f"failed: {exc}"
            continue
        _write(solver, state="installed", detail=where)
        say(f"{solver}: installed ({where})")
        out[solver] = "installed"
    for lib in data_plan():
        from puzzle.nuclear_data import installer

        say(f"nuclear data {lib}: installing")
        try:
            installer.install(lib, say=lambda text, lib=lib: say(f"{lib}: {text}"))
            out[lib] = "installed"
        except Exception as exc:
            say(f"nuclear data {lib}: failed: {exc}")
            out[lib] = f"failed: {exc}"
    (_dir() / "runner.json").unlink(missing_ok=True)
    return out


def remove(solver: str, say=print) -> None:
    """Take an extended solver away: its environment, image or WSL distribution."""
    from puzzle import solver_catalog as cat
    from puzzle.jobs.runtime import DEFAULT_IMAGES, find_engine

    entry = cat.CATALOG[solver]
    if entry.how == "env":
        env = Path(sys.prefix) / "envs" / (entry.env or solver)
        if env.is_dir() and cat.installed_app():
            shutil.rmtree(env)
            say(f"removed {env}")
    else:
        image = DEFAULT_IMAGES.get(solver)
        for engine in ("docker", "podman"):
            exe = find_engine(engine)
            if exe and image:
                subprocess.run([exe, "image", "rm", image], capture_output=True,
                               timeout=300, creationflags=NO_WINDOW)  # fmt: skip
        if sys.platform == "win32":
            from puzzle.jobs import machine

            if machine.wsl() is not None and machine.distro_for(solver) in machine.distros():
                machine.remove(solver)
                say(f"removed {machine.distro_for(solver)}")
    _file(solver).unlink(missing_ok=True)


def start() -> bool:
    """Fetch in a process of its own, detached; -> started (False when one runs, or
    there is nothing to do as far as the choice and the states say)."""
    if running():
        return False
    work = _dir()
    work.mkdir(parents=True, exist_ok=True)
    python = Path(sys.executable)
    if os.name == "nt" and python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    flags: dict = {}
    if os.name == "nt":
        flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | NO_WINDOW
    else:
        flags["start_new_session"] = True
    with open(work / "progress.txt", "w", encoding="utf-8") as out:
        subprocess.Popen([str(python), "-m", "puzzle.solver_install"], stdout=out,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         cwd=str(work), **flags)  # fmt: skip
    return True


if __name__ == "__main__":  # python -m puzzle.solver_install (`start`)
    outcome = run(say=lambda line: print(line, flush=True))
    sys.exit(0 if all(v == "installed" for v in outcome.values()) else 1)
