"""The Couplings form (ADR 0111): which of a component's physics are solved together,
one tick box per coupling some solver solves together, the physics a new one needs
added in the same batch. Model → Physics and loads → Couplings…, the Couplings folder's
right-click, and the schematic's coupling wires make the same commands."""

from __future__ import annotations

from puzzle import couplings
from puzzle.gui.quick_form import Ask


def _help(option: couplings.Option) -> str:
    from puzzle.labels import label, solver_label

    first, second = (label(p) for p in option.joins)
    text = f"{first} → {second}. {option.text}."
    if option.solvers:
        text += " Solved together by " + ", ".join(solver_label(s) for s in option.solvers)
        text += "."
    if option.missing:
        text += " Ticking it adds " + " and ".join(label(p) for p in option.missing) + "."
    return text


def edit_couplings(window, component):
    """One form: a tick box per coupling; OK submits one batch (one undo)."""
    from puzzle.labels import label

    shown = [o for o in couplings.options(component) if o.possible or o.chosen]
    later = [o for o in couplings.options(component) if not (o.possible or o.chosen)]
    asks = [Ask(o.name, f"{o.label} ({label(o.joins[0]).lower()} → "
                f"{label(o.joins[1]).lower()})", kind="tick", default=o.chosen,
                help=_help(o)) for o in shown]  # fmt: skip
    intro = ("Physics solved together in one run, each acting on the other as it goes. "
             "A coupling's physics are added to the component if it lacks them. "
             "Without one, pass a field from one study to the next with a transfer.")  # fmt: skip
    if later:
        intro += " Not solved together by any solver yet: " + ", ".join(
            o.label.lower() for o in later) + "."  # fmt: skip
    got = window.ask_form(f"Couplings of {component.name}", asks, intro,
                          help_key="form:couplings")  # fmt: skip
    if got is None:
        return None
    chosen = [name for name, ticked in got.items() if ticked]
    cmds = couplings.commands(component, chosen)
    if not cmds:
        return None
    return window.submit_batch(cmds) if len(cmds) > 1 else window.submit(cmds[0])
