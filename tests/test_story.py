"""The brief's suggestions, the first cut, and changing a cut shot by shot."""

from __future__ import annotations

import pytest
from conftest import needs_ffmpeg

from homecut import story
from homecut.models import AssetView, Brief, Describe, Film, Look, Media, Segment, Speech
from homecut.ops import OpError


def item(i: int, kind: str, day: int, minute: int, score: int, **kw) -> AssetView:
    """A library item as the story sees it. Photos get hashes far apart from each other."""
    return AssetView(
        id=f"a{i}", label=f"{'P' if kind == 'photo' else 'V'}{i:03d}", kind=kind, path=f"/{i}", name=str(i),
        source="s", taken_at=f"2026-06-{day:02d}T10:{minute:02d}:00", time_precision="second", day=f"2026-06-{day:02d}",
        duration_s=None if kind == "photo" else kw.pop("length", 20.0), media=Media(thumb="t", preview="p"),
        look=Look(brightness=120, dhash=f"{(i * 0x9E3779B97F4A7C15) % 2**64:016x}"), group_best=True,
        describe=Describe(caption="x", interest=3), score=score, has_audio=kind == "video", **kw)


def trip() -> list[AssetView]:
    """Two days: the first rich (20 photos, 6 clips), the second thin (4 photos, 1 clip)."""
    views = [item(i, "photo", 13, i * 2, 60 + i * 2) for i in range(1, 21)]
    views += [item(30 + i, "video", 13, i * 9, 70 + i * 3) for i in range(6)]
    views += [item(50 + i, "photo", 14, i * 3, 72) for i in range(4)]
    views += [item(60, "video", 14, 30, 80)]
    return views


def cut(views, **brief) -> tuple[story.Story, dict]:
    film = Film(id="t", brief=Brief(**brief))
    return story.first_cut(film, views), {v.id: v for v in views}


def test_the_cut_respects_the_length_and_keeps_every_day():
    for seconds in (60, 90, 180):
        made, _ = cut(trip(), duration_s=seconds, material="mix_photos")
        assert [s.title for s in made.sections] == ["Saturday 13 June", "Sunday 14 June"]
        assert made.duration("picture") <= seconds * 1.12, (seconds, made.duration("picture"))
    made, by = cut(trip(), duration_s=60, material="mix_photos")
    assert made.duration("picture") >= 50
    first, second = made.sections
    assert sum(s.duration for s in first.shots) > sum(s.duration for s in second.shots), "the fuller day gets more time"
    order = [by[s.asset].taken_at for s in first.shots if s.asset]
    assert order == sorted(order), "within a day, things happen in the order they were shot"


def test_material_decides_what_it_is_made_of():
    kinds = lambda made, by: {by[s.asset].kind for s in made.pictures()}
    assert kinds(*cut(trip(), duration_s=60, material="photos")) == {"photo"}
    assert kinds(*cut(trip(), duration_s=30, material="videos")) == {"video"}
    made, by = cut(trip(), duration_s=60, material="mix_videos")
    clip_s = sum(s.duration for s in made.pictures() if by[s.asset].kind == "video")
    assert 0.45 * made.duration("picture") <= clip_s <= 0.8 * made.duration("picture")
    assert all(s.sound == (by[s.asset].kind == "video") for s in made.pictures())


def test_the_best_come_first_and_dropped_never():
    views = trip()
    views[0].pick, views[0].score = "drop", 0          # the user dropped P001
    views[1].pick, views[1].score = "keep", 100        # and kept P002, the weakest but one
    made, by = cut(views, duration_s=30, material="photos", shape="best")
    labels = [by[s.asset].label for s in made.pictures()]
    assert "P001" not in labels and "P002" in labels and "P020" in labels
    assert len(made.sections) == 1 and made.sections[0].title == ""


def test_framing_keeps_one_way_of_holding_the_phone():
    views = trip()
    for i, v in enumerate(views):
        v.orientation = "portrait" if i % 3 == 0 else "landscape"
    views[3].pick, views[3].score = "keep", 100  # an upright one the user kept
    made, by = cut(views, duration_s=60, material="mix_photos", framing="landscape")
    upright = [by[s.asset].label for s in made.pictures() if by[s.asset].orientation == "portrait"]
    assert upright == [views[3].label], "only landscape, except what the user insisted on"
    made, by = cut(views, duration_s=30, material="mix_photos", framing="portrait")
    assert {by[s.asset].orientation for s in made.pictures()} == {"portrait"}
    assert story.advice(views).framing == "any", "a third upright is too many to leave out"
    for v in views[1:]:
        v.orientation = "landscape"
    assert story.advice(views).framing == "landscape"


