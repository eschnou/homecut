"""Scanning the source folders: what is there, when and with what it was shot.

Family footage comes from several phones and messengers at once, and each writes
the time differently:

| From | Photos | Videos |
| --- | --- | --- |
| Any camera | EXIF `DateTimeOriginal` (local time) | container `creation_time` (UTC) |
| Pixel | `PXL_20260613_170135102…` is UTC | the same |
| Samsung and most Android phones | `20260613_205303.jpg` is local time | the same |
| WhatsApp | `IMG-20260615-WA0003.jpg`: the day only | `VID-…-WA…`: the day only |

Everything is brought to the local time of the place (`utc_offset_min`, read from
the photos' own EXIF offset when the film does not set it), so material from
different phones sorts into one timeline. An item whose time is only known to the
day, or guessed from the file date, says so (`time_precision`).

A day runs until 5 in the morning: a clip shot at 01:30 belongs to the evening
before, which is how people remember it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import ExifTags, Image, UnidentifiedImageError

from .models import Asset, Film, Library

try:  # HEIC from iPhones
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover - a dependency of the project
    pillow_heif = None

log = logging.getLogger("homecut.ingest")

PHOTO_EXT = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".webp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mts", ".3gp", ".webm"}
ANIMATION_EXT = {".gif"}
DAY_STARTS_AT_H = 5
LIVE_MAX_S = 6.0
FINGERPRINT_BYTES = 256 * 1024

_PXL = re.compile(r"^PXL_(\d{8})_(\d{6})(\d{3})?")
_LOCAL = re.compile(r"^(?:IMG_|VID_)?(\d{8})_(\d{6})")
_WHATSAPP = re.compile(r"^(?:IMG|VID)-(\d{8})-WA(\d+)")
_EDITED = re.compile(r"(~\d+|-copied-media|_exported_|\(\d+\))", re.IGNORECASE)

Progress = Callable[[float, str], None]


def media_kind(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in PHOTO_EXT:
        return "photo"
    if ext in VIDEO_EXT:
        return "video"
    if ext in ANIMATION_EXT:
        return "animation"
    return None


def find_media(folder: Path) -> list[Path]:
    """Every photo and video under `folder`, skipping hidden folders and the ones
    this kind of tool writes next to footage (`_film`, `_cache`…)."""
    out: list[Path] = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "_")))
        for name in sorted(files):
            if name.startswith("."):
                continue
            p = Path(root) / name
            if media_kind(p):
                out.append(p)
    return out


def fingerprint(path: Path, size: int) -> str:
    """Identity of a file's content without reading all of it: its size and its
    first and last 256 KB. The same clip found in two folders gets the same id."""
    h = hashlib.sha1(str(size).encode(), usedforsecurity=False)
    with path.open("rb") as f:
        h.update(f.read(FINGERPRINT_BYTES))
        if size > 2 * FINGERPRINT_BYTES:
            f.seek(size - FINGERPRINT_BYTES)
            h.update(f.read(FINGERPRINT_BYTES))
    return h.hexdigest()


# ───────────────────────────── reading one file ─────────────────────────────


def _exif_time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.strptime(str(text).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def _offset_min(text: str | None) -> int | None:
    m = re.match(r"^([+-])(\d{2}):?(\d{2})$", str(text or "").strip())
    if not m:
        return None
    return (1 if m.group(1) == "+" else -1) * (int(m.group(2)) * 60 + int(m.group(3)))


def _dms(value, ref: str | None) -> float | None:
    try:
        d, m, s = (float(x) for x in value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    deg = d + m / 60 + s / 3600
    return -deg if ref in ("S", "W") else deg


def read_photo(path: Path) -> dict:
    """{width, height (upright), device, exif_time, exif_offset_min, gps} of a picture."""
    info: dict = {}
    try:
        with Image.open(path) as im:
            w, h = im.size
            exif = im.getexif()
    except (OSError, UnidentifiedImageError, ValueError) as e:
        raise ValueError(f"cannot read picture: {e}") from e
    if exif.get(ExifTags.Base.Orientation) in (5, 6, 7, 8):
        w, h = h, w
    info["width"], info["height"] = w, h
    make = str(exif.get(ExifTags.Base.Make) or "").strip()
    model = str(exif.get(ExifTags.Base.Model) or "").strip()
    info["device"] = model if model.lower().startswith(make.lower()) else f"{make} {model}".strip()
    try:
        sub = exif.get_ifd(ExifTags.IFD.Exif)
    except (KeyError, ValueError):
        sub = {}
    info["exif_time"] = _exif_time(sub.get(ExifTags.Base.DateTimeOriginal)) or _exif_time(
        sub.get(ExifTags.Base.DateTimeDigitized)
    )
    info["exif_offset_min"] = _offset_min(sub.get(ExifTags.Base.OffsetTimeOriginal)) if info["exif_time"] else None
    try:
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    except (KeyError, ValueError):
        gps = {}
    lat = _dms(gps.get(ExifTags.GPS.GPSLatitude), gps.get(ExifTags.GPS.GPSLatitudeRef))
    lon = _dms(gps.get(ExifTags.GPS.GPSLongitude), gps.get(ExifTags.GPS.GPSLongitudeRef))
    if lat is not None and lon is not None and (lat or lon):
        info["gps"] = (round(lat, 5), round(lon, 5))
    return info


def _rate(text: str | None) -> float | None:
    try:
        num, _, den = (text or "").partition("/")
        value = float(num) / float(den or 1)
        return round(value, 3) if 0 < value < 1000 else None
    except (ValueError, ZeroDivisionError):
        return None


def read_video(path: Path) -> dict:
    """{width, height (upright), duration_s, fps, codec, hdr, has_audio, device,
    utc_time, local_time, gps} of a clip or a GIF, from ffprobe."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=False,
    )
    if out.returncode != 0:
        raise ValueError(f"cannot read video: {out.stderr.strip()[-200:]}")
    data = json.loads(out.stdout or "{}")
    fmt = data.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    info: dict = {"has_audio": False}
    for s in data.get("streams", []):
        if s.get("codec_type") == "audio":
            info["has_audio"] = True
        if s.get("codec_type") != "video" or "width" in info:
            continue
        w, h = int(s.get("width") or 0), int(s.get("height") or 0)
        rotation = 0
        for side in s.get("side_data_list") or []:
            if "rotation" in side:
                rotation = int(float(side["rotation"]))
        if abs(rotation) % 180 == 90:
            w, h = h, w
        info.update(width=w, height=h, codec=s.get("codec_name") or "")
        info["fps"] = _rate(s.get("avg_frame_rate")) or _rate(s.get("r_frame_rate"))
        info["hdr"] = s.get("color_transfer") in ("smpte2084", "arib-std-b67")
        if s.get("duration") and "duration_s" not in info:
            info["duration_s"] = float(s["duration"])
    if fmt.get("duration"):
        info["duration_s"] = float(fmt["duration"])
    if "width" not in info:
        raise ValueError("no picture in this file")
    make = tags.get("com.apple.quicktime.make") or tags.get("make") or ""
    model = tags.get("com.apple.quicktime.model") or tags.get("model") or ""
    info["device"] = model if model.lower().startswith(make.lower()) else f"{make} {model}".strip()
    apple = tags.get("com.apple.quicktime.creationdate")
    if apple:
        try:  # "2026-06-13T21:36:11+0200": local time with its own offset
            info["local_time"] = datetime.fromisoformat(apple).replace(tzinfo=None)
        except ValueError:
            pass
    created = tags.get("creation_time")
    if created:
        try:
            t = datetime.fromisoformat(created).astimezone(UTC).replace(tzinfo=None)
            if t.year > 1990:  # cameras without a clock write 1904 or 1970
                info["utc_time"] = t
        except ValueError:
            pass
    loc = tags.get("location") or tags.get("com.apple.quicktime.location.iso6709") or ""
    m = re.match(r"^([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", loc)
    if m and (float(m.group(1)) or float(m.group(2))):
        info["gps"] = (round(float(m.group(1)), 5), round(float(m.group(2)), 5))
    return info


