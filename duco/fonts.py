"""Cross-platform font lookup. DejaVu (bundled in duco/assets/fonts) is tried first so output is identical on Linux/macOS/Windows."""
from __future__ import annotations

from pathlib import Path

DIRS = [Path(__file__).parent / "assets" / "fonts", Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/dejavu"),
        Path("/Library/Fonts"), Path("/System/Library/Fonts/Supplemental")]


def find_font(name: str) -> Path | None:
    return next((d / name for d in DIRS if (d / name).exists()), None)
