"""Touchstone S-parameters (ADR 0111 step 5): a frequency-domain run through lumped
ports as `<name>.s<N>p`, magnitude and angle in Hz, for a circuit simulator or a network
analyser's software. Written by `post.em_results.touchstone` (version 1, or 2.0 when the
ports' resistances differ)."""

from __future__ import annotations

from puzzle.post.em_results import touchstone


def write(job):
    ports, text = touchstone(job.results)
    path = job.path.with_suffix(f".s{ports}p")
    path.write_text(text, encoding="utf-8", newline="\n")
    return [path], {"ports": str(ports), "values": "S-parameters, magnitude and angle (deg)"}
