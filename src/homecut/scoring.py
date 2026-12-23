"""The score of a library item: how likely it belongs in the film, 0 to 100.

It is a sum of named parts, so the UI can always say why an item scores what it
does, and so each part can be argued with on its own. The language model's opinion
is the starting point; what was measured adjusts it; what the user marked overrides
everything. Dark footage is not marked down: a night out is content.
"""

from __future__ import annotations

from statistics import median

from .models import Asset, Mark

INTEREST_POINTS = {1: 8, 2: 30, 3: 50, 4: 70, 5: 88}
UNUSABLE = {"accidental", "screenshot", "document"}
ISSUE_POINTS = -8
SOFT_BELOW = 0.3  # of the library's median sharpness


def sharpness_median(assets: list[Asset]) -> float:
    values = [a.look.sharpness for a in assets if a.kind == "photo" and a.look and a.look.sharpness]
    return float(median(values)) if values else 0.0


def score(
    asset: Asset, mark: Mark | None, median_sharpness: float = 0.0, speaks: bool = False
) -> tuple[int, list[tuple[str, int]]]:
    """(score, parts). The parts add up to the score before it is clamped to 0-100."""
    if mark and mark.pick == "keep":
        return 100, [("you kept it", 100)]
    if mark and mark.pick == "drop":
        return 0, [("you dropped it", 0)]
    parts: list[tuple[str, int]] = []
    d = asset.describe
    if d is None:
        parts.append(("not described yet", 50))
    else:
        parts.append((f"interest {d.interest} of 5" + (f": {d.reason}" if d.reason else ""), INTEREST_POINTS[d.interest]))
        if d.people:
            parts.append(("people in it", 5))
        unusable = [i for i in d.issues if i in UNUSABLE]
        for issue in d.issues:
            if issue not in UNUSABLE:
                parts.append((issue, ISSUE_POINTS))
        if unusable:
            parts.append((", ".join(unusable), -40))
    look = asset.look
    if asset.kind == "photo":
        if look and look.sharpness and median_sharpness and look.sharpness < SOFT_BELOW * median_sharpness:
            parts.append(("soft compared with the others", -12))
        if not asset.group_best:
            parts.append((f"another take of the same picture ({asset.group_size} in all)", -25))
        elif asset.edited:
            parts.append(("an edited copy", 6))
    else:
        if speaks:
            parts.append(("someone speaks", 6))
        if look and look.steadiness == "fixed":
            parts.append(("the camera does not move", 4))
        if asset.kind == "video" and (asset.duration_s or 0) < 2:
            parts.append(("under two seconds", -15))
        if asset.kind == "live":
            parts.append(("the clip of a Live Photo", -10))
    total = sum(p for _, p in parts)
    return max(0, min(100, total)), parts
