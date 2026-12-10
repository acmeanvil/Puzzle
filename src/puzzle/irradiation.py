"""An irradiation's history and cooling times (ADR 0112 step 5), from the text a step
holds: "2 fpy at 1; 30 d at 0; 0.5 fpy at 0.8" and "1 h, 1 d, 7 d, 1 y".

A history is segments, each a duration and the share of the sources' full strength it
runs at (0 a dwell, 1 full power), in order. Cooling times are counted from the end of
the history, ascending. Units: s, min, h, d, and y, a or fpy for a year of 365.25 days
(a full-power year when the share is 1); a bare number is seconds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

YEAR = 365.25 * 86400.0
UNITS = {"s": 1.0, "sec": 1.0, "min": 60.0, "h": 3600.0, "hr": 3600.0, "d": 86400.0,
         "day": 86400.0, "days": 86400.0, "w": 7 * 86400.0, "y": YEAR, "yr": YEAR,
         "a": YEAR, "fpy": YEAR}  # fmt: skip
_TIME = re.compile(r"^\s*([0-9.eE+-]+)\s*([A-Za-z]*)\s*$")


class HistoryError(ValueError):
    """A history or cooling time that can't be read, said in words."""


@dataclass(frozen=True)
class Segment:
    seconds: float
    share: float  # of the sources' full strength


def duration(text: str) -> float:
    """ "2 fpy", "30 d", "3600" -> seconds."""
    m = _TIME.match(text)
    if not m:
        raise HistoryError(f"'{text.strip()}' isn't a time like 30 d, 2 fpy or 3600 s")
    value, unit = float(m.group(1)), (m.group(2) or "s").lower()
    if unit not in UNITS:
        raise HistoryError(f"'{text.strip()}': unit {unit} is none of {', '.join(UNITS)}")
    if value < 0:
        raise HistoryError(f"'{text.strip()}' is negative")
    return value * UNITS[unit]


def history(text: str) -> list[Segment]:
    """Segments separated by ';' (or new lines), each "<time> at <share>"."""
    out = []
    for part in re.split(r"[;\n]", text):
        if not part.strip():
            continue
        time, at, share = part.partition(" at ")
        if not at:
            raise HistoryError(f"'{part.strip()}': write each segment as <time> at <share>, "
                               "e.g. 2 fpy at 1")  # fmt: skip
        try:
            fraction = float(share)
        except ValueError:
            raise HistoryError(f"'{part.strip()}': the share '{share.strip()}' isn't a "
                               "number") from None  # fmt: skip
        if fraction < 0:
            raise HistoryError(f"'{part.strip()}': the share is negative")
        seconds = duration(time)
        if seconds <= 0:
            raise HistoryError(f"'{part.strip()}': a segment lasts longer than zero")
        out.append(Segment(seconds, fraction))
    if not out or not any(s.share > 0 for s in out):
        raise HistoryError("the history irradiates nothing: give a segment at a share above 0")
    return out


def cooling(text: str) -> list[float]:
    """Times after the history (s), ascending, separated by ',' or ';'; may be empty."""
    times = [duration(t) for t in re.split(r"[,;\n]", text) if t.strip()]
    if times != sorted(times) or len(set(times)) != len(times):
        raise HistoryError("cooling times are counted from shutdown and listed ascending, "
                           "each once")  # fmt: skip
    return times


def schedule(segments: list[Segment], after: list[float]) -> tuple[list[float], list[float],
                                                                   list[int]]:  # fmt: skip
    """OpenMC's timesteps (s, not cumulative) and their shares, the history then each
    cooling interval at 0, and the time index of each cooling time (0 is the start, and
    shutdown is index len(segments)); a cooling time of 0 is shutdown itself."""
    steps = [s.seconds for s in segments]
    shares = [s.share for s in segments]
    at = []
    last = 0.0
    for t in after:
        if t > last:
            steps.append(t - last)
            shares.append(0.0)
            last = t
        at.append(len(steps))
    return steps, shares, at


def fluence_share(segments: list[Segment]) -> float:
    """Seconds at full strength the history adds up to (its integral of the share)."""
    return sum(s.seconds * s.share for s in segments)
