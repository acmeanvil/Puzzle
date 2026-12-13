"""Choose solvers… (ADR 0114): the extended solvers ticked one by one or all together,
and the nuclear data OpenMC and Cardinal need offered with them; one form, at first
launch on an installed app (when the installer's page didn't ask), from Settings >
Solvers and from the Advisor. Chosen solvers are fetched in the background
(`puzzle.solver_install`); one taken away is removed after a confirmation."""

from __future__ import annotations

from puzzle import solver_catalog as cat
from puzzle.gui.quick_form import Ask

INTRO = (
    "The six original solvers (CalculiX, Elmer, Code_Aster, FEniCSx, Code_Saturne, "
    "OpenFOAM) are always installed. Tick the others you want: Puzzle downloads them in "
    "the background and says when each is ready. You can change this any time in "
    "Settings > Solvers."
)
HAND = (
    "FENDL-3.2c (fusion) and IRDFF-II (dosimetry) can't be downloaded by Puzzle: "
    "Settings > Solvers, under Nuclear data, says where to get them."
)


def asks(choice: cat.Choice, tick: str | None = None) -> list[Ask]:
    nuclear = [s for s in cat.EXTENDED if cat.CATALOG[s].data == "nuclear"]
    out = [Ask("all", "All extended solvers (every box below)", kind="tick",
               default=set(choice.chosen) == set(cat.EXTENDED))]  # fmt: skip
    for s in cat.EXTENDED:
        e = cat.CATALOG[s]
        size = cat.size_text(s)
        needs = f"; brings {', '.join(cat.name(n) for n in e.needs)}" if e.needs else ""
        out.append(Ask(s, f"{cat.name(s)}: {e.adds}" + (f" ({size}{needs})" if size else ""),
                       kind="tick", default=s in choice.chosen or s == tick))  # fmt: skip

    def wants_data(v: dict) -> bool:
        return bool(v.get("all")) or any(v.get(s) for s in nuclear)

    for lib, label, default, _chains in cat.NUCLEAR_DATA:
        out.append(Ask(f"data:{lib}", f"Nuclear data for OpenMC and Cardinal: {label}",
                       kind="tick", shown=wants_data,
                       default=lib in choice.data or (default and not choice.declined_data
                                                      and not choice.data)))  # fmt: skip
    return out


def chosen_from(values: dict) -> tuple[list[str], list[str]]:
    """(solvers, nuclear data libraries) from the form's values."""
    solvers = list(cat.EXTENDED) if values.get("all") else [s for s in cat.EXTENDED
                                                            if values.get(s)]  # fmt: skip
    solvers = cat.with_needs(solvers)
    data = ([lib for lib, *_ in cat.NUCLEAR_DATA if values.get(f"data:{lib}")]
            if any(cat.CATALOG[s].data for s in solvers) else [])  # fmt: skip
    return solvers, data


def choose_solvers(window, tick: str | None = None):
    """The form; saves the choice, starts fetching what's new, removes what was taken
    away (asked first). -> the new choice, or None when cancelled."""
    from puzzle import solver_install

    before = cat.load()
    got = window.ask_form("Choose solvers", asks(before, tick),
                          intro=f"{INTRO}\n\n{HAND}", help_key="solvers")  # fmt: skip
    if got is None:
        return None
    solvers, data = chosen_from(got)
    dropped = [s for s in before.chosen if s not in solvers]
    if dropped and not window.ask_yes(
            "Remove solvers", "Remove " + ", ".join(cat.name(s) for s in dropped)
            + " from this computer? Their downloads are deleted; choosing them again "
            "downloads them again."):  # fmt: skip
        solvers = cat.with_needs(solvers + dropped)
        dropped = []
    wanted_data = any(cat.CATALOG[s].data for s in solvers)
    choice = cat.save(cat.Choice(chosen=solvers, data=data, asked=True,
                                 declined_data=wanted_data and not data))  # fmt: skip
    added = [s for s in choice.chosen if s not in before.chosen]
    solver_install.queue(added)
    if dropped:
        window.background("Removing solvers…",
                          lambda: [solver_install.remove(s, say=lambda _t: None)
                                   for s in dropped],
                          lambda _r: window.toasts.show("Removed " + ", ".join(
                              cat.name(s) for s in dropped)))  # fmt: skip
    if (added or data) and cat.installed_app():
        solver_install.start()
        window.toasts.show("Installing " + ", ".join(cat.name(s) for s in added)
                           + (" and nuclear data" if data else "")
                           + " in the background: Settings > Solvers shows how far")  # fmt: skip
    if hasattr(window, "refresh_problems") and window.session is not None:
        window.refresh_problems()
    return choice


def first_launch(window) -> bool:
    """On an installed app whose choice wasn't made (no installer page: macOS, Linux, a
    skipped page), ask once; then fetch what the install still lacks. -> asked."""
    from puzzle import solver_install

    if not cat.installed_app():
        return False
    asked = False
    if not cat.load().asked:
        asked = True
        if choose_solvers(window) is None:  # closed: the core only, not asked again
            cat.save(cat.Choice(asked=True))
    solver_install.start()
    return asked
