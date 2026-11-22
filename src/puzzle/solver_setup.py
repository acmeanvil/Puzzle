"""The solver environments set up on first launch (ADR 0068 decision 10, macOS).

macOS's Installer stops any package script after 600 s, and linking the base and nine
solver environments in one script took longer than that on an Intel Mac (2026-11-21:
killed in the fifth environment, the install failed and its folder blocked the next
try). So the macOS package links only the base: a script of ours run before
constructor's (`scripts/make_installer.py` `DEFER`) renames `<prefix>/pkgs/envs`, where
constructor's script looks for the environments to link, to `pkgs/envs-later`, and the
package cache is kept. Each environment's folder is there with its package list
(`conda-meta/initial-state.explicit.txt`) and every package unpacked in `pkgs`.

Puzzle then links them itself: `run` installs each environment waiting, offline, with
the app's own conda and the settings constructor's script uses, one after another, the
most used first; an environment done is taken off the list, and when none is left the
package cache is removed, as the installer does elsewhere. `start` does that in a
process of its own, so closing Puzzle doesn't stop it, and the window says so
(`MainWindow._set_up_solvers`). Until an environment is done `jobs.runtime.environment`
doesn't see it, so its solver reads as not there yet rather than broken.

Windows and Linux installers link everything while installing; nothing waits there.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

LATER = Path("pkgs") / "envs-later"
LIST = Path("conda-meta") / "initial-state.explicit.txt"
# The order they are linked in: what a first solve needs, then the rest.
ORDER = ("calculix", "netgen", "pynite", "fenicsx", "code-aster", "mmg", "scripts",
         "runner", "calculix-pardiso")  # fmt: skip
LABELS = {"calculix": "CalculiX", "netgen": "the Netgen mesher", "pynite": "PyNite",
          "fenicsx": "FEniCSx", "code-aster": "Code_Aster", "mmg": "MMG mesh adaptation",
          "scripts": "script operators", "runner": "the job runner's schedulers",
          "calculix-pardiso": "the tools that build CalculiX with PARDISO"}  # fmt: skip
STARTED = ("Setting up the solvers in the background (once, after installing): each can "
           "be used as soon as it is ready")  # fmt: skip
STALE_S = 2 * 3600  # a setup marked running for longer than this has died
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Variables of the user's that must not reach conda here (constructor unsets them too).
UNSET = ("CONDARC", "MAMBARC", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
         "DYLD_INSERT_LIBRARIES", "DYLD_FRAMEWORK_PATH")  # fmt: skip


@dataclass
class Status:
    """`state`: none (nothing waits: every environment is linked, or this isn't an
    install that defers them), waiting, running, failed (some couldn't be linked;
    tried again when Puzzle next opens). `left` are the environments still waiting,
    `current` the one being linked, `errors` each failure by environment."""

    state: str
    detail: str = ""
    left: list[str] = field(default_factory=list)
    current: str = ""
    errors: dict[str, str] = field(default_factory=dict)


def label(name: str) -> str:
    return LABELS.get(name, name)


def _prefix() -> Path:
    return Path(sys.prefix)


def waiting(prefix: Path | None = None) -> list[str]:
    """The environments not linked yet, in the order they will be."""
    folder = (prefix or _prefix()) / LATER
    try:
        names = [p.name for p in folder.iterdir() if p.is_dir()]
    except OSError:
        return []
    return sorted(names, key=lambda n: (ORDER.index(n) if n in ORDER else len(ORDER), n))


def is_waiting(name: str, prefix: Path | None = None) -> bool:
    return ((prefix or _prefix()) / LATER / name).is_dir()


def _state_file(prefix: Path) -> Path:
    return prefix / LATER / "setup.json"


def _read_state(prefix: Path) -> dict:
    try:
        return json.loads(_state_file(prefix).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(prefix: Path, **values) -> None:
    path = _state_file(prefix)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(values, indent=1), encoding="utf-8")
    tmp.replace(path)


def _running(state: dict) -> bool:
    from puzzle.jobs.pending import alive

    if state.get("state") != "running" or time.time() - state.get("started", 0) >= STALE_S:
        return False
    pid = state.get("pid")
    return alive(int(pid)) if pid else True


def status(prefix: Path | None = None) -> Status:
    base = prefix or _prefix()
    left = waiting(base)
    if not left:
        return Status("none")
    state = _read_state(base)
    errors = {k: v for k, v in (state.get("errors") or {}).items() if k in left}
    if _running(state):
        current = state.get("current", "")
        return Status("running", f"setting up {current or 'the solvers'}", left, current, errors)
    if errors:
        words = "; ".join(f"{name}: {why}" for name, why in errors.items())
        return Status("failed", words, left, "", errors)
    return Status("waiting", f"{len(left)} solver environments to set up", left)


def last_line(prefix: Path | None = None) -> str:
    """The detached setup's latest progress line (`start`)."""
    try:
        text = ((prefix or _prefix()) / LATER / "progress.txt").read_text(encoding="utf-8")
    except OSError:
        return ""
    lines = text.splitlines()
    return lines[-1] if lines else ""