def test_one_moment_is_shown_once():
    views = [item(1, "photo", 13, 0, 80), item(2, "photo", 13, 0, 79), item(3, "photo", 13, 30, 60)]
    views[1].taken_at = "2026-06-13T10:00:08"  # eight seconds after the first: the same moment
    made, by = cut(views, duration_s=10, material="photos", shape="best")
    assert [by[s.asset].label for s in made.pictures()] == ["P001", "P003"]


def test_a_clip_is_cut_where_someone_speaks():
    quiet = item(1, "video", 13, 0, 80, length=30.0)
    assert story.window(quiet, 5.0) == (9.0, 5.0), "a third of the way in, away from the shaky ends"
    talk = item(2, "video", 13, 5, 80, length=30.0, speaks=True,
                speech=Speech(language="fr", text="Regarde la mer", segments=[Segment(start=12.0, end=14.5, text="x")]))
    start, duration = story.window(talk, 4.0)
    assert start == 11.6 and start + duration >= 14.5
    short = item(3, "video", 13, 9, 80, length=2.0)
    assert story.window(short, 5.0) == (0.0, 2.0)


def test_advice_follows_the_library():
    a = story.advice(trip())
    assert a.shape == "days" or a.duration_s <= 90
    assert a.material == "mix_photos" and "photos" in a.reasons["material"]
    assert set(a.reasons) == {"length", "material", "sound", "shape", "framing"} and a.duration_s in a.lengths
    only_photos = [v for v in trip() if v.kind == "photo"]
    a = story.advice(only_photos)
    assert (a.material, a.sound) == ("photos", "music")
    assert story.advice([]).duration_s == 60


@needs_ffmpeg
async def test_from_brief_to_cut_and_shot_edits(studio, footage):
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle(60)
    assert studio.advice(pid).days == 2
    with pytest.raises(OpError, match="no cut yet"):
        studio.apply_op(pid, "remove_shots", {"ids": ["x"]})

    studio.apply_op(pid, "update_brief", {"duration_s": 20, "material": "mix_videos", "settled": True})
    film = studio.draft_story(pid)["view"]["film"]
    assert film["brief"]["settled"] and len(film["story"]["sections"]) == 2
    every = [s for sec in film["story"]["sections"] for s in sec["shots"]]
    assert [s["title"] for s in every if s["title"]] == [sec["title"] for sec in film["story"]["sections"]]
    assert all(sec["shots"][0]["title"] for sec in film["story"]["sections"]), "each day opens with its title"
    shots = [s for s in every if s["asset"]]
    assets = {a.id: a for a in studio.library(pid)}
    clip = next(s for s in shots if assets[s["asset"]].kind == "video")
    assert clip["sound"] and clip["start"] + clip["duration"] <= assets[clip["asset"]].duration_s + 0.01
    assert not any(assets[s["asset"]].kind == "live" for s in shots), "a Live Photo's clip is not a shot of its own"

    # Trimming past the end of the clip is brought back inside it.
    film = studio.apply_op(pid, "update_shot", {"id": clip["id"], "start": 2.5, "duration": 30, "sound": False})["view"]["film"]
    trimmed = next(s for sec in film["story"]["sections"] for s in sec["shots"] if s["id"] == clip["id"])
    assert trimmed["start"] + trimmed["duration"] <= assets[clip["asset"]].duration_s + 0.01 and not trimmed["sound"]

    first, last = shots[0], shots[-1]
    first_title = every[0]["id"]
    film = studio.apply_op(pid, "move_shot", {"id": last["id"], "before": first["id"]})["view"]["film"]
    assert [s["id"] for s in film["story"]["sections"][0]["shots"]][:2] == [first_title, last["id"]]
    film = studio.apply_op(pid, "remove_shots", {"ids": [last["id"]]})["view"]["film"]
    assert last["id"] not in [s["id"] for sec in film["story"]["sections"] for s in sec["shots"]]
    out = studio.apply_op(pid, "add_shot", {"asset": last["asset"], "after": first["id"]})
    added = next(s for sec in out["view"]["film"]["story"]["sections"] for s in sec["shots"] if s["id"] == out["data"]["shot"])
    assert added["asset"] == last["asset"] and added["duration"] > 0

    out = studio.apply_op(pid, "add_shot", {"asset": last["asset"], "before": first["id"]})
    ids = [s["id"] for s in out["view"]["film"]["story"]["sections"][0]["shots"]]
    assert ids.index(out["data"]["shot"]) == ids.index(first["id"]) - 1, "dropped in front of a shot, it lands there"
    studio.apply_op(pid, "remove_shots", {"ids": [out["data"]["shot"]]})

    # Added with no place given, an item goes where it belongs in time.
    out = studio.apply_op(pid, "remove_shots", {"ids": [added["id"]]})
    out = studio.apply_op(pid, "add_shot", {"asset": last["asset"]})
    order = [assets[s["asset"]].taken_at for sec in out["view"]["film"]["story"]["sections"] for s in sec["shots"] if s["asset"]
             if s["id"] != last["id"]]
    assert order == sorted(order), order

    with pytest.raises(OpError, match="No library item"):
        studio.apply_op(pid, "add_shot", {"asset": "nope"})
    with pytest.raises(OpError, match="No shot"):
        studio.apply_op(pid, "update_shot", {"id": "nope", "duration": 2})

    # A new first cut is one step: undo brings the edited cut back.
    before = studio.view(pid).film.story.model_dump()
    studio.draft_story(pid)
    assert studio.undo(pid).film.story.model_dump() == before


