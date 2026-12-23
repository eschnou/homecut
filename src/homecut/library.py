"""library.json: the facts about a project's footage, and how they are shown.

The library is derived (see `models.py`): it is loaded once, changed in memory by
the steps and written back atomically. Nothing in it is a decision; the marks live
in film.yaml and are joined in here, in `views`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import analysis, describe, scoring, speech
from .models import STEPS, Asset, AssetView, Film, Library, LibraryStats, Step, StepStatus
from .store import atomic_write

LIBRARY_FILE = "library.json"


def missing(asset: Asset, step: Step) -> bool:
    """The step never ran on this item, or an older version of it did."""
    if step == "previews":
        return asset.media is None or asset.media.v < analysis.MEDIA_V
    if step == "look":
        return asset.look is None or asset.look.v < analysis.LOOK_V
    if step == "speech":
        return asset.speech is None or asset.speech.v < speech.SPEECH_V
    return asset.describe is None or asset.describe.v < describe.DESCRIBE_V


def applies(asset: Asset, step: Step) -> bool:
    """Whether the step is run on this item at all. Speech: clips with sound. Describe:
    what somebody will look at first, so not the other takes of a picture and not the
    clip of a Live Photo (those can still be described when asked for by id)."""
    if step == "speech":
        return speech.wanted(asset)
    if step == "describe":
        return asset.group_best and asset.kind != "live"
    return True


def needs(asset: Asset, step: Step) -> bool:
    return applies(asset, step) and missing(asset, step)


def clear(asset: Asset, step: Step) -> None:
    """Forget the result of a step, so that it runs again."""
    setattr(asset, {"previews": "media"}.get(step, step), None)
    asset.errors.pop(step, None)


@dataclass
class LibraryStore:
    home: Path
    _cache: dict[str, Library] = field(default_factory=dict)

    def path(self, pid: str) -> Path:
        return self.home / pid / LIBRARY_FILE

    def load(self, pid: str) -> Library:
        lib = self._cache.get(pid)
        if lib is None:
            path = self.path(pid)
            lib = Library.model_validate_json(path.read_text()) if path.exists() else Library()
            self._cache[pid] = lib
        return lib

    def replace(self, pid: str, library: Library) -> None:
        self._cache[pid] = library
        self.save(pid)

    def save(self, pid: str) -> None:
        lib = self._cache.get(pid)
        if lib is not None and self.path(pid).parent.is_dir():
            atomic_write(self.path(pid), json.dumps(lib.model_dump(mode="json"), ensure_ascii=False, indent=1))

    def forget(self, pid: str) -> None:
        self._cache.pop(pid, None)


def speaks(asset: Asset, language: str = "") -> bool:
    """Whether somebody of the family speaks in the clip, as opposed to a song playing.

    The speech model writes down sung words as readily as spoken ones, and half a
    holiday is shot with music on. Two things tell them apart well enough: the
    language (when the film says which one the family speaks, a text in another
    one is a song) and, failing that, whether a beat runs through the clip."""
    s = asset.speech
    if s is None or len(s.text.split()) < 3:
        return False
    if language:
        return s.language == language.lower()[:2]
    return not s.music


def view(asset: Asset, film: Film, median_sharpness: float) -> AssetView:
    mark = film.marks.get(asset.id)
    talks = speaks(asset, film.brief.language)
    total, parts = scoring.score(asset, mark, median_sharpness, talks)
    return AssetView(
        **asset.model_dump(), score=total, score_parts=parts, pick=mark.pick if mark else None,
        note=mark.note if mark else "", speaks=talks, todo=[s for s in STEPS if needs(asset, s) and s not in asset.errors],
    )


def views(library: Library, film: Film, ids: list[str] | None = None) -> list[AssetView]:
    assets = list(library.assets.values())
    med = scoring.sharpness_median(assets)
    chosen = assets if ids is None else [library.assets[i] for i in ids if i in library.assets]
    return [view(a, film, med) for a in chosen]


def stats(library: Library, film: Film) -> LibraryStats:
    assets = list(library.assets.values())
    steps = []
    for step in STEPS:
        on = [a for a in assets if applies(a, step)]
        failed = sum(1 for a in on if step in a.errors)
        steps.append(StepStatus(step=step, total=len(on), failed=failed,
                                done=sum(1 for a in on if not needs(a, step) and step not in a.errors)))
    return LibraryStats(
        total=len(assets), photos=sum(1 for a in assets if a.kind == "photo"),
        videos=sum(1 for a in assets if a.kind in ("video", "animation")),
        video_s=round(sum(a.duration_s or 0 for a in assets if a.kind == "video"), 1),
        days=sorted({a.day for a in assets if a.day}), steps=steps, scanned_at=library.scanned_at,
        utc_offset_min=library.utc_offset_min, offset_from=library.offset_from,
        missing_sources=[s.path for s in film.sources if not Path(s.path).expanduser().is_dir()],
    )