class SetupError(RuntimeError):
    pass


def _environment(base: Path, channels: str) -> dict[str, str]:
    """What constructor's own script gives conda for an environment."""
    env = {k: v for k, v in os.environ.items() if k not in UNSET}
    env.update({
        "CONDA_PROTECT_FROZEN_ENVS": "0",
        "CONDA_ROOT_PREFIX": str(base),
        "CONDA_REGISTER_ENVS": "false",
        "CONDA_SAFETY_CHECKS": "disabled",
        "CONDA_EXTRA_SAFETY_CHECKS": "no",
        "CONDA_PKGS_DIRS": str(base / "pkgs"),
    })  # fmt: skip
    if channels:
        env["CONDA_CHANNELS"] = channels
    return env


def conda(base: Path) -> Path | None:
    """The conda constructor's own script links with: the standalone one it leaves as
    `<prefix>/_conda`, which takes `--no-rc`. The base environment's `bin/conda` does
    not (the first build's set-up failed on it), so it is only the fallback."""
    from puzzle.solver_repair import conda as find_conda

    alone = base / ("_conda.exe" if os.name == "nt" else "_conda")
    return alone if alone.is_file() else find_conda(base)


def command(base: Path, name: str, conda: Path) -> list[str]:
    env = base / "envs" / name
    argv = [str(conda), "install", "--offline", "--file", str(env / LIST), "-yp", str(env),
            "--no-shortcuts"]  # fmt: skip
    return argv + (["--no-rc"] if conda.name.startswith("_conda") else [])


def install(name: str, say=print, prefix: Path | None = None) -> Path:
    """Link environment `name` from the packages the installer left; it is off the
    waiting list only once conda has finished."""
    base = prefix or _prefix()
    marker, env = base / LATER / name, base / "envs" / name
    exe = conda(base)
    if exe is None:
        raise SetupError("the installed app's conda isn't there")
    if not (env / LIST).is_file():
        raise SetupError(f"{name} has no package list ({env / LIST})")
    try:
        channels = (marker / "channels.txt").read_text(encoding="utf-8").strip()
    except OSError:
        channels = ""
    history = env / "conda-meta" / "history"
    kept = history.read_bytes() if history.is_file() else None  # conda rewrites it
    say(f"setting up {name}")
    try:
        done = subprocess.run(command(base, name, exe), env=_environment(base, channels),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=3600, stdin=subprocess.DEVNULL)  # fmt: skip
        error = " | ".join((done.stderr or done.stdout).strip().splitlines()[-3:])
        ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        error, ok = str(exc), False
    if kept is not None:
        history.write_bytes(kept)
    if not ok:
        raise SetupError(error or "conda failed")
    shutil.rmtree(marker, ignore_errors=True)
    say(f"{name} is set up")
    return env


def _clear_cache(base: Path) -> None:
    """With nothing left to link, the package cache goes (the installer's own last step
    on the other systems): about as much again as the app on disk."""
    if not waiting(base):
        shutil.rmtree(base / "pkgs", ignore_errors=True)


def run(say=print, prefix: Path | None = None) -> Status:
    """Link every environment waiting; one that fails is left waiting and the rest go
    on. A setup already running elsewhere is left to it."""
    base = prefix or _prefix()
    if status(base).state == "running":
        return status(base)
    errors: dict[str, str] = {}
    started = time.time()
    for name in waiting(base):
        _write_state(base, state="running", pid=os.getpid(), started=started, current=name,
                     errors=errors)  # fmt: skip
        try:
            install(name, say, base)
        except SetupError as exc:
            errors[name] = str(exc)
            say(f"{name} could not be set up: {exc}")
    if waiting(base):
        _write_state(base, state="failed", finished=time.time(), errors=errors)
    else:
        say("every solver environment is set up")
        _clear_cache(base)
    return status(base)


def start(prefix: Path | None = None) -> bool:
    """`run` in a process of its own, detached (as `solver_builds.start`); its lines go
    to `progress.txt`. -> started (False with nothing waiting or one running)."""
    base = prefix or _prefix()
    if status(base).state not in ("waiting", "failed"):
        return False
    python = Path(sys.executable)
    flags: dict = {}
    if os.name == "nt":
        flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | NO_WINDOW
    else:
        flags["start_new_session"] = True
    # marked running before the process is, so a second window doesn't start another
    _write_state(base, state="running", started=time.time(), current="", errors={})
    with open(base / LATER / "progress.txt", "w", encoding="utf-8") as out:
        subprocess.Popen([str(python), "-m", "puzzle.solver_setup", "--takeover"], stdout=out,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         cwd=str(base), **flags)  # fmt: skip
    return True


def as_dict(s: Status) -> dict:
    return asdict(s)


if __name__ == "__main__":  # python -m puzzle.solver_setup (`start`)
    if "--takeover" in sys.argv and waiting():  # `start` marked it running, with no pid
        _write_state(_prefix(), state="waiting")
    result = run(say=lambda line: print(line, flush=True))
    print(result.state, "-", result.detail)
    sys.exit(0 if result.state == "none" else 1)
