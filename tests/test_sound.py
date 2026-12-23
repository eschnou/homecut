"""The sound stage: what music is suggested, where the beats are, cuts on the beat,
which clips are heard, and the music job with the mock engine (a click track)."""

from __future__ import annotations

import numpy as np
import pytest
from conftest import needs_ffmpeg

from homecut import music, sound, story
from homecut.models import AssetView, Brief, Describe, Film, Media, Section, Shot, Speech, Story
from homecut.ops import OpError


def view(i: int, kind: str = "photo", tags: tuple[str, ...] = (), **kw) -> AssetView:
    return AssetView(
        id=f"a{i}", label=f"X{i:03d}", kind=kind, path=f"/{i}", name=str(i), source="s",
        duration_s=None if kind == "photo" else kw.pop("length", 20.0), media=Media(thumb="t", preview="p"),
        describe=Describe(caption="x", tags=list(tags), setting=kw.pop("setting", "")), score=kw.pop("score", 80),
        has_audio=kind == "video", **kw)


def film_of(views: list[AssetView], **brief) -> Film:
    shots = [Shot(asset=v.id, duration=3.0, sound=v.kind == "video") for v in views]
    return Film(id="t", brief=Brief(**brief), story=Story(sections=[Section(title="", shots=shots)]))


def clicks(bpm: float, seconds: float, rate: int = sound.RATE) -> np.ndarray:
    """A short decaying tone on every beat."""
    t = np.arange(int(seconds * rate)) / rate
    return (0.5 * np.sin(2 * np.pi * 330 * t) * np.exp(-18 * (t % (60.0 / bpm)))).astype(np.float32)


def test_the_music_suggested_follows_what_the_shots_show():
    pool = [view(i, tags=("pool", "resort")) for i in range(6)] + [view(9, tags=("street",))]
    a = sound.advice(film_of(pool), pool)
    assert a.mood == "sunny" and "6 of 7 shots" in a.reason and a.prompt == next(m for m in a.moods if m.id == "sunny").prompt
    assert a.film_s == 21.0 and a.music_s == 23.0, "the music runs a little past the last picture"
    mixed = [view(1, tags=("street",)), view(2, tags=("dog",)), view(3, tags=("lamp",)), view(4), view(5), view(6)]
    assert sound.advice(film_of(mixed), mixed).mood == sound.DEFAULT_MOOD, "one shot of each is no reason"
    assert all("instrumental" in m.prompt for m in sound.MOODS)
    assert music.caption_for("slow piano.") == "slow piano, instrumental"


def test_a_clip_with_music_playing_is_silent_under_the_track():
    talk = view(1, "video", speech=Speech(music=False), speaks=True)
    party = view(2, "video", speech=Speech(music=True, beat=0.5, tempo=124))
    sung = view(3, "video", speech=Speech(music=True), speaks=True)
    waves = view(4, "video")
    photo = view(5)
    assert [story.heard(v, "music_live") for v in (talk, party, sung, waves, photo)] == [True, False, True, True, False]
    assert [story.heard(v, "music") for v in (talk, party)] == [False, False]
    assert [story.heard(v, "live") for v in (talk, party)] == [True, True]
    pool = [talk, party, sung, waves, photo]
    film = film_of(pool, sound="music_live")
    a = sound.advice(film, pool)
    assert (a.clips, a.heard, a.heard_suggested) == (4, 4, 3)
    # Not all or nothing: who speaks comes in front, the sound of a place stays under the music.
    assert [story.live_level(v, "music_live") for v in (talk, party, sung, waves, photo)] == [1.0, 0.0, 1.0, 0.4, 0.0]
    assert story.live_level(waves, "live") == 1.0, "with no music there is nothing to stay under"
    assert (a.front, a.front_suggested, a.as_suggested) == (4, 2, False)
    assert "Somebody speaks in 2 of the 4 clips" in a.live_reason and "1 have the sound of the place" in a.live_reason
    shots = film.story.shots()
    changes = sound.live_changes(film, pool)
    assert changes == [{"id": shots[1].id, "sound": False}, {"id": shots[3].id, "sound": True, "level": 0.4}]
    for c in changes:
        shot = next(s for s in shots if s.id == c["id"])
        shot.sound, shot.level = c["sound"], c.get("level", shot.level)
    after = sound.advice(film, pool)
    assert (after.heard, after.front, after.as_suggested) == (3, 2, True) and sound.live_changes(film, pool) == []


