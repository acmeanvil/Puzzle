"""Solver images built on this computer (ADR 0111 decision 6: Settings > Solvers' Build
where it applies).

MOOSE, Palace, OpenMC and Cardinal are published (ADR 0114: `jobs.runtime.PUBLISHED_IMAGES`,
pulled by digest, never built here). The other images under `containers/` aren't yet, so
a solve finds one only once it has been built here under the tag `jobs.runtime` looks for
(`DEFAULT_IMAGES`, or `PUZZLE_<SOLVER>_IMAGE`). `folder` finds a solver's recipe in a
source checkout, `hint` says in the Solvers list what to do when the solver is missing,
and `build` runs the engine's own build, its lines handed to `say`. The installed app
ships no `containers/`, so there the hint names the source and the solver's own-install
variable instead.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # a source checkout's root (src/puzzle/..)
# A user's own build, found before any image (`jobs.runtime`, ADR 0111)
OWN_PATH = {"moose": "PUZZLE_MOOSE_PATH", "palace": "PUZZLE_PALACE_PATH"}


class ImageError(RuntimeError):
    pass


def tag(solver: str) -> str | None:
    """The image a solve looks for: the user's `PUZZLE_<SOLVER>_IMAGE`, else the default."""
    from puzzle.jobs.runtime import DEFAULT_IMAGES

    return os.environ.get(f"PUZZLE_{solver.upper()}_IMAGE") or DEFAULT_IMAGES.get(solver)


def folder(solver: str, root: Path = ROOT) -> Path | None:
    """`containers/<solver>` when this is a source checkout holding its Dockerfile; None for
    a published image (pulled, never built) or an installed app."""
    from puzzle.jobs.runtime import PUBLISHED_IMAGES

    if solver in PUBLISHED_IMAGES:
        return None
    here = root / "containers" / solver
    return here if (here / "Dockerfile").is_file() else None


def buildable(root: Path = ROOT) -> list[str]:
    """The solvers whose image can be built here, by name."""
    from puzzle.jobs.runtime import DEFAULT_IMAGES

    return sorted(s for s in DEFAULT_IMAGES if folder(s, root) is not None)


def engine() -> str | None:
    """The first container engine that answers (Podman, then Docker), or None."""
    from puzzle.jobs.runtime import ENGINES, ContainerRuntime, _engine_up

    for name in ENGINES:
        if _engine_up(ContainerRuntime(image="", engine=name)):
            return name
    return None


def hint(solver: str, root: Path = ROOT) -> str:
    """What to do about a missing solver whose image isn't published, or "" for others."""
    image = tag(solver)
    if image is None:
        return ""
    own = OWN_PATH.get(solver)
    own = f", or set {own} to the folder holding your own build's programs" if own else ""
    if folder(solver, root) is not None:
        return (f"Build its image here (Build a solver's image…, or `puzzle solvers --image "
                f"{solver}`; Docker or Podman running){own}")  # fmt: skip
    from puzzle.jobs.runtime import PUBLISHED_IMAGES

    if solver in PUBLISHED_IMAGES:
        return ""
    return (f"Its image {image} isn't published yet: build it from Puzzle's source "
            f"(containers/{solver}){own}")  # fmt: skip


def build(solver: str, say: Callable[[str], None] = print, root: Path = ROOT) -> str:
    """Build `solver`'s image from `containers/<solver>` with the engine that answers,
    tagged as solves look for it. -> the tag. Raises ImageError, saying why."""
    from puzzle.jobs.runtime import ContainerRuntime, find_engine

    where = folder(solver, root)
    if where is None:
        raise ImageError(f"no recipe to build {solver}'s image from here: "
                         f"{hint(solver, root) or 'its image is pulled, not built'}")  # fmt: skip
    name = engine()
    if name is None:
        raise ImageError("no container engine answers: start Docker or Podman")
    image = tag(solver)
    argv = [find_engine(name) or name, "build", "-t", image, str(where)]
    if solver == "cardinal":  # MOOSE's unity builds outgrow memory at 14 jobs (ADR 0112)
        argv[2:2] = ["--build-arg", f"JOBS={os.cpu_count() or 4}"]
    say(f"building {image} from {where} with {name} (this can take a long while)")
    env = ContainerRuntime(image=image, engine=name).environment(argv)
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                          text=True, encoding="utf-8", errors="replace") as process:  # fmt: skip
        last = ""
        for line in process.stdout:
            if line.strip():
                last = line.rstrip()
                say(last)
    if process.returncode != 0:
        raise ImageError(f"{name} build failed ({process.returncode}): {last}")
    say(f"built {image}")
    return image
