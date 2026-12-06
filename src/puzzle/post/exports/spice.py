"""An equivalent circuit as a SPICE subcircuit (ADR 0111): Palace's circuit synthesis
from an adaptive frequency sweep through lumped ports, written as `<name>.cir` by
`post.em_results.spice` (capacitors, resistors and inductors between the port nodes,
the internal nodes and ground) for a circuit simulator's AC analysis."""

from __future__ import annotations

from puzzle.errors import PuzzleError
from puzzle.post.em_results import circuit, spice


def write(job):
    circ = circuit(job.results)
    if not circ:
        raise PuzzleError("the run has no equivalent circuit: a frequency-domain study on "
                          "Palace with the adaptive sweep and Equivalent circuit on",
                          code="not_found")  # fmt: skip
    count, text = spice(circ)
    path = job.path.with_suffix(".cir")
    path.write_text(text, encoding="utf-8", newline="\n")
    return [path], {"ports": " ".join(f"p{p}" for p in circ["ports"]),
                    "values": f"{count} elements, {len(circ['nodes'])} nodes",
                    "stability": ("stable" if circ["growing"] == 0 else
                                  f"{circ['growing']} roots grow in time: AC analysis "
                                  "only")}  # fmt: skip
