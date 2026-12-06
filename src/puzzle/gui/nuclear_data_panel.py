"""Nuclear data on the Settings dialog's Solvers page (ADR 0112 decision 2): each library,
installed (size, entries, where) or how to install it, with Install… and Remove….

The IAEA's libraries come only as files the user downloads in a browser: Install… shows
their terms, opens the page and asks for the files. Installs (downloads, NJOY's hours) run
on a thread that goes on if the dialog closes; the section polls what it leaves in
`_STATE`, as the solvers list does, so a closed dialog is never called back.
"""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from puzzle.gui.theme import role

# What the install thread leaves: its last line, whether it runs, and a change count the
# section compares to know when to read the libraries again.
_STATE: dict = {"line": "", "busy": False, "changed": 0}


def describe(entry) -> str:
    """An installed library in words."""
    counts = ", ".join(f"{n} {k}" for k, n in entry.counts.items())
    extra = f", {len(entry.nuclides)} nuclides" if entry.nuclides else ""
    where = f" (registered: {entry.path})" if entry.external else ""
    return f"{entry.bytes / 1e9:.2f} GB, {counts}{extra}{where}"


def how_to_install(lib) -> str:
    return {
        "download": "not installed: downloads by itself",
        "files": f"not installed: download its files from {lib.page}",
        "per_nuclide": "not installed: added a nuclide at a time",
    }[lib.source]


