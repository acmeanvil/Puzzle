"""Parameter overrides in a written MOOSE input (ADR 0111 decision 3, ADR 0023): MOOSE's
expert pass-through.

A path is the block path and the parameter, as MOOSE's own command-line overrides name
them: `Executioner/nl_max_its`, `Physics/SolidMechanics/QuasiStatic/all/strain`,
`Preconditioning/smp/type`. The parameter's line in that block (not in a block under it)
is replaced, or added at the block's end; a block the input doesn't have is made, under
the deepest one it does, so a whole new block can be written a parameter at a time
(`Preconditioning/smp/type = SMP`, then `Preconditioning/smp/full = true`). Values are
written as given, in HIT's own syntax (a list quoted: `'lu mumps'`). Nothing is
dropped: a malformed path or value is refused before writing, and a block or parameter
MOOSE doesn't know is refused by MOOSE as it reads the input, the run failing with its
message.
"""

from __future__ import annotations

import re

from puzzle.adapters.common import InputError

NAME = r"[A-Za-z_][A-Za-z0-9_:.\-]*"
PATH = re.compile(rf"^{NAME}(?:/{NAME})+$")
HEADER = re.compile(r"^\s*\[(.*)\]\s*$")


def check(path: str, value: str) -> None:
    if not PATH.match(path):
        raise InputError(
            f"'{path}': write Block/parameter or Block/sub/parameter, e.g. "
            "Executioner/nl_max_its or Physics/SolidMechanics/QuasiStatic/all/strain",
            code="invalid",
        )
    text = str(value).strip()
    if not text or "\n" in text or "[" in text or "]" in text:
        raise InputError(f"'{path}': give one value on one line, no brackets", code="invalid")
    if text.count("'") % 2 or text.count('"') % 2:
        raise InputError(f"'{path}': a quote is left open in {text}", code="invalid")


def _blocks(lines: list[str]) -> dict[tuple[str, ...], tuple[int, int]]:
    """Each block's path and (its header line, its closing line)."""
    out: dict[tuple[str, ...], tuple[int, int]] = {}
    stack: list[tuple[str, int]] = []
    for i, line in enumerate(lines):
        m = HEADER.match(line)
        if not m:
            continue
        name = m.group(1).strip()
        if name in ("", "../"):
            path = tuple(n for n, _ in stack)
            out[path] = (stack[-1][1], i)
            stack.pop()
        else:
            stack.append((name.removeprefix("./"), i))
    return out


def apply(text: str, overrides: dict[str, str]) -> str:
    """The input with every override placed (see the module's docstring)."""
    for path, value in overrides.items():
        check(path, value)
        *block, param = path.split("/")
        lines = text.split("\n")
        blocks = _blocks(lines)
        target = tuple(block)
        if target not in blocks:
            # made under the deepest block the input has (none: at the file's end)
            have = max((k for k in range(1, len(target)) if target[:k] in blocks), default=0)
            new = ["  " * d + f"[{target[d]}]" for d in range(have, len(target))]
            new += ["  " * d + "[]" for d in reversed(range(have, len(target)))]
            at = blocks[target[:have]][1] if have else len(lines) - (lines[-1] == "")
            lines[at:at] = new
            text = "\n".join(lines)
            lines = text.split("\n")
            blocks = _blocks(lines)
        first, end = blocks[target]
        depth = len(target)
        inner = [(a, b) for p, (a, b) in blocks.items() if len(p) > depth and p[:depth] == target]
        mine = next(
            (k for k in range(first + 1, end)
             if not any(a <= k <= b for a, b in inner)
             and lines[k].split("=")[0].strip() == param
             and "=" in lines[k]),
            None,
        )  # fmt: skip
        entry = "  " * depth + f"{param} = {str(value).strip()}"
        if mine is None:
            lines.insert(end, entry)
        else:
            lines[mine] = entry
        text = "\n".join(lines)
    return text
