"""An image read straight from its registry into one root file system (ADR 0114
decision 3), so Puzzle's WSL machine (ADR 0068 step 5) needs no Docker even once.

The OCI distribution protocol, read-only and anonymous: a bearer token when the
registry asks for one (`WWW-Authenticate`), the manifest (an index picks linux/amd64),
the config (entrypoint, environment, working folder), then each layer by digest,
checked against it. The layers are flattened as an engine would stack them: later files
replace earlier ones, `.wh.<name>` deletes a name and `.wh..wh..opq` empties a folder.
The result is one tar that `wsl --import` takes."""

from __future__ import annotations

import hashlib
import json
import re
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))  # fmt: skip
WHITEOUT = ".wh."
OPAQUE = ".wh..wh..opq"
CHUNK = 1 << 20


class RegistryError(RuntimeError):
    pass


@dataclass(frozen=True)
class Reference:
    registry: str  # the host requests go to
    repository: str
    reference: str  # a tag or a digest

    @property
    def base(self) -> str:
        return f"https://{self.registry}/v2/{self.repository}"


def parse(image: str) -> Reference:
    """`ghcr.io/acmeanvil/puzzle-elmer:26.2`, `docker.io/org/name@sha256:…` or a bare
    Docker Hub name; Docker Hub is reached at registry-1.docker.io."""
    rest, digest = (image.split("@", 1) + [""])[:2]
    first, _, path = rest.partition("/")
    if not path or ("." not in first and ":" not in first and first != "localhost"):
        first, path = "docker.io", rest
    if first == "docker.io" and "/" not in path:
        path = f"library/{path}"
    tag = "latest"
    if ":" in path.rsplit("/", 1)[-1]:
        path, tag = path.rsplit(":", 1)
    host = "registry-1.docker.io" if first == "docker.io" else first
    return Reference(host, path, digest or tag)


def challenge(header: str) -> dict[str, str]:
    """A `WWW-Authenticate: Bearer realm="…",service="…",scope="…"` header's fields."""
    if not header.lower().startswith("bearer "):
        raise RegistryError(f"the registry asks for {header.split()[0]} authentication")
    return dict(re.findall(r'(\w+)="([^"]*)"', header))


