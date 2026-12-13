"""Which solvers this install has, and which the user chose (ADR 0114).

The six original solvers are the core, always installed. The six extended ones (PyNite,
OpenCourant, MOOSE, Palace, OpenMC, Cardinal) are chosen one by one or as a group: in the
Windows installer's page, a first-launch dialog, Settings > Solvers or `puzzle solvers
--choose`. The choice lives in `<user data dir>/solvers.json`, never in a project.

`state(solver)` is cheap: it reads the choice and the background install's state
(`puzzle.solver_install`), never a container engine. It is what problems, forms, the
Advisor, the run refusal and the agent read. `rows(detect=True)` adds the Solvers page's
detection (how a solve would run it here now) for MCP `solvers_list` and the CLI.

A source checkout (pixi) has no installer and no choice: every solver counts as chosen,
and only detection says what is missing. An installed app is told by constructor's
`.installer.info` beside Puzzle's Python, or `PUZZLE_INSTALLED_APP=1` (tests)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

CORE = ("calculix", "elmer", "code_aster", "fenicsx", "code_saturne", "openfoam")
EXTENDED = ("pynite", "opencourant", "moose", "palace", "openmc", "cardinal")
STATES = ("installed", "installing", "not_chosen", "missing")
CHOICE_FILE = "solver-choice.json"  # what the installer's page writes into the prefix


@dataclass(frozen=True)
class Entry:
    solver: str
    group: str  # core or extended
    adds: str  # what it brings, in words
    how: str  # env (a conda environment), image (by digest), image_or_release
    size_gb: float | None  # download or disk, measured (None: not measured)
    env: str | None = None  # the conda environment's name, for `how` env
    needs: tuple[str, ...] = ()  # other solvers it needs to run
    data: str | None = None  # external data it can use: "nuclear"


# Sizes: images as `docker images` gives them (uncompressed, 2026-12-12, this machine);
# PyNite's environment as pixi's on disk. Core environments ship inside the installer.
CATALOG: dict[str, Entry] = {e.solver: e for e in (
    Entry("calculix", "core", "Structure and heat: static, modal, buckling, dynamics, "
          "contact, bolts, welds", "env", None, env="calculix"),
    Entry("elmer", "core", "Structure, heat, electrostatics, currents and magnetics",
          "image", 0.59),
    Entry("code_aster", "core", "Structure and heat, contact with friction, cracks",
          "env", 1.54, env="code-aster"),
    Entry("fenicsx", "core", "Structure, heat, fields, finite strain and custom equations",
          "env", 5.11, env="fenicsx"),
    Entry("code_saturne", "core", "Fluid flow and heat in it (laminar and RANS)", "image",
          0.76),
    Entry("openfoam", "core", "Fluid flow and heat in it (laminar and RANS)", "image", 0.99),
    Entry("pynite", "extended", "Frames of beams and columns: combinations, P-Delta, "
          "member checks, seismic", "env", 1.0, env="pynite"),
    Entry("opencourant", "extended", "Explicit dynamics: impact, crash, waves",
          "image_or_release", None),
    Entry("moose", "extended", "Physics solved together (thermal stress, Joule heating, "
          "fluid-structure), porous flow, phase field, level set", "image", 8.05),
    Entry("palace", "extended", "Electromagnetic waves: eigenmodes, S-parameters, "
          "capacitance and inductance", "image", 1.09),
    Entry("openmc", "extended", "Radiation transport: nuclear heating, flux, damage, "
          "tritium, activation and shutdown dose", "image", 8.42, data="nuclear"),
    Entry("cardinal", "extended", "Radiation transport with heat and structure solved "
          "together (temperature fed back)", "image", 14.6, needs=("openmc",),
          data="nuclear"),
)}  # fmt: skip

# Nuclear data offered with OpenMC and Cardinal (decision 4): those a script can fetch,
# with their chains; FENDL-3.2c and IRDFF-II only by hand (the IAEA turns scripts away).
NUCLEAR_DATA = (
    ("endf-b-vii.1", "ENDF/B-VII.1, for fission (1.7 GB)", True, ("chain-endf-b7.1-pwr",)),
    ("endf-b-viii.0", "ENDF/B-VIII.0 (3.4 GB)", False, ("chain-endf-b8.0-pwr",)),
)
BY_HAND = ("fendl-3.2c", "irdff-ii")


def name(solver: str) -> str:
    from puzzle.adapters import SOLVER_NAMES

    return SOLVER_NAMES.get(solver, solver)


def size_text(solver: str) -> str:
    gb = CATALOG[solver].size_gb if solver in CATALOG else None
    return "" if gb is None else f"{gb:.1f} GB" if gb >= 1 else f"{gb * 1000:.0f} MB"


# --- the choice ---------------------------------------------------------------------


def installed_app() -> bool:
    """Whether this Puzzle came from the installer (constructor leaves .installer.info)."""
    flag = os.environ.get("PUZZLE_INSTALLED_APP")
    if flag is not None:
        return flag not in ("", "0")
    return (Path(sys.prefix) / ".installer.info").is_file()


def _file() -> Path:
    from puzzle.materials import user_data_dir

    return user_data_dir() / "solvers.json"


@dataclass
class Choice:
    chosen: list[str] = field(default_factory=list)  # extended solvers chosen
    data: list[str] = field(default_factory=list)  # nuclear data libraries chosen
    asked: bool = False  # the choice was made (installer page, dialog or command)
    declined_data: bool = False  # asked about nuclear data and said no

    def to_dict(self) -> dict:
        return asdict(self)


def load() -> Choice:
    """The user's choice; on an installed app's first launch, the installer's page's
    (`<prefix>/solver-choice.json`), read once into it."""
    path = _file()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return Choice(**{k: raw[k] for k in Choice.__dataclass_fields__ if k in raw})
        except (OSError, ValueError, TypeError):
            return Choice()
    page = Path(sys.prefix) / CHOICE_FILE
    if installed_app() and page.is_file():
        try:
            return save(from_page(json.loads(page.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            pass
    return Choice()


def from_page(raw: dict) -> Choice:
    """The installer page's file: `{"solvers": "pynite,moose" | "all" | "", "data": 0|1}`."""
    text = str(raw.get("solvers", "")).strip().lower()
    chosen = list(EXTENDED) if text == "all" else [s.strip() for s in text.split(",")
                                                    if s.strip() in EXTENDED]  # fmt: skip
    chosen = with_needs(chosen)
    data = ([lib for lib, _label, default, _chains in NUCLEAR_DATA if default]
            if str(raw.get("data", "0")) == "1" and any(CATALOG[s].data for s in chosen)
            else [])  # fmt: skip
    return Choice(chosen=chosen, data=data, asked=True,
                  declined_data=str(raw.get("data", "0")) != "1")  # fmt: skip