async def test_another_item_takes_a_shots_place(studio, footage):
    view = studio.create_project("Trip", str(footage))
    pid = view.film.id
    await studio.jobs.wait_idle()
    items = studio.library(pid)
    photo = next(v for v in items if v.kind == "photo")
    clip = next(v for v in items if v.kind == "video")
    studio.apply_op(pid, "set_story", {"sections": [{"title": "", "shots": [{"asset": clip.id, "duration": 1.5}]}]})
    shot = studio.view(pid).film.story.pictures()[0]
    studio.apply_op(pid, "update_shot", {"id": shot.id, "asset": photo.id})
    now = studio.view(pid).film.story.pictures()[0]
    assert (now.id, now.asset, now.start, now.sound, now.duration) == (shot.id, photo.id, 0.0, False, 1.5)
    studio.apply_op(pid, "update_shot", {"id": shot.id, "asset": clip.id})
    back = studio.view(pid).film.story.pictures()[0]
    assert back.asset == clip.id and back.sound is True, "a clip in a photo's place is heard"
    assert back.start + back.duration <= (clip.duration_s or 0) + 0.01


async def test_shots_of_files_taken_away_are_mended_one_at_a_time(studio, footage):
    """Two files of the cut are gone: what is wrong in one shot does not stand in the way of mending another."""
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle(60)
    photos = [v for v in studio.library(pid) if v.kind == "photo"][:3]
    studio.apply_op(pid, "set_story", {"sections": [{"title": "", "shots": [{"asset": p.id, "duration": 2} for p in photos]}]})
    for gone in photos[:2]:
        (footage / gone.name).unlink()
    studio.analyse(pid, ["scan"])
    await studio.jobs.wait_idle(60)
    first, second, _ = studio.view(pid).film.story.pictures()
    with pytest.raises(OpError, match="No library item"):
        studio.apply_op(pid, "update_shot", {"id": second.id, "asset": first.asset})  # a gone item does not spread
    studio.apply_op(pid, "update_shot", {"id": first.id, "asset": photos[2].id})
    studio.apply_op(pid, "remove_shots", {"ids": [second.id]})
    assert [s.asset for s in studio.view(pid).film.story.pictures()] == [photos[2].id, photos[2].id]
    with pytest.raises(OpError, match="No library item"):
        studio.apply_op(pid, "update_shot", {"id": first.id, "asset": photos[0].id})


async def test_a_clip_added_later_follows_the_sound_plan(studio, footage):
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle()
    items = studio.library(pid)
    photo = next(v for v in items if v.kind == "photo")
    clip = next(v for v in items if v.kind == "video" and v.has_audio)
    studio.apply_op(pid, "set_story", {"sections": [{"title": "", "shots": [{"asset": photo.id, "duration": 2}]}]})
    for plan, heard in (("music", False), ("live", True)):
        studio.apply_op(pid, "update_brief", {"sound": plan})
        shot = studio.apply_op(pid, "add_shot", {"asset": clip.id})["data"]["shot"]
        assert next(s for s in studio.view(pid).film.story.shots() if s.id == shot).sound is heard, plan