class Client:
    """Anonymous pulls from one repository, a token fetched once when asked for."""

    def __init__(self, ref: Reference, opener=None, timeout: float = 120) -> None:
        self.ref = ref
        self.token: str | None = None
        self.open = opener or urllib.request.urlopen
        self.timeout = timeout

    def _request(self, url: str, accept: str = ACCEPT):
        headers = {"Accept": accept, "User-Agent": "puzzle-fem"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            return self.open(urllib.request.Request(url, headers=headers), timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and self.token is None:
                self.token = self._token(exc.headers.get("WWW-Authenticate", ""))
                return self._request(url, accept)
            raise RegistryError(f"{url}: HTTP {exc.code} {exc.reason}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise RegistryError(f"can't reach {self.ref.registry}: {exc}") from None

    def _token(self, header: str) -> str:
        fields = challenge(header)
        query = {k: v for k, v in fields.items() if k in ("service", "scope")}
        query.setdefault("scope", f"repository:{self.ref.repository}:pull")
        url = fields["realm"] + "?" + urllib.parse.urlencode(query)
        try:
            with self.open(urllib.request.Request(url, headers={"User-Agent": "puzzle-fem"}),
                           timeout=self.timeout) as r:  # fmt: skip
                body = json.load(r)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise RegistryError(f"no pull token from {fields.get('realm')}: {exc}") from None
        return body.get("token") or body.get("access_token") or ""

    def manifest(self, reference: str | None = None) -> dict:
        """The image's manifest for linux/amd64 (an index or list resolved)."""
        with self._request(f"{self.ref.base}/manifests/{reference or self.ref.reference}") as r:
            body = json.load(r)
        if "manifests" in body:  # an index: the Linux x86-64 entry
            wanted = {"os": "linux", "architecture": "amd64"}
            pick = next((m for m in body["manifests"]
                         if {k: m.get("platform", {}).get(k) for k in wanted} == wanted),
                        None)  # fmt: skip
            if pick is None:
                raise RegistryError(f"{self.ref.repository} has no linux/amd64 image")
            return self.manifest(pick["digest"])
        return body

    def blob(self, digest: str, dest: Path, progress=None) -> Path:
        """A blob to `dest`, its sha256 checked."""
        h = hashlib.sha256()
        part = dest.with_name(dest.name + ".part")
        with self._request(f"{self.ref.base}/blobs/{digest}", accept="*/*") as r, \
                open(part, "wb") as out:  # fmt: skip
            while chunk := r.read(CHUNK):
                h.update(chunk)
                out.write(chunk)
                if progress is not None:
                    progress(len(chunk))
        if f"sha256:{h.hexdigest()}" != digest:
            part.unlink(missing_ok=True)
            raise RegistryError(f"layer {digest[:19]} arrived damaged (its digest differs)")
        part.replace(dest)
        return dest


def _norm(name: str) -> str:
    """A member's path without a leading ./ or / (a dot file keeps its dot)."""
    while name.startswith("./"):
        name = name[2:]
    return str(PurePosixPath("/" + name)).lstrip("/") or "."


def flatten(layers: list[Path], out: Path) -> int:
    """The layers (tar or gzipped tar files, bottom first) stacked into one tar at
    `out`, with whiteouts applied; returns the entries written."""
    keep: dict[str, int] = {}  # path -> the layer whose entry stands
    for i, layer in enumerate(layers):
        with tarfile.open(layer, "r:*") as tar:
            names = [_norm(m.name) for m in tar]
        for path in names:  # opaque folders and whiteouts act on the layers below
            folder, base = path.rpartition("/")[0], path.rpartition("/")[2]
            if base == OPAQUE:
                prefix = f"{folder}/" if folder else ""
                for p in [p for p in keep if p.startswith(prefix) and keep[p] < i]:
                    del keep[p]
            elif base.startswith(WHITEOUT):
                gone = f"{folder}/{base[len(WHITEOUT) :]}" if folder else base[len(WHITEOUT) :]
                for p in [p for p in keep if p == gone or p.startswith(gone + "/")]:
                    del keep[p]
        for path in names:
            base = path.rpartition("/")[2]
            if not base.startswith(WHITEOUT):
                keep[path] = i
    written = 0
    with tarfile.open(out, "w", format=tarfile.PAX_FORMAT) as dest:
        for i, layer in enumerate(layers):
            with tarfile.open(layer, "r:*") as tar:
                for m in tar:
                    path = _norm(m.name)
                    if keep.get(path) != i:
                        continue
                    m.name = path
                    if m.islnk():
                        m.linkname = _norm(m.linkname)
                    dest.addfile(m, tar.extractfile(m) if m.isreg() else None)
                    written += 1
    return written


def pull_rootfs(image: str, work: Path, say=print, fraction=None,
                opener=None) -> tuple[Path, dict]:  # fmt: skip
    """`image` as one root file system tar in `work`, and its config (Entrypoint, Env,
    WorkingDir). Layers are fetched into `work` and removed once flattened."""
    ref = parse(image)
    client = Client(ref, opener)
    work.mkdir(parents=True, exist_ok=True)
    say(f"reading {image}'s manifest")
    manifest = client.manifest()
    config_path = client.blob(manifest["config"]["digest"], work / "config.json")
    config = json.loads(config_path.read_text(encoding="utf-8")).get("config") or {}
    layers = manifest.get("layers") or []
    total = sum(int(layer.get("size", 0)) for layer in layers) or 1
    got = [0]

    def progress(n: int) -> None:
        got[0] += n
        if fraction is not None:
            fraction(0.9 * got[0] / total)

    files = []
    for k, layer in enumerate(layers, 1):
        say(f"layer {k} of {len(layers)} ({int(layer.get('size', 0)) / 1e6:.0f} MB)")
        files.append(client.blob(layer["digest"], work / f"layer{k}.tar", progress))
    say("stacking the layers into one file system")
    rootfs = work / "rootfs.tar"
    flatten(files, rootfs)
    for f in files:
        f.unlink(missing_ok=True)
    if fraction is not None:
        fraction(0.95)
    return rootfs, {"entrypoint": config.get("Entrypoint") or [],
                    "env": config.get("Env") or [], "workdir": config.get("WorkingDir") or "",
                    "from": image}  # fmt: skip