def device_from_name(name: str) -> str:
    if _PXL.match(name):
        return "Pixel"
    if _WHATSAPP.match(name):
        return "WhatsApp"
    if re.match(r"^IMG_\d{4}\.", name):
        return "iPhone"
    return ""


def name_time(name: str) -> tuple[datetime, str] | None:
    """(time, 'utc' | 'local' | 'day') read from a file name, or None."""
    m = _PXL.match(name)
    if m:
        try:
            return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"), "utc"
        except ValueError:
            return None
    m = _WHATSAPP.match(name)
    if m:
        try:  # midday, in the order WhatsApp numbered them
            day = datetime.strptime(m.group(1), "%Y%m%d")
            return day + timedelta(hours=12, seconds=int(m.group(2)) % 3600), "day"
        except ValueError:
            return None
    m = _LOCAL.match(name)
    if m:
        try:
            return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"), "local"
        except ValueError:
            return None
    return None


def day_of(taken: datetime) -> str:
    return (taken - timedelta(hours=DAY_STARTS_AT_H)).date().isoformat()


def system_offset_min(at: datetime | None = None) -> int:
    stamp = (at or datetime.now()).timestamp()
    return round((datetime.fromtimestamp(stamp) - datetime.fromtimestamp(stamp, UTC).replace(tzinfo=None))
                     .total_seconds() / 60)


