"""CC0-1.0 opening book loader (4-field EPD transposition-safe lookup).

Supports loading a pinned, license-verified opening reference derived from
`lichess-org/chess-openings` (CC0-1.0) without modifying the Book-Blunder-Guard.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class OpeningBookReference:
    source: str
    license_spdx: str
    version: str
    epds: frozenset[str]


def load_opening_book_json(path: Path) -> OpeningBookReference:
    """Load a pinned CC0-1.0 JSON opening EPD table and verify its license tag."""
    data = json.loads(path.read_text(encoding="utf-8"))
    lic = str(data.get("license_spdx", "")).strip()
    if lic != "CC0-1.0":
        raise ValueError(
            f"Refusing to load opening book {path}: expected license_spdx='CC0-1.0', got {lic!r}"
        )
    epds = frozenset(str(e).strip() for e in data.get("epds", []) if str(e).strip())
    return OpeningBookReference(
        source=str(data.get("source", "unknown")),
        license_spdx=lic,
        version=str(data.get("version", "unknown")),
        epds=epds,
    )
