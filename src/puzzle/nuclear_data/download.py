"""Resumable downloads for nuclear data (several GB): a `.part` file continued by HTTP
Range after an interruption (step 0 lost a 3.4 GB download at 0.5 GB), checked against
the expected size, its SHA-256 recorded."""

from __future__ import annotations

import hashlib
import time
import urllib.error
import urllib.request
from pathlib import Path

from puzzle.nuclear_data.store import CHUNK, NuclearDataError

USER_AGENT = "Puzzle nuclear-data (https://github.com/acmeanvil/Puzzle)"
RETRIES = 5


def fetch(url: str, dest: Path, size: int = 0, say=None, timeout: float = 60.0) -> str:
    """Download `url` to `dest`, resuming a `dest.part` left by an earlier try; returns
    the file's SHA-256. `size` (bytes), when known, is checked."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and (not size or dest.stat().st_size == size):
        return _sha256(dest)
    part = dest.with_name(dest.name + ".part")
    last_error: Exception | None = None
    for attempt in range(1, RETRIES + 1):
        have = part.stat().st_size if part.is_file() else 0
        if size and have == size:
            break
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        if have:
            request.add_header("Range", f"bytes={have}-")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if have and status != 206:  # the server ignored Range: start again
                    have = 0
                total = size or _total(response, have)
                _copy(response, part, append=bool(have), have=have, total=total, say=say)
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and size and have == size:  # nothing left to fetch
                break
            if exc.code in (403, 404):
                raise NuclearDataError(f"{url} answered {exc.code} {exc.reason}") from None
            last_error = exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = exc
        if say:
            say(f"download interrupted ({last_error}); retry {attempt}/{RETRIES - 1}")
        time.sleep(min(30, 2 * attempt))
    else:
        raise NuclearDataError(f"couldn't download {url}: {last_error}")
    got = part.stat().st_size
    if size and got != size:
        raise NuclearDataError(
            f"{dest.name}: {got} bytes downloaded, {size} expected; run the install again to resume"
        )
    part.replace(dest)
    return _sha256(dest)


def _total(response, have: int) -> int:
    length = response.headers.get("Content-Length")
    return have + int(length) if length and length.isdigit() else 0


def _copy(response, part: Path, append: bool, have: int, total: int, say) -> None:
    done, last = have, 0.0
    with open(part, "ab" if append else "wb") as fh:
        while chunk := response.read(CHUNK):
            fh.write(chunk)
            done += len(chunk)
            if say and time.monotonic() - last > 5:
                last = time.monotonic()
                share = f" of {_size(total)} ({100 * done / total:.0f} %)" if total else ""
                say(f"downloaded {_size(done)}{share}")


def _size(n: int) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e8 else f"{n / 1e6:.1f} MB"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()