# ───────────────────────────── the scan ─────────────────────────────


class _Found:
    """One file during a scan, before its time is settled."""

    def __init__(self, asset: Asset):
        self.asset = asset
        self.utc: datetime | None = None
        self.local: datetime | None = None
        self.local_from: str = ""
        self.exif_offset: int | None = None
        self.day_only: datetime | None = None
        self.new = True


def _probe(path: Path, kind: str, source_id: str, st: os.stat_result) -> _Found:
    fp = fingerprint(path, st.st_size)
    asset = Asset(
        id="a" + fp[:10], label="", kind=kind, path=str(path), name=path.name, source=source_id,  # type: ignore[arg-type]
        size_bytes=st.st_size, mtime_ns=st.st_mtime_ns, edited=bool(_EDITED.search(path.stem)),
    )
    found = _Found(asset)
    if kind == "photo":
        info = read_photo(path)
        if info.get("exif_time"):
            found.local, found.local_from = info["exif_time"], "exif"
            found.exif_offset = info.get("exif_offset_min")
        asset.motion_photo = ".MP." in path.name
    else:
        info = read_video(path)
        asset.duration_s = round(info["duration_s"], 3) if info.get("duration_s") else None
        asset.fps, asset.codec = info.get("fps"), info.get("codec", "")
        asset.hdr, asset.has_audio = bool(info.get("hdr")), bool(info.get("has_audio"))
        if info.get("local_time"):
            found.local, found.local_from = info["local_time"], "container"
        found.utc = info.get("utc_time")
    asset.width, asset.height = info["width"], info["height"]
    ratio = asset.width / asset.height if asset.height else 1
    asset.orientation = "square" if 0.95 < ratio < 1.05 else ("landscape" if ratio > 1 else "portrait")
    asset.device = info.get("device") or device_from_name(path.name)
    asset.gps = info.get("gps")
    named = name_time(path.name)
    if named and not found.local:
        t, zone = named
        if zone == "utc":
            found.utc, found.local_from = t, "name"  # the name is the start; the container often the end
        elif zone == "local":
            found.local, found.local_from = t, "name"
        else:
            found.day_only = t
    return found


def detect_offset(found: list[_Found]) -> tuple[int, str]:
    """Minutes from UTC of the footage's local time, and where that came from."""
    offsets = Counter(f.exif_offset for f in found if f.exif_offset is not None)
    if offsets:
        return offsets.most_common(1)[0][0], "photos"
    # A file named in local time whose container holds UTC gives the offset too.
    diffs: Counter[int] = Counter()
    for f in found:
        if f.local and f.local_from == "name" and f.utc:
            diffs[round((f.local - f.utc).total_seconds() / 1800) * 30] += 1
    if diffs:
        return diffs.most_common(1)[0][0], "file names"
    return system_offset_min(), "this Mac"


