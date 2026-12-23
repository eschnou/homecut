"""Titles: words on screen. Which fonts a film can use for them.

The fonts are the ones macOS ships: the page shows a title with the font by its
name, and the export will draw it from the font's file, so both are needed and
both are checked here. Nothing is downloaded."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

FOLDERS = (Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"))

# name as the system knows it, kind, file
FONTS: tuple[tuple[str, str, str], ...] = (
    ("Avenir Next", "plain", "Avenir Next.ttc"),
    ("Helvetica Neue", "plain", "HelveticaNeue.ttc"),
    ("Futura", "plain", "Futura.ttc"),
    ("Gill Sans", "plain", "GillSans.ttc"),
    ("Optima", "plain", "Optima.ttc"),
    ("Avenir Next Condensed", "plain", "Avenir Next Condensed.ttc"),
    ("Impact", "plain", "Impact.ttf"),
    ("Didot", "classic", "Didot.ttc"),
    ("Baskerville", "classic", "Baskerville.ttc"),
    ("Bodoni 72", "classic", "Bodoni 72.ttc"),
    ("Georgia", "classic", "Georgia.ttf"),
    ("Palatino", "classic", "Palatino.ttc"),
    ("Rockwell", "classic", "Rockwell.ttc"),
    ("Copperplate", "classic", "Copperplate.ttc"),
    ("American Typewriter", "classic", "AmericanTypewriter.ttc"),
    ("Snell Roundhand", "hand", "SnellRoundhand.ttc"),
    ("Bradley Hand", "hand", "Bradley Hand Bold.ttf"),
    ("Marker Felt", "hand", "MarkerFelt.ttc"),
    ("Noteworthy", "hand", "Noteworthy.ttc"),
    ("Chalkboard SE", "hand", "ChalkboardSE.ttc"),
)


def font_file(name: str) -> Path | None:
    """Where a font's file is on this Mac, for drawing a title into the film."""
    file = next((f for n, _, f in FONTS if n == name), None)
    return next((d / file for d in FOLDERS if (d / file).exists()), None) if file else None


@lru_cache(maxsize=1)
def available() -> list[dict[str, str]]:
    """The fonts a title can use here: those of the list whose file this Mac has."""
    return [{"name": name, "kind": kind} for name, kind, _ in FONTS if font_file(name)]