async def test_titles_are_shots_like_the_others(studio, footage):
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle(60)
    studio.apply_op(pid, "update_brief", {"duration_s": 20, "settled": True})
    studio.draft_story(pid)
    film = studio.view(pid).film
    first, second = film.story.sections
    opening = first.shots[0]
    assert opening.title == first.title and opening.asset == "" and not opening.sound

    # Its words change, it moves, it goes: the same ops as any shot.
    studio.apply_op(pid, "update_shot", {"id": opening.id, "title": "Summer\nthe first night", "duration": 4})
    studio.apply_op(pid, "move_shot", {"id": opening.id, "before": first.shots[2].id})
    now = studio.view(pid).film.story.sections[0].shots
    assert [s.id for s in now[:3]] == [first.shots[1].id, opening.id, first.shots[2].id]
    assert now[1].title == "Summer\nthe first night" and now[1].duration == 4
    with pytest.raises(OpError, match="words and a length"):
        studio.apply_op(pid, "update_shot", {"id": opening.id, "asset": first.shots[1].asset})
    with pytest.raises(OpError, match="not a title"):
        studio.apply_op(pid, "update_shot", {"id": first.shots[1].id, "title": "x"})
    studio.apply_op(pid, "remove_shots", {"ids": [opening.id]})
    assert opening.id not in [s.id for s in studio.view(pid).film.story.shots()]

    # A new one, anywhere.
    out = studio.apply_op(pid, "add_title", {"text": "The end", "after": second.shots[-1].id})
    last = studio.view(pid).film.story.shots()[-1]
    assert last.id == out["data"]["shot"] and last.title == "The end" and last.duration == 2.5
    assert studio.view(pid).film.story.sections[1].shots[0].title == second.title, "the other titles stay"

    # The second day was still the first night: its title goes, and the two chapters become one.
    studio.apply_op(pid, "remove_shots", {"ids": [second.shots[0].id]})
    joined = studio.apply_op(pid, "join_section", {"id": second.id})["view"]["film"]["story"]["sections"]
    assert len(joined) == 1 and joined[0]["shots"][-1]["title"] == "The end"
    with pytest.raises(OpError, match="none before it"):
        studio.apply_op(pid, "join_section", {"id": first.id})
    third = joined[0]["shots"][2]["id"]
    parts = studio.apply_op(pid, "split_section", {"shot": third, "title": "Later"})["view"]["film"]["story"]["sections"]
    assert [len(p["shots"]) for p in parts] == [2, len(joined[0]["shots"]) - 2] and parts[1]["shots"][0]["id"] == third
    with pytest.raises(OpError, match="already starts"):
        studio.apply_op(pid, "split_section", {"shot": third})

    # How titles look is the film's, one look for all.
    from homecut import titles

    name = titles.available()[-1]["name"] if titles.available() else None
    if name:
        look = studio.apply_op(pid, "update_titles", {"font": name, "size": 11, "upper": True, "on": "black"})
        assert look["view"]["film"]["titles"] | {"font": name, "size": 11.0, "upper": True, "on": "black"} == look["view"]["film"]["titles"]
    with pytest.raises(OpError, match="no font"):
        studio.apply_op(pid, "update_titles", {"font": "Comic Neue"})
    with pytest.raises(OpError):
        studio.apply_op(pid, "update_titles", {"color": "red"})


def test_a_film_from_before_keeps_its_day_titles():
    from homecut.store import film_from_yaml, film_to_yaml

    old = """
version: 1
id: trip
story:
  sections:
  - id: sec_aaaaaa
    title: Saturday 13 June
    shots:
    - {id: sh_000001, asset: a1, start: 0, duration: 3, sound: true}
  - id: sec_bbbbbb
    title: ''
    shots:
    - {id: sh_000002, asset: a2, start: 0, duration: 3, sound: true}
"""
    film = film_from_yaml(old)
    first, second = film.story.sections
    assert [s.title for s in first.shots] == ["Saturday 13 June", None] and film.version == 2
    assert [s.id for s in second.shots] == ["sh_000002"], "a chapter with no name showed nothing, and still does"
    assert film_from_yaml(old).story.sections[0].shots[0].id == first.shots[0].id, "the same id at each reading"
    again = film_from_yaml(film_to_yaml(film))
    assert len(again.story.shots()) == 3, "and it happens once"