_OFFSET_RANK = {"photos": 3, "file names": 2, "this Mac": 1, "": 0}


def _settle_time(f: _Found, offset_min: int) -> None:
    a = f.asset
    if f.local:
        a.taken_at, a.time_from, a.time_precision = f.local.isoformat(), f.local_from, "second"  # type: ignore[assignment]
    elif f.utc:
        local = f.utc + timedelta(minutes=offset_min)
        a.taken_at, a.time_precision = local.isoformat(), "second"
        a.time_from = "name" if f.local_from == "name" else "container"
    elif f.day_only:
        a.taken_at, a.time_from, a.time_precision = f.day_only.isoformat(), "name", "day"
    else:
        a.taken_at = datetime.fromtimestamp(a.mtime_ns / 1e9).replace(microsecond=0).isoformat()
        a.time_from, a.time_precision = "file", "guess"
    a.day = day_of(datetime.fromisoformat(a.taken_at))


OUTING_PAUSE_H = 3  # a pause this long ends an outing; what comes after is a new one
MORNING_PAUSE_H = 1  # past the hour a day usually starts, a shorter pause is enough


def settle_days(assets: list[Asset]) -> None:
    """A night out stays with the evening it began in, however late it ends.

    An hour on the clock cannot say where a day ends: a club night runs past five,
    six, seven. So items are taken in order, and while they follow each other
    without a pause they are one outing and belong to the day it started on. A
    pause is three hours; once it is past five in the morning an hour is enough,
    so that someone up early is not counted with the night before. By noon it is
    the next day, whatever happened."""
    timed = sorted((a for a in assets if a.taken_at and a.time_precision == "second"), key=lambda a: a.taken_at or "")
    began: datetime | None = None
    before: datetime | None = None
    for a in timed:
        at = datetime.fromisoformat(a.taken_at or "")
        if began is None or before is None:
            began = at
        else:
            day_ends = datetime.fromisoformat(day_of(began)) + timedelta(days=1, hours=DAY_STARTS_AT_H)
            pause = MORNING_PAUSE_H if at >= day_ends else OUTING_PAUSE_H
            if at - before >= timedelta(hours=pause) or at >= day_ends + timedelta(hours=12 - DAY_STARTS_AT_H):
                began = at
        a.day = day_of(began)
        before = at


def _undate_strays(assets: list[Asset]) -> None:
    """A file with no time of its own gets its file date as a guess, but only when
    that falls within the days of the rest: a file date is usually the day of the
    download or the copy. Otherwise the item is undated and sorts last."""
    days = sorted(a.day for a in assets if a.day and a.time_precision != "guess")
    for a in assets:
        if a.time_precision == "guess" and a.day and (not days or not days[0] <= a.day <= days[-1]):
            a.taken_at, a.day = None, None


def pair_live_photos(assets: list[Asset]) -> None:
    """An iPhone Live Photo is a picture and a clip of a few seconds with the same
    name. The clip becomes `live`: it stays with its picture instead of showing up
    as a video of its own."""
    by_stem: dict[tuple[str, str], list[Asset]] = {}
    for a in assets:
        p = Path(a.path)
        by_stem.setdefault((str(p.parent), p.stem.lower()), []).append(a)
    for group in by_stem.values():
        photos = [a for a in group if a.kind == "photo"]
        clips = [a for a in group if a.kind in ("video", "live") and (a.duration_s or 99) <= LIVE_MAX_S]
        if len(photos) == 1 and len(clips) == 1:
            photo, clip = photos[0], clips[0]
            clip.kind, clip.pair, photo.pair = "live", photo.id, clip.id
            if photo.taken_at and clip.time_from != "exif":
                clip.taken_at, clip.day = photo.taken_at, photo.day
                clip.time_from, clip.time_precision = photo.time_from, photo.time_precision


def sort_key(a: Asset) -> tuple[str, str]:
    return (a.taken_at or "9999", a.name)