def with_needs(chosen: list[str]) -> list[str]:
    """`chosen` with what each needs (Cardinal brings OpenMC), in the catalogue's order."""
    wanted = set(chosen)
    for s in list(wanted):
        wanted |= set(CATALOG[s].needs)
    return [s for s in EXTENDED if s in wanted]


def save(choice: Choice) -> Choice:
    from puzzle.project.atomic import write_text

    choice.chosen = with_needs([s for s in choice.chosen if s in EXTENDED])
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, json.dumps(choice.to_dict(), indent=2))
    return choice


def chosen(solver: str) -> bool:
    """Core solvers always; extended ones when chosen; everything in a checkout."""
    if solver not in EXTENDED or not installed_app():
        return True
    return solver in load().chosen


# --- states -------------------------------------------------------------------------


@dataclass(frozen=True)
class State:
    solver: str
    state: str  # one of STATES
    reason: str = ""

    @property
    def ready(self) -> bool:
        return self.state == "installed"


def state(solver: str) -> State:
    """Without detection: not chosen, being installed, failed (missing, with the
    install's reason), else installed as far as the choice and the install know."""
    if not chosen(solver):
        size = size_text(solver)
        return State(
            solver,
            "not_chosen",
            f"{name(solver)} isn't installed: choose it in "
            "Settings > Solvers > Choose solvers…" + (f" ({size})" if size else ""),
        )
    if installed_app():
        from puzzle import solver_install

        job = solver_install.status(solver)
        if job.state in ("queued", "installing"):
            return State(solver, "installing", f"{name(solver)} is being installed"
                         + (f" ({job.detail})" if job.detail else ""))  # fmt: skip
        if job.state == "failed":
            return State(solver, "missing", f"{name(solver)} didn't install: {job.detail}. "
                         "Retry it in Settings > Solvers")  # fmt: skip
    return State(solver, "installed")


