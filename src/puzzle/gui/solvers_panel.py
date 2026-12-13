"""The solvers on this computer, on the Settings dialog's Solvers page (ADR 0068
decision 6): each solver and how a solve runs it here (native, in a container, or not
available, with why), and CalculiX with PARDISO built here (ADR 0051), with a button
that builds it now; then the nuclear data libraries (ADR 0112, `nuclear_data_panel`).

Looking the solvers up asks each container engine about its images, so it runs on a
thread; so does a build, which goes on if the dialog closes (`puzzle.solver_builds`
keeps its outcome). The panel polls what the threads leave in `_STATE` rather than
being signalled, so a closed dialog is never called back.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from puzzle.gui.theme import role

HOW = {
    "native": "Native",
    "container": "In a container",
    "missing": "Not available",
    "machine": "In Puzzle's Linux machine",
}
STATE = {
    "built": "Built: solves use it",
    "building": "Being built",
    "failed": "The build failed",
    "ready": "Not built yet: the plain CalculiX (SPOOLES) is used",
    "unavailable": "Not available here",
}
# What the threads leave for the panel: the rows, PARDISO's status, the build's last line.
# "image": the solver whose image is being built (ADR 0111); "image_said": its last line
# stays shown after.
_STATE: dict = {
    "rows": None,
    "pardiso": None,
    "line": "",
    "building": False,
    "looking": False,
    "image": None,
    "image_said": False,
}
_LOCK = threading.Lock()


def start_build() -> bool:
    """Build CalculiX with PARDISO in a process of its own (`solver_builds.start`: it
    goes on when Puzzle closes), unless one is going. -> started"""
    from puzzle import solver_builds

    with _LOCK:
        started = solver_builds.start()
    if started:
        _STATE["building"] = True
    return started


def building() -> bool:
    """Whether the build is going: its state file says so and its process lives."""
    from puzzle import solver_builds

    going = solver_builds.status().state == "building"
    if _STATE["building"] and not going:
        _STATE["rows"] = None  # look again: CalculiX's program changed
    _STATE["building"] = going
    if going:
        _STATE["line"] = solver_builds.last_line() or _STATE["line"]
    return going


class SolversPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        heading = QLabel("Solvers on this computer")
        role(heading, "strong")
        self.list = QFormLayout()
        self.checking = QLabel("Checking…")
        role(self.checking, "muted")
        self.pardiso = QLabel("")
        self.pardiso.setWordWrap(True)
        self.line = QLabel("")
        role(self.line, "muted")
        self.line.setWordWrap(True)
        self.build = QPushButton("Build CalculiX with PARDISO now")
        self.build.setToolTip("Compile CalculiX with Intel MKL's PARDISO on this computer "
                              "(a few minutes, in the background)")  # fmt: skip
        self.build.clicked.connect(self._build)
        self.repair = QPushButton("Repair a solver environment…")
        self.repair.setToolTip("Reinstall one of the installed app's solver environments "
                               "from its package list (downloads its packages again)")  # fmt: skip
        self.repair.clicked.connect(self._repair)
        self.image = QPushButton("Build a solver's image…")
        self.image.setToolTip("Build MOOSE's, Palace's or another solver's image from "
                              "Puzzle's source with Docker or Podman (ADR 0111; can take "
                              "an hour)")  # fmt: skip
        self.image.clicked.connect(lambda: self._build_image())
        self.wsl = QPushButton("Turn on WSL…")
        self.wsl.setToolTip(
            "Puzzle's Linux machine (ADR 0068) runs solvers in WSL 2: turn "
            "it on here, with one Windows prompt (a restart may follow)"
        )
        self.wsl.clicked.connect(self._enable_wsl)
        self.wsl.setVisible(False)  # shown once a look finds WSL off (Windows only)
        self.choose = QPushButton("Choose solvers…")  # ADR 0114
        self.choose.setToolTip("Tick the extended solvers to install (PyNite, OpenCourant, "
                               "MOOSE, Palace, OpenMC, Cardinal) and the nuclear data")  # fmt: skip
        self.choose.clicked.connect(lambda: self._choose())
        self.retry = QPushButton("Retry failed installs")
        self.retry.clicked.connect(lambda: self._retry())
        self.retry.setVisible(False)
        chooser = QHBoxLayout()
        chooser.addWidget(self.choose)
        chooser.addWidget(self.retry)
        chooser.addStretch()
        self.installs: dict[str, str] = {}
        row = QHBoxLayout()
        row.addWidget(self.build)
        row.addWidget(self.repair)
        row.addWidget(self.image)
        row.addWidget(self.wsl)
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(self.checking)
        layout.addLayout(self.list)
        layout.addLayout(chooser)
        layout.addWidget(QLabel("CalculiX with PARDISO:"))
        layout.addWidget(self.pardiso)
        layout.addWidget(self.line)
        layout.addLayout(row)
        from puzzle.gui.nuclear_data_panel import NuclearDataSection

        self.nuclear_data = NuclearDataSection()  # ADR 0112: the libraries transport reads
        layout.addWidget(self.nuclear_data)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._show)
        self.shown_rows = None

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        if _STATE["rows"] is None:
            self._look()
        self.timer.start()
        self._show()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.timer.stop()
        super().hideEvent(event)

    def _look(self) -> None:
        from puzzle import solver_builds

        with _LOCK:
            if _STATE["looking"]:
                return
            _STATE["looking"] = True

        def work() -> None:
            try:
                _STATE["pardiso"] = solver_builds.status()
                _STATE["rows"] = solver_builds.solvers()
                import os

                if os.name == "nt":
                    from puzzle.jobs import machine

                    _STATE["wsl_off"] = not machine.wsl_ready()
            except Exception as exc:  # shown, never raised into Qt
                _STATE["rows"] = []
                _STATE["line"] = f"couldn't list the solvers: {exc}"
            finally:
                _STATE["looking"] = False

        threading.Thread(target=work, name="solvers-look", daemon=True).start()

    def _enable_wsl(self) -> bool:
        """WSL on, through Windows' own elevation prompt (`machine.enable_wsl`)."""
        from puzzle.jobs import machine

        asked = machine.enable_wsl()
        _STATE["line"] = ("Windows is turning WSL on; restart if it asks, then Puzzle can "
                          "make its Linux machine." if asked else
                          "WSL wasn't turned on (the prompt was declined).")  # fmt: skip
        return asked

    def _repair(self, name: str | None = None) -> bool:
        """Pick an environment and reinstall it on a thread (ADR 0068 decision 6)."""
        from puzzle import solver_repair

        why = solver_repair.why_not()
        if why:
            _STATE["line"] = f"Repair: {why}"
            self._show()
            return False
        if name is None:
            from PySide6.QtWidgets import QInputDialog

            names = [e.name for e in solver_repair.environments()]
            name, ok = QInputDialog.getItem(self, "Repair a solver environment",
                                            "Environment", names, 0, False)  # fmt: skip
            if not ok:
                return False

        def work() -> None:
            def say(line: str) -> None:
                _STATE["line"] = line

            try:
                solver_repair.repair(name, say=say)
            except solver_repair.RepairError as exc:
                _STATE["line"] = str(exc)
            _STATE["rows"] = None

        threading.Thread(target=work, name="solver-repair", daemon=True).start()
        _STATE["line"] = f"repairing {name}…"
        self._show()
        return True

    def _build_image(self, solver: str | None = None) -> bool:
        """Pick a solver whose image is built from `containers/` and build it on a thread
        (`puzzle.solver_images`); the list is read again when it ends."""
        from puzzle import solver_images
        from puzzle.adapters import SOLVER_NAMES

        if _STATE["image"]:
            return False
        names = solver_images.buildable()
        if solver is None:
            from PySide6.QtWidgets import QInputDialog

            missing = {r.solver for r in _STATE["rows"] or [] if r.how == "missing"}
            names.sort(key=lambda s: s not in missing)  # the missing ones first
            shown = [SOLVER_NAMES.get(s, s) for s in names]
            picked, ok = QInputDialog.getItem(self, "Build a solver's image", "Solver",
                                              shown, 0, False)  # fmt: skip
            if not ok:
                return False
            solver = names[shown.index(picked)]

        def work() -> None:
            def say(line: str) -> None:
                _STATE["line"] = line

            try:
                solver_images.build(solver, say=say)
            except solver_images.ImageError as exc:
                _STATE["line"] = str(exc)
            _STATE["image"] = None
            _STATE["image_said"] = True
            _STATE["rows"] = None

        _STATE["image"] = solver
        _STATE["image_said"] = False
        _STATE["line"] = f"building the image of {SOLVER_NAMES.get(solver, solver)}…"
        threading.Thread(target=work, name="solver-image", daemon=True).start()
        self._show()
        return True

    def _show_setup(self) -> None:
        """The first-launch set-up of the solver environments (macOS,
        `puzzle.solver_setup`): how far it is, and the list read again as each is ready."""
        from puzzle import solver_setup

        s = solver_setup.status()
        left = tuple(s.left)
        if left != getattr(self, "setup_left", ()):
            self.setup_left = left
            _STATE["rows"] = None  # a solver may be there now
        if s.state == "none":
            return
        names = ", ".join(solver_setup.label(n) for n in s.left)
        words = {"running": f"Setting up after installing: {solver_setup.label(s.current)} now"
                            f"; still to do: {names}" if s.current else
                            f"Setting up after installing; still to do: {names}",
                 "waiting": f"Waiting to be set up: {names}",
                 "failed": f"Could not be set up ({s.detail}); tried again when Puzzle "
                           "next opens"}  # fmt: skip
        self.line.setText(words[s.state])

    def _main_window(self):
        """The window whose forms and toasts Choose solvers… uses (the Settings dialog's
        parent), or None in a panel shown alone."""
        w = self.window()
        while w is not None and not hasattr(w, "ask_form"):
            w = w.parent()
        return w

    def _choose(self):
        """Choose solvers… (ADR 0114); the list is read again after."""
        from puzzle.gui.solver_choice import choose_solvers

        window = self._main_window()
        if window is None:
            return None
        choice = choose_solvers(window)
        _STATE["rows"] = None
        self._show()
        return choice

    def _retry(self) -> None:
        """Failed installs queued again and the background install started."""
        from puzzle import solver_catalog as cat
        from puzzle import solver_install

        failed = [s for s in cat.CATALOG if solver_install.status(s).state == "failed"]
        solver_install.queue(failed)
        solver_install.start()
        _STATE["line"] = "trying again: " + ", ".join(cat.name(s) for s in failed)
        self._show()

    def _install_text(self, solver: str, how: str) -> str | None:
        """What ADR 0114's catalogue says of a row, when it says more than detection."""
        from puzzle import solver_catalog as cat
        from puzzle import solver_install

        if solver not in cat.CATALOG:
            return None
        s = cat.state(solver)
        job = solver_install.status(solver)
        if s.state == "not_chosen":
            size = cat.size_text(solver)
            return "Not installed: not chosen" + (f" ({size})" if size else "")
        if s.state == "installing":
            share = f", {job.fraction:.0%}" if job.fraction else ""
            return f"Being installed{share}: {job.detail}"
        if job.state == "failed" and how == "missing":
            return f"Didn't install: {job.detail}"
        return None

    def _build(self) -> None:
        if start_build():
            _STATE["line"] = "starting the build"
        self._show()

    def _show(self) -> None:
        from puzzle import solver_builds, solver_install
        from puzzle import solver_catalog as cat

        installs = {s: f"{j.state}:{j.fraction}" for s in cat.CATALOG
                    if (j := solver_install.status(s)).state != "none"}  # fmt: skip
        if installs != self.installs:  # an install moved on: read the rows again
            self.installs = installs
            self.shown_rows = None
            if any(v.startswith("installed") for v in installs.values()):
                _STATE["rows"] = None
        self.retry.setVisible(any(v.startswith("failed") for v in installs.values()))
        rows = _STATE["rows"]
        if rows is None and not building():
            self._look()
        if rows is not None and rows is not self.shown_rows:
            self.shown_rows = rows
            while self.list.rowCount():
                self.list.removeRow(0)
            for r in rows:
                text = self._install_text(r.solver, r.how) or (
                    f"{HOW[r.how]}: {r.where}" + (f" ({r.note})" if r.note else "")
                )
                value = QLabel(text)
                value.setWordWrap(True)
                self.list.addRow(r.name, value)
            self.checking.setVisible(False)
        self.wsl.setVisible(bool(_STATE.get("wsl_off")))
        status = solver_builds.status() if not building() else None
        if status is not None:
            _STATE["pardiso"] = status
        state = "building" if building() else (status.state if status else "ready")
        detail = "" if building() or status is None else status.detail
        self.pardiso.setText(STATE[state] + (f": {detail}" if detail and state != "built" else ""))
        line = _STATE["line"]
        self.line.setText(line if building() or state == "failed" or "repair" in line.lower()
                          or "reinstall" in line or _STATE["image"] or _STATE["image_said"]
                          else "")  # fmt: skip
        self.image.setEnabled(not _STATE["image"])
        self._show_setup()
        self.build.setEnabled(state in ("ready", "failed", "built"))
        self.build.setText("Build it again" if state == "built" else
                           "Build CalculiX with PARDISO now")  # fmt: skip