def test_beats_are_found_where_they_are():
    for bpm in (96.0, 120.0, 128.0):
        beats, got, strength = sound.find_beats(clicks(bpm, 30), hint=bpm)
        step = 60.0 / bpm
        assert abs(got - bpm) < 0.6 and strength > 0.5
        assert abs(len(beats) - 30 / step) <= 2
        assert max(abs(b - round(b / step) * step) for b in beats) < 0.04, "each beat within 40 ms of a click"
    beats, got, _ = sound.find_beats(clicks(110.0, 30))  # with no tempo to start from
    assert abs(got - 110) < 0.6
    assert sound.find_beats(np.zeros(sound.RATE * 10, dtype=np.float32)) == ([], 0.0, 0.0)
    noise = (np.random.default_rng(1).normal(0, 0.2, sound.RATE * 20)).astype(np.float32)
    beats, bpm, came = sound.measure(noise, 100.0, 20.0)
    assert came == "plan" and bpm == 100.0 and beats[:3] == [0.0, 0.6, 1.2], "no clear beat: an even grid at the planned tempo"
    assert sound.measure(noise, None, 20.0) == ([], None, "none")


def test_cuts_move_onto_the_nearest_beat():
    beats = sound.grid(120, 60)  # a beat every half second
    clip = view(1, "video", length=4.0)
    views = [view(0), clip, view(2), view(3)]
    shots = [Shot(asset="a0", duration=2.6), Shot(asset="a1", start=1.0, duration=3.3),
             Shot(asset="a2", duration=3.4), Shot(asset="a3", duration=2.9)]
    made = Story(sections=[Section(shots=shots)])
    assets = {v.id: v for v in views}
    changes = {c["id"]: c["duration"] for c in sound.on_the_beat(made, beats, assets, "picture")}
    assert changes[shots[0].id] == 2.5, "2.6 s ends on the beat at 2.5"
    assert changes[shots[1].id] == 3.0, "3.3 s would end at 5.8, nearest beat 6.0, but the clip ends 3 s after its start"
    assert changes[shots[2].id] == 4.0, "its cut was at 9.3: the beat at 9.5, which makes up for the short clip"
    assert shots[3].id not in changes, "the last shot ends the film: it is left alone"
    assert sound.cuts_on_beat(made, beats, "picture") == (0, 3)
    for s in shots:
        s.duration = changes.get(s.id, s.duration)
    assert sound.cuts_on_beat(made, beats, "picture") == (3, 3)
    assert abs(made.duration("picture") - 12.2) <= 0.25, "the film keeps its length to within half a beat"
    assert sound.on_the_beat(made, beats, assets, "picture") == [], "done once, there is nothing left to move"
    assert sound.on_the_beat(made, [], assets, "picture") == []