def refusal(solver: str) -> State | None:
    """The state a run is refused for (an installed app's, not chosen or not there yet),
    else None. A checkout refuses nothing here: detection says it at the run."""
    s = state(solver)
    return None if s.ready else s


def warnings(project) -> list:
    """A problem per study whose solver isn't installed here (warnings beside the
    project's own problems: they describe this machine, not the model)."""
    from puzzle.errors import Problem
    from puzzle.model.schema import Study

    out = []
    for study in project.of_type(Study):
        s = refusal(study.solver)
        if s is not None:
            out.append(Problem("solver_not_installed", study.name,
                               f"study '{study.name}': {s.reason}",
                               {"solver": study.solver, "state": s.state}))  # fmt: skip
    return out


def ready_first(solvers: list[str]) -> list[str]:
    """`solvers` in their order, those installed here first: Automatic never picks one
    that isn't installed while one that is would do."""
    ready = {s: state(s).ready for s in solvers}
    return [s for s in solvers if ready[s]] + [s for s in solvers if not ready[s]]


def physics_note(kind: str) -> tuple[str, list[str]] | None:
    """When no installed solver runs physics `kind` but a chosen-away one would (porous
    flow on MOOSE alone, say): (what to tell the user, those solvers); else None."""
    from puzzle.adapters import available_adapters

    runs = [s for s, a in sorted(available_adapters().items()) if a.capabilities.physics.get(kind)]
    if not runs or any(state(s).ready for s in runs):
        return None
    from puzzle.labels import label as kind_label

    names = ", ".join(name(s) for s in runs)
    return (f"{kind_label(kind)} is solved by {names}, which isn't installed here: "
            "choose it in Settings > Solvers > Choose solvers…", runs)  # fmt: skip


def label(solver: str) -> str:
    """A solver's name for a dropdown: "MOOSE (not installed)" when it isn't."""
    s = state(solver)
    return name(solver) + ("" if s.ready else " (not installed)" if s.state != "installing"
                           else " (installing)")  # fmt: skip


def rows(detect: bool = True) -> list[dict]:
    """Every catalogued solver: group, what it adds, size, state and reason; with
    `detect`, how a solve would run it here now (the Solvers page's rows)."""
    found = {}
    if detect:
        from puzzle.solver_builds import solvers

        found = {r.solver: r for r in solvers()}
    out = []
    for e in CATALOG.values():
        s = state(e.solver)
        row = {"solver": e.solver, "name": name(e.solver), "group": e.group, "adds": e.adds,
               "size": size_text(e.solver), "state": s.state, "reason": s.reason,
               "needs": list(e.needs), "data": e.data}  # fmt: skip
        r = found.get(e.solver)
        if r is not None:
            row["runs"] = {"how": r.how, "where": r.where, "note": r.note}
            if s.ready and r.how == "missing":
                row["state"], row["reason"] = "missing", r.where
        out.append(row)
    return out
