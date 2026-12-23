"""Reading a folder: what is found, when it was taken, how it is named."""

from __future__ import annotations

from datetime import datetime

from conftest import needs_ffmpeg, picture, save_photo

from homecut import ingest
from homecut.models import Film, Library, Source


def scanned(folder, library: Library | None = None, **kw) -> tuple[Library, dict]:
    film = Film(id="t", title="T", sources=[Source(id="s1", path=str(folder))])
    return ingest.scan(film, library or Library(), **kw)


def by_name(lib: Library) -> dict:
    return {a.name: a for a in lib.assets.values()}


def test_only_media_is_found(footage):
    names = {p.name for p in ingest.find_media(footage)}
    assert "notes.txt" not in names and ".hidden.jpg" not in names
    assert "PXL_20260613_081000000.jpg" in names


def test_name_time_knows_the_phones():
    t, kind = ingest.name_time("PXL_20260613_081000123.jpg")
    assert (t, kind) == (datetime(2026, 6, 13, 8, 10, 0), "utc")
    t, kind = ingest.name_time("20260613_183000.jpg")
    assert (t, kind) == (datetime(2026, 6, 13, 18, 30, 0), "local")
    t, kind = ingest.name_time("IMG-20260614-WA0003.jpg")
    assert t.date().isoformat() == "2026-06-14" and kind == "day"
    assert ingest.name_time("holiday.jpg") is None


def test_the_day_starts_at_five():
    assert ingest.day_of(datetime(2026, 6, 14, 2, 30)) == "2026-06-13"
    assert ingest.day_of(datetime(2026, 6, 14, 5, 0)) == "2026-06-14"


@needs_ffmpeg
def test_scan_dates_days_and_labels(footage):
    lib, summary = scanned(footage)
    a = by_name(lib)
    assert summary["added"] == len(a) == 10 and not summary["unreadable"]
    assert lib.utc_offset_min == 120 and lib.offset_from == "photos"

    # EXIF local time wins; a name in local time is taken as is; a name in UTC is shifted.
    assert a["PXL_20260613_081000000.jpg"].taken_at.startswith("2026-06-13T10:10:00")
    assert a["20260613_183000.jpg"].taken_at.startswith("2026-06-13T18:30:00")
    assert a["PXL_20260614_100000000.mp4"].taken_at.startswith("2026-06-14T12:00:00")
    assert a["PXL_20260614_003000000.jpg"].day == "2026-06-13"  # after midnight: still the evening before
    assert a["IMG-20260614-WA0003.jpg"].day == "2026-06-14"
    assert a["IMG-20260614-WA0003.jpg"].time_precision == "day"

    photos = sorted((x for x in a.values() if x.kind == "photo"), key=lambda x: x.label)
    assert [p.label for p in photos][:3] == ["P001", "P002", "P003"]
    assert photos[0].name == "PXL_20260613_081000000.jpg"  # labels follow time
    assert a["PXL_20260614_100000000.mp4"].label.startswith("V")
    assert a["PXL_20260614_100000000.mp4"].has_audio and a["PXL_20260614_100000000.mp4"].duration_s > 2.5
    assert a["PXL_20260613_081000000.jpg"].device == "Google Pixel 6 Pro"


@needs_ffmpeg
def test_live_photo_is_paired(footage):
    a = by_name(scanned(footage)[0])
    photo, clip = a["IMG_0007.JPG"], a["IMG_0007.MOV"]
    assert clip.kind == "live" and photo.kind == "photo"
    assert photo.pair == clip.id and clip.pair == photo.id


def test_rescan_keeps_what_is_known(footage):
    lib, _ = scanned(footage)
    first = by_name(lib)["PXL_20260613_120000000.jpg"]
    first.errors["look"] = "kept"  # stands in for analysis done on it
    label, ident = first.label, first.id

    # One file is renamed, one is removed, one is new.
    (footage / "PXL_20260613_120000000.jpg").rename(footage / "PXL_20260613_120000000~2.jpg")
    (footage / "PXL_20260614_090000000.jpg").unlink()
    save_photo(footage / "PXL_20260614_150000000.jpg", picture(99), "2026:06:14 17:00:00")

    lib, summary = scanned(footage, lib)
    a = by_name(lib)
    assert summary["added"] == 1 and summary["removed"] == 1
    moved = a["PXL_20260613_120000000~2.jpg"]
    assert (moved.id, moved.label) == (ident, label)  # same content: same item, same name to say
    assert moved.errors == {"look": "kept"} and moved.edited
    assert "PXL_20260614_090000000.jpg" not in a
    labels = [x.label for x in a.values()]
    assert len(labels) == len(set(labels))


def test_a_missing_folder_is_not_an_empty_library(footage, tmp_path):
    lib, _ = scanned(footage)
    count = len(lib.assets)
    lib, _ = scanned(tmp_path / "gone", lib)
    assert len(lib.assets) == count, "an unplugged disk must not wipe the analysis"


def _at(*times: str) -> list:
    from homecut.models import Asset

    items = []
    for i, t in enumerate(times):
        a = Asset(id=f"a{i}", label=f"P{i}", source="s", path=f"/x/{i}.jpg", name=f"{i}.jpg", kind="photo")
        a.taken_at, a.time_precision = t, "second"
        a.day = ingest.day_of(datetime.fromisoformat(t))
        items.append(a)
    ingest.settle_days(items)
    return [a.day for a in items]


def test_a_night_out_stays_with_its_evening():
    # A club night that runs past five in the morning is still Monday's night.
    night = _at("2026-06-15T20:48:00", "2026-06-16T00:32:00", "2026-06-16T03:54:00", "2026-06-16T04:16:00",
                "2026-06-16T05:05:00", "2026-06-16T05:42:00", "2026-06-16T06:32:00", "2026-06-16T15:00:00")
    assert night == ["2026-06-15"] * 7 + ["2026-06-16"]
    # Out again at two in the morning after a quiet evening: still the day before.
    assert _at("2026-06-15T19:00:00", "2026-06-16T02:00:00", "2026-06-16T02:30:00") == ["2026-06-15"] * 3
    # Up early is a new day: an hour without a picture is enough once it is past five.
    early = _at("2026-06-16T02:00:00", "2026-06-16T04:30:00", "2026-06-16T06:00:00", "2026-06-16T07:30:00")
    assert early == ["2026-06-15", "2026-06-15", "2026-06-16", "2026-06-16"]
    # And nobody's night lasts past noon.
    hours = [f"2026-06-16T{h:02d}:{m:02d}:00" for h in range(4, 14) for m in (0, 30)]
    assert _at(*hours)[-1] == "2026-06-16" and _at(*hours)[0] == "2026-06-15"
