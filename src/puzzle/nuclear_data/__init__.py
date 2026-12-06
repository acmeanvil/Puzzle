"""Nuclear data libraries for radiation transport (ADR 0112 decision 2, step 1).

A study names its library, never a path; libraries belong to the user's machine, not a
project: `<user data dir>/nuclear-data/<library>/` with a manifest whose checksum is part
of a run's key. `puzzle nuclear-data list|install|remove|check|info`.
"""

from puzzle.nuclear_data.catalog import LIBRARIES, Library, library
from puzzle.nuclear_data.installer import check, install
from puzzle.nuclear_data.store import (
    Installed,
    NuclearDataError,
    coverage,
    get,
    installed,
    nuclides,
    remove,
    root,
)

__all__ = [
    "LIBRARIES",
    "Installed",
    "Library",
    "NuclearDataError",
    "check",
    "coverage",
    "get",
    "install",
    "installed",
    "library",
    "nuclides",
    "remove",
    "root",
]