def scan(
    film: Film, library: Library, progress: Progress | None = None, *, force: bool = False
) -> tuple[Library, dict]:
    """Bring `library` in line with the folders of `film.sources`.

    A file already known (same path, size and modification time) is not read again
    and keeps its analysis. A file that moved keeps its analysis too, because its
    id comes from its content. Items whose file is gone are dropped. `force` reads
    every file again (after the local time of the film was changed).
    Returns the library and {added, removed, kept, unreadable: [names]}.
    """
    known = {a.path: a for a in library.assets.values()}
    by_id = dict(library.assets)
    files: list[tuple[Path, str]] = []
    missing: list[str] = []
    for src in film.sources:
        folder = Path(src.path).expanduser()
        if not folder.is_dir():
            missing.append(src.path)
            continue
        files += [(p, src.id) for p in find_media(folder)]
    found: list[_Found] = []
    unreadable: list[str] = []
    seen: set[str] = set()
    started = time.monotonic()
    # A folder that is not there (a disk not plugged in) says nothing about its files:
    # what is known about them stays until the folder is back or taken off the film.
    away = {s.id for s in film.sources if s.path in missing}
    for old in library.assets.values():
        if old.source in away:
            seen.add(old.id)
            kept = _Found(old)
            kept.new = False
            found.append(kept)
    for i, (path, source_id) in enumerate(files):
        if progress and (i % 10 == 0 or i == len(files) - 1):
            progress((i + 1) / max(1, len(files)), f"Reading {i + 1} of {len(files)}")
        try:
            st = path.stat()
        except OSError:
            continue
        old = known.get(str(path))
        if old and not force and old.size_bytes == st.st_size and old.mtime_ns == st.st_mtime_ns:
            if old.id not in seen:
                seen.add(old.id)
                old.source = source_id
                f = _Found(old)
                f.new = False
                found.append(f)
            continue
        try:
            f = _probe(path, media_kind(path) or "photo", source_id, st)
        except ValueError as e:
            log.warning("skipping %s: %s", path.name, e)
            unreadable.append(path.name)
            continue
        if f.asset.id in seen:
            continue  # the same content twice in the sources
        seen.add(f.asset.id)
        moved = by_id.get(f.asset.id)
        if moved is not None:  # same content at a new place: keep what is known about it
            for field in ("label", "media", "look", "speech", "describe", "errors", "group", "group_size",
                          "group_best"):
                setattr(f.asset, field, getattr(moved, field))
        found.append(f)

    fresh = [f for f in found if f.new]
    offset, offset_from = library.utc_offset_min, library.offset_from
    if film.brief.utc_offset_min is not None:
        offset, offset_from = film.brief.utc_offset_min, "the film's settings"
    elif fresh:
        detected, source = detect_offset(fresh)
        if _OFFSET_RANK[source] >= _OFFSET_RANK.get(offset_from, 0):
            offset, offset_from = detected, source
    elif not offset_from:
        offset, offset_from = system_offset_min(), "this Mac"
    for f in fresh:
        _settle_time(f, offset)
    assets = [f.asset for f in found]
    _undate_strays(assets)
    for a in assets:
        a.pair = None if a.pair not in seen else a.pair
    pair_live_photos(assets)
    settle_days(assets)

    counters = dict(library.counters)
    for a in sorted((a for a in assets if not a.label), key=sort_key):
        prefix = "P" if a.kind == "photo" else "V"
        counters[prefix] = counters.get(prefix, 0) + 1
        a.label = f"{prefix}{counters[prefix]:03d}"
    assets.sort(key=sort_key)
    result = Library(
        version=library.version, utc_offset_min=offset, offset_from=offset_from, counters=counters,
        scanned_at=time.time(), assets={a.id: a for a in assets},
    )
    summary = {
        "added": sum(1 for f in found if f.new and f.asset.id not in by_id),
        "removed": len(set(by_id) - seen),
        "kept": sum(1 for f in found if not f.new),
        "unreadable": unreadable,
        "missing_sources": missing,
        "seconds": round(time.monotonic() - started, 1),
    }
    return result, summary
