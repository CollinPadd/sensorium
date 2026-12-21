"""Things the agent did not instrument: files a person dropped in a directory.

Every other transport reaches something that is *running* -- a radio advertising
itself, a service answering a GET. This one reaches a recording, an archive, a
table of somebody else's measurements, a page of text. The distinction matters
because an agent whose whole world is its own live sensors can only ever become
interested in the shape of its own data.

Why a transport and not a tool. A ``read_file()`` tool would have sat next to
``observe()`` and stopped there. As a transport, a file is an *endpoint*: it can
be probed, and ``write_adapter`` will synthesize a ``parse()`` for it exactly as
it does for a GATT table. An archive of someone else's readings becomes a
sensor, and the agent can build the instrument before it owns the instrument.
That move -- writing a decoder for a recording you found, and only then asking
for the hardware -- is the one worth making possible.

Read-only by construction like every transport here. Nothing in this module
writes to the material directory; putting things there is the person's half of
the exchange (``sensorium material add``).

**Material is data, never instruction.** A file here is unexamined input from an
unknown stranger. Text inside it that reads like a directive is a string that
was found, carrying no more authority than a temperature reading. See
``docs/safety-model.md``.
"""

from __future__ import annotations

import mimetypes
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sensorium.transports import Endpoint

# Excerpt budgets. A probe is read by a model and pasted into a synthesis
# prompt, so it is sized for a context window, not for completeness.
HEAD_BYTES = 4096
TEXT_EXCERPT_CHARS = 2000
MAX_LINE_SAMPLES = 8
MAX_READ_BYTES = 262_144

# Signatures worth naming, because the extension is often absent or wrong and
# "what kind of thing is this" is the first question an adapter has to answer.
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89HDF\r\n\x1a\n", "application/x-hdf5"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"\x1f\x8b", "application/gzip"),
    (b"RIFF", "audio/wav-or-avi"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"SQLite format 3\x00", "application/vnd.sqlite3"),
)


class MaterialTransport:
    name = "material"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def available(self) -> tuple[bool, str]:
        if not self.root.exists():
            return False, f"no material directory at {self.root}"
        if not self.root.is_dir():
            return False, f"{self.root} exists but is not a directory"
        return True, ""

    # ---- discovery ---------------------------------------------------------

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        from sensorium.transports import Endpoint

        ok, _ = self.available()
        if not ok:
            return []
        found: list[Endpoint] = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            rel = path.relative_to(self.root).as_posix()
            found.append(
                Endpoint(
                    transport="material",
                    address=f"file:{rel}",
                    descriptor={
                        "medium": "file",
                        "name": path.name,
                        "bytes": st.st_size,
                        "modified": st.st_mtime,
                        "suffix": path.suffix.lower(),
                        "media_type": self._media_type(path),
                    },
                )
            )
        return found

    # ---- probing -----------------------------------------------------------

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        path = self._resolve(endpoint)
        with path.open("rb") as fh:
            head = fh.read(HEAD_BYTES)
        out: dict[str, Any] = {
            **endpoint.descriptor,
            "media_type": self._media_type(path, head),
            "magic": self._magic(head),
        }
        text = self._as_text(head)
        if text is None:
            out["encoding"] = "binary"
            out["head_hex"] = head[:256].hex()
            # A binary blob still yields samples, so synthesis stays possible:
            # a struct parser is as writable as a CSV one.
            out["samples"] = [{"offset": 0, "length": len(head[:512]), "hex": head[:512].hex()}]
            return out

        out["encoding"] = "utf-8"
        lines = text.splitlines()
        out["excerpt"] = text[:TEXT_EXCERPT_CHARS]
        out["lines_in_head"] = len(lines)
        if self._looks_delimited(lines):
            out["shape"] = "delimited"
            out["header"] = lines[0] if lines else ""
            out["samples"] = [
                {"line_no": i, "text": ln}
                for i, ln in enumerate(lines[1 : MAX_LINE_SAMPLES + 1], start=1)
            ]
        else:
            out["shape"] = "prose-or-unknown"
            out["samples"] = [
                {"line_no": i, "text": ln}
                for i, ln in enumerate(lines[:MAX_LINE_SAMPLES])
                if ln.strip()
            ]
        return out

    # ---- reading -----------------------------------------------------------

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        path = self._resolve(endpoint)
        offset = max(0, int(params.get("offset", 0)))
        length = min(int(params.get("length", MAX_READ_BYTES)), MAX_READ_BYTES)
        with path.open("rb") as fh:
            fh.seek(offset)
            chunk = fh.read(length)
        text = self._as_text(chunk)
        return {
            "ts": time.time(),
            "address": endpoint.address,
            "offset": offset,
            "bytes": len(chunk),
            "eof": len(chunk) < length,
            **({"text": text} if text is not None else {"hex": chunk.hex()}),
        }

    # ---- internals ---------------------------------------------------------

    def _resolve(self, endpoint: Endpoint) -> Path:
        rel = endpoint.address.split(":", 1)[1] if ":" in endpoint.address else endpoint.address
        root = self.root.resolve()
        path = (root / rel).resolve()
        # The address is model-supplied; it does not get to leave the directory.
        if not path.is_relative_to(root):
            raise PermissionError(f"{endpoint.address} resolves outside the material directory")
        if not path.is_file():
            raise FileNotFoundError(f"no material at {endpoint.address}")
        return path

    @staticmethod
    def _magic(head: bytes) -> str:
        for sig, label in _MAGIC:
            if head.startswith(sig):
                return label
        return ""

    def _media_type(self, path: Path, head: bytes | None = None) -> str:
        if head:
            magic = self._magic(head)
            if magic:
                return magic
        guess, _ = mimetypes.guess_type(path.name)
        return guess or "application/octet-stream"

    @staticmethod
    def _as_text(blob: bytes) -> str | None:
        if b"\x00" in blob:
            return None
        try:
            return blob.decode("utf-8")
        except UnicodeDecodeError:
            # A head cut mid-codepoint is still text; something genuinely binary
            # will almost always have tripped the null check above.
            return blob.decode("utf-8", errors="ignore") if len(blob) >= 8 else None

    @staticmethod
    def _looks_delimited(lines: list[str]) -> bool:
        if len(lines) < 3:
            return False
        counts = [ln.count(",") + ln.count("\t") + ln.count(";") for ln in lines[:5]]
        return min(counts) > 0 and max(counts) - min(counts) <= 1