@needs_ffmpeg
async def test_music_is_made_measured_and_used(studio, footage):
    view_ = studio.create_project("Trip", str(footage))
    pid = view_.film.id
    await studio.jobs.wait_idle()
    studio.apply_op(pid, "update_brief", {"duration_s": 20, "material": "mix_photos", "settled": True})
    studio.draft_story(pid)
    with pytest.raises(OpError, match="no music yet"):
        studio.beat_state(pid)
    studio.apply_op(pid, "update_sound", {"prompt": "Slow piano", "bpm": 100})
    job = studio.make_music(pid)
    await studio.jobs.wait_idle()
    assert studio.jobs.get(job.id).status == "done", studio.jobs.get(job.id).error
    seen = studio.view(pid)
    (track,) = seen.tracks
    film_s = seen.film.story.duration("picture")
    assert seen.film.sound.track == track.id, "a new take is used straight away"
    assert track.prompt == "Slow piano" and abs(track.duration_s - (film_s + sound.TAIL_S)) < 0.2 or track.asked_s == music.SHORTEST_S
    assert track.beats_from == "sound" and abs((track.bpm or 0) - 100) < 1
    assert studio.track_file(pid, track.id, "flac").is_file() and studio.track_file(pid, track.id, "m4a").is_file()

    state = studio.beat_state(pid)
    assert state["cuts"] == len(seen.film.story.pictures()) - 1, "a title over a shot makes no cut"
    if state["would_move"]:
        studio.cut_on_the_beat(pid)
        after = studio.beat_state(pid)
        assert after["on_beat"] >= state["on_beat"] and after["would_move"] == 0
        studio.undo(pid)
        assert studio.view(pid).film.story.duration("picture") == film_s

    with pytest.raises(OpError, match="No piece of music"):
        studio.apply_op(pid, "choose_track", {"id": "tk_ffffff"})
    studio.apply_op(pid, "choose_track", {"id": None})
    assert studio.view(pid).film.sound.track is None
    studio.apply_op(pid, "choose_track", {"id": track.id})
    studio.remove_track(pid, track.id)
    gone = studio.view(pid)
    assert gone.tracks == [] and gone.film.sound.track is None
    assert not studio.track_file(pid, track.id, "flac").exists()


def test_a_title_over_a_shot_takes_no_time_and_makes_no_cut():
    beats = sound.grid(120, 60)
    views = [view(0), view(1), view(2)]
    opening, end = Shot(title="Summer", duration=2.5, sound=False), Shot(title="The end", duration=2.5, sound=False)
    shots = [opening, Shot(asset="a0", duration=2.6), Shot(asset="a1", duration=3.4), Shot(asset="a2", duration=2.9), end]
    made = Story(sections=[Section(shots=shots)])
    assets = {v.id: v for v in views}
    # Over the picture: the opening lies on the first shot. The last title has no shot after it: a card of its own.
    assert [takes for _, takes in made.run("picture")] == [0.0, 2.6, 3.4, 2.9, 2.5]
    assert made.duration("picture") == 11.4 and made.duration("black") == 13.9
    assert sound.cuts_on_beat(made, beats, "picture")[1] == 3 and sound.cuts_on_beat(made, beats, "black")[1] == 4
    changes = {c["id"]: c["duration"] for c in sound.on_the_beat(made, beats, assets, "picture")}
    assert opening.id not in changes and changes[shots[1].id] == 2.5, "the first cut is the first shot's end, not the title's"
    assert changes[shots[2].id] == 3.5, "its cut was at 6.0 and is there again"


def test_how_loud_a_sound_is_over_time():
    quiet_then_loud = np.concatenate([np.full(sound.RATE, 0.1, np.float32), np.full(sound.RATE // 2, -0.8, np.float32)])
    p = sound.peaks_of(quiet_then_loud)
    assert p.rate == sound.PEAKS_PER_S and p.duration_s == 1.5 and len(p.peaks) == 75
    assert p.peaks[0] == pytest.approx(0.1) and p.peaks[-1] == pytest.approx(0.8), "of full scale, not stretched"
    hour = sound.peaks_of(np.zeros(sound.RATE * 3600, np.float32))
    assert len(hour.peaks) <= sound.PEAKS_MOST and hour.rate < sound.PEAKS_PER_S, "a long sound gets fewer readings"
    assert abs(len(hour.peaks) / hour.rate - 3600) < 1
    assert sound.peaks_of(np.zeros(0, np.float32)).peaks == []
