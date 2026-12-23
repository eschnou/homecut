"""Moments: the library as a map an editor can read.

Six hundred items are too many to think about one by one; forty moments are not.
A moment is what was shot in one place without a long pause: "the pool on Sunday
afternoon", "the club, 1 to 3 in the morning". It is counted from times and from
what the captions say, with no model, so it is instant and the same each time.
The editor (a person, or the assistant) chooses among moments first and among
items second."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .models import AssetView

PAUSE_S = 20 * 60  # this long without a picture: another moment
MOVE_S = 5 * 60  # this long, and the place has changed: another moment
LONGEST_S = 2 * 3600  # a moment that goes on is cut where its longest pause is

_WORD = re.compile(r"[a-zà-ÿ]+")
_EMPTY = {"a", "an", "the", "at", "in", "on", "of", "and", "with", "or", "area", "outdoor", "indoor", "scene"}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _EMPTY and len(w) > 2}


def _at(v: AssetView) -> datetime | None:
    try:
        return datetime.fromisoformat(v.taken_at) if v.taken_at else None
    except ValueError:
        return None


@dataclass
class Moment:
    id: str
    day: str
    items: list[AssetView] = field(default_factory=list)

    @property
    def start(self) -> str:
        return self.items[0].taken_at or ""

    @property
    def end(self) -> str:
        return self.items[-1].taken_at or ""

    @property
    def photos(self) -> int:
        return sum(1 for v in self.items if v.kind == "photo")

    @property
    def clips(self) -> int:
        return sum(1 for v in self.items if v.kind == "video")

    @property
    def best(self) -> int:
        return max((v.score for v in self.items), default=0)

    def place(self) -> str:
        """The setting most of its items were given."""
        seen = Counter(v.describe.setting.strip().lower() for v in self.items if v.describe and v.describe.setting)
        return seen.most_common(1)[0][0] if seen else ""

    def shows(self, n: int = 6) -> list[str]:
        """What its items show, most frequent first."""
        tags = Counter(t.lower() for v in self.items if v.describe for t in v.describe.tags)
        return [t for t, _ in tags.most_common(n)]

    def said(self) -> int:
        return sum(1 for v in self.items if v.speaks)


def _place_words(items: list[AssetView]) -> set[str]:
    words: Counter[str] = Counter()
    for v in items:
        if v.describe and v.describe.setting:
            words.update(_words(v.describe.setting))
    return {w for w, n in words.items() if n >= max(1, len(items) // 4)}


def _split_long(items: list[AssetView]) -> list[list[AssetView]]:
    times = [_at(v) for v in items]
    if len(items) < 8 or not times[0] or not times[-1] or (times[-1] - times[0]).total_seconds() <= LONGEST_S:
        return [items]
    gaps = [(times[i + 1] - times[i]).total_seconds() for i in range(len(items) - 1)]  # type: ignore[operator]
    inner = range(3, len(items) - 4)  # leave something on both sides
    if not len(inner):
        return [items]
    cut = max(inner, key=lambda i: gaps[i])
    if gaps[cut] < 120:
        return [items]  # shot without a break: it is one thing
    return _split_long(items[: cut + 1]) + _split_long(items[cut + 1:])


def find(views: list[AssetView]) -> list[Moment]:
    """The moments of a library, in order. Items without a time of their own are left out."""
    timed = sorted((v for v in views if v.kind in ("photo", "video") and v.day and _at(v)
                    and v.time_precision == "second"), key=lambda v: (v.taken_at or "", v.label))
    groups: list[list[AssetView]] = []
    for v in timed:
        last = groups[-1] if groups else None
        new = last is None or last[-1].day != v.day
        if last and not new:
            gap = (_at(v) - _at(last[-1])).total_seconds()  # type: ignore[operator]
            here = _words(v.describe.setting) if v.describe and v.describe.setting else set()
            moved = bool(here) and len(last) >= 3 and not (here & _place_words(last[-8:]))
            new = gap >= PAUSE_S or (gap >= MOVE_S and moved)
        if new:
            groups.append([v])
        else:
            last.append(v)  # type: ignore[union-attr]
    parts = [part for group in groups for part in _split_long(group)]
    return [Moment(id=f"M{i + 1:02d}", day=part[0].day or "", items=part) for i, part in enumerate(parts)]