def start(work, label: str) -> bool:
    """Run `work(say)` on a thread unless one runs; its lines go to the section."""
    if _STATE["busy"]:
        return False
    _STATE["busy"] = True
    _STATE["line"] = label

    def run() -> None:
        from puzzle.nuclear_data import NuclearDataError

        def say(line: str) -> None:
            _STATE["line"] = line

        try:
            entry = work(say)
            if entry is not None:
                _STATE["line"] = f"{entry.id} installed: {describe(entry)}"
        except NuclearDataError as exc:
            _STATE["line"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - shown, never raised into Qt
            _STATE["line"] = f"failed: {exc}"
        finally:
            _STATE["busy"] = False
            _STATE["changed"] += 1

    threading.Thread(target=run, name="nuclear-data", daemon=True).start()
    return True


class NuclearDataSection(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        heading = QLabel("Nuclear data (radiation transport)")
        role(heading, "strong")
        self.where = QLabel("")
        role(self.where, "muted")
        self.list = QFormLayout()
        self.line = QLabel("")
        self.line.setWordWrap(True)
        role(self.line, "muted")
        self.install_button = QPushButton("Install a library…")
        self.install_button.setToolTip(
            "Download or process a nuclear data library (ENDF/B, FENDL, TENDL, IRDFF), "
            "or register one you have"
        )
        self.install_button.clicked.connect(lambda: self.install())
        self.remove_button = QPushButton("Remove…")
        self.remove_button.clicked.connect(lambda: self.remove())
        row = QHBoxLayout()
        row.addWidget(self.install_button)
        row.addWidget(self.remove_button)
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(heading)
        layout.addWidget(self.where)
        layout.addLayout(self.list)
        layout.addWidget(self.line)
        layout.addLayout(row)
        self.shown = None
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt's name
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        from puzzle import nuclear_data as nd

        self.line.setText(_STATE["line"])
        self.install_button.setEnabled(not _STATE["busy"])
        self.remove_button.setEnabled(not _STATE["busy"])
        if self.shown == _STATE["changed"]:
            return
        self.shown = _STATE["changed"]
        self.where.setText(f"Kept in {nd.root()}, never in a project")
        found = {e.id: e for e in nd.installed()}
        while self.list.rowCount():
            self.list.removeRow(0)
        for lib in nd.LIBRARIES.values():
            e = found.get(lib.id)
            value = QLabel(describe(e) if e else how_to_install(lib))
            value.setWordWrap(True)
            value.setToolTip(lib.terms)
            self.list.addRow(lib.title, value)

    # --- installing and removing -------------------------------------------------------

    def install(self, lib_id: str | None = None, files: list[Path] | None = None,
                folder: Path | None = None, nuclides: list[str] | None = None) -> bool:  # fmt: skip
        """Install a library: asks which, and what it needs, where not given (the IAEA's
        terms and files, a fill's nuclides, or a folder to register)."""
        from puzzle import nuclear_data as nd

        if lib_id is None:
            lib_id, folder = self._ask_library()
            if lib_id is None:
                return False
        lib = nd.library(lib_id)
        if folder is None and lib.source == "files" and files is None:
            files = self._ask_files(lib)
            if not files:
                return False
        if folder is None and lib.source == "per_nuclide" and nuclides is None:
            nuclides = self._ask_nuclides(lib)
            if not nuclides:
                return False
        if (
            folder is None
            and lib.source == "download"
            and not self._confirm(
                lib, f"Download {lib.title} ({sum(d.size for d in lib.downloads) / 1e9:.1f} GB)?"
            )
        ):
            return False
        started = start(lambda say: nd.install(lib.id, files=files, from_dir=folder,
                                               nuclides=nuclides, say=say),
                        f"installing {lib.id}…")  # fmt: skip
        self.refresh()
        return started

    def remove(self, lib_id: str | None = None) -> bool:
        from puzzle import nuclear_data as nd

        if lib_id is None:
            from PySide6.QtWidgets import QInputDialog, QMessageBox

            ids = [e.id for e in nd.installed()]
            if not ids:
                _STATE["line"] = "no library is installed"
                return False
            lib_id, ok = QInputDialog.getItem(self, "Remove a library", "Library", ids, 0, False)
            if not ok:
                return False
            entry = nd.get(lib_id)
            words = (f"Forget {lib_id}? Its folder {entry.path} is left alone." if entry.external
                     else f"Delete {lib_id} ({entry.bytes / 1e9:.1f} GB)?")  # fmt: skip
            if QMessageBox.question(self, "Remove a library", words) != QMessageBox.Yes:
                return False
        try:
            entry = nd.remove(lib_id)
            _STATE["line"] = f"removed {lib_id}" + (
                " (its folder left alone)" if entry.external else ""
            )
        except nd.NuclearDataError as exc:
            _STATE["line"] = str(exc)
            return False
        finally:
            _STATE["changed"] += 1
        self.refresh()
        return True

    # --- the questions (dialogs; tests pass the answers instead) -------------------------

    def _ask_library(self) -> tuple[str | None, Path | None]:
        from PySide6.QtWidgets import QFileDialog, QInputDialog

        from puzzle import nuclear_data as nd

        choices = [f"{lib.title}  [{lib.id}]" for lib in nd.LIBRARIES.values()]
        choices.append("Register a library already processed (a folder)…")
        picked, ok = QInputDialog.getItem(self, "Install a library", "Library", choices, 0, False)
        if not ok:
            return None, None
        if picked.startswith("Register"):
            ids = list(nd.LIBRARIES)
            lib_id, ok = QInputDialog.getItem(self, "Register a library", "It is", ids, 0, False)
            if not ok:
                return None, None
            folder = QFileDialog.getExistingDirectory(self, f"The folder holding {lib_id}")
            return (lib_id, Path(folder)) if folder else (None, None)
        return picked.rsplit("[", 1)[1].rstrip("]"), None

    def _confirm(self, lib, question: str) -> bool:
        from PySide6.QtWidgets import QMessageBox

        text = f"{question}\n\nTerms: {lib.terms}\nCite: {lib.cite}"
        return QMessageBox.question(self, "Install a library", text) == QMessageBox.Yes

    def _ask_files(self, lib) -> list[Path]:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtWidgets import QFileDialog

        wanted = "\n- ".join(lib.files)
        if not self._confirm(lib, f"{lib.title} can't be downloaded by Puzzle: its site turns "
                             f"programs away. Open {lib.page} and download:\n- {wanted}\n\nThen "
                             f"pick the files. Open the page now?"):  # fmt: skip
            return []
        QDesktopServices.openUrl(QUrl(lib.page))
        names, _ = QFileDialog.getOpenFileNames(self, f"The {lib.title} files you downloaded",
                                                "", "Zip or ENDF (*.zip *.endf)")  # fmt: skip
        return [Path(n) for n in names]

    def _ask_nuclides(self, lib) -> list[str]:
        from PySide6.QtWidgets import QInputDialog

        text, ok = QInputDialog.getText(self, f"Add to {lib.title}", "Nuclides (e.g. Fe56, W184)")
        return [n.strip() for n in text.replace(";", ",").split(",") if n.strip()] if ok else []
