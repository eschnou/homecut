"""The film as a file: the plan in frames, titles drawn, the sound mixed, the mp4 made."""

from __future__ import annotations

import asyncio
import json
import subprocess

import numpy as np
import pytest
from conftest import needs_ffmpeg

from homecut import render
from homecut.models import Asset, Film, Section, Shot, Story, TitleStyle


def asset(i: int, kind: str = "photo", tmp=None, **kw) -> Asset:
    path = tmp / f"{i}.jpg" if tmp else f"/nowhere/{i}"
    if tmp:
        path.write_bytes(b"x")
    return Asset(id=f"a{i}", label=f"X{i:03d}", kind=kind, path=str(path), name=str(i), source="s", **kw)


def film_of(shots: list[Shot], **kw) -> Film:
    return Film(id="t", title="Trip", story=Story(sections=[Section(shots=shots)]), **kw)


def test_the_plan_counts_in_frames_and_puts_titles_on_their_shots(tmp_path):
    assets = {a.id: a for a in (asset(0, tmp=tmp_path), asset(1, "video", tmp=tmp_path, has_audio=True), asset(2, tmp=tmp_path))}
    shots = [Shot(title="Summer", duration=2.5, sound=False), Shot(asset="a0", duration=2.0),
             Shot(asset="a1", duration=3.34), Shot(asset="a2", duration=2.0), Shot(title="The end", duration=2.0, sound=False)]
    pieces = render.plan(film_of(shots), assets)
    # The opening title takes no time: it lies on the first shot and runs on over the cut into the second.
    assert [(p.f0, p.f1) for p in pieces] == [(0, 60), (60, 160), (160, 220), (220, 280)]
    assert [[w.text for w in p.words] for p in pieces] == [["Summer"], ["Summer"], [], ["The end"]]
    opening = pieces[0].words[0]
    assert (opening.t0, opening.until, opening.over) == (0.0, 2.5, True)
    assert opening.opacity(0.2) == pytest.approx(0.5) and opening.opacity(1.0) == 1 and opening.opacity(2.3) == pytest.approx(0.5)
    # With no shot after it, the last title is a card of its own.
    assert pieces[-1].asset is None and pieces[-1].still and not pieces[-1].words[0].over
    assert [p.heard for p in pieces] == [False, True, False, False]
    # On black, every title is a card and takes its time.
    black = render.plan(film_of(shots, titles=TitleStyle(on="black")), assets)
    assert len(black) == 5 and black[-1].f1 == round(11.84 * render.FPS)

    assert render.frame_size(film_of(shots), "1080") == (1920, 1080)
    upright = film_of(shots)
    upright.brief.framing = "portrait"
    assert render.frame_size(upright, "720") == (720, 1280)
    with pytest.raises(render.RenderError, match="No size"):
        render.frame_size(upright, "8k")
    # What cannot be made is said in words.
    with pytest.raises(render.RenderError, match="no longer in the library"):
        render.plan(film_of([Shot(asset="gone", duration=2)]), assets)
    with pytest.raises(render.RenderError, match="no longer where it was"):
        render.plan(film_of([Shot(asset="a9", duration=2)]), {"a9": asset(9)})
    with pytest.raises(render.RenderError, match="no cut yet"):
        render.plan(Film(id="t"), assets)


def test_a_title_is_drawn_where_the_page_puts_it():
    look = TitleStyle()
    centre = render.title_image("Summer\nthe first night", look, 640, 360, over=True)
    assert centre.size == (640, 360) and centre.getpixel((2, 2)) == (0, 0, 0, round(255 * look.dim)), "the shot is darkened"
    ink = np.asarray(centre)[..., :3].max(axis=2) > 200
    rows, cols = np.where(ink.any(axis=1))[0], np.where(ink.any(axis=0))[0]
    assert abs((rows[0] + rows[-1]) / 2 - 180) < 12 and abs((cols[0] + cols[-1]) / 2 - 320) < 8, "in the middle"
    corner = render.title_image("Summer", TitleStyle(place="bottom_left", color="#ffd84d"), 640, 360, over=False)
    assert corner.getpixel((2, 2))[3] == 0, "on a card there is nothing but the words"
    ink = np.asarray(corner)[..., 3] > 128
    rows, cols = np.where(ink.any(axis=1))[0], np.where(ink.any(axis=0))[0]
    assert cols[0] >= 0.07 * 640 - 2 and cols[0] < 80 and rows[-1] > 250 and rows[-1] <= 360 - 0.08 * 640 + 2
    assert render.title_image("summer", TitleStyle(upper=True), 320, 180, True).size == (320, 180)


def test_the_music_goes_down_under_a_clip_as_far_as_the_clip_is_in_front():
    t = np.array([0.0, 4.9, 5.0, 5.25, 7.0, 8.0, 8.25, 9.0, 18.0, 19.0, 20.0])
    gain = render.music_gain(t, 0.8, [(5.0, 8.0, 0.7)], 20.0)
    assert gain[:3] == pytest.approx([0.8, 0.8, 0.8]), "at full level until the clip"
    assert gain[3] == pytest.approx(0.24) and gain[4] == pytest.approx(0.24), "down to 30% a quarter second in"
    assert gain[5] == pytest.approx(0.24) and gain[6] == pytest.approx(0.8), "and back a quarter second after it"
    assert gain[8:] == pytest.approx([0.8, 0.4, 0.0]), "out over the film's last two seconds"
    under = render.music_gain(np.array([6.0]), 0.8, [(5.0, 8.0, 0.7 * 0.4)], 20.0)
    assert under[0] == pytest.approx(0.8 * 0.72), "a clip under the music hardly moves it"


def probe(path, stream: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-count_frames", "-show_entries",
                          "stream=codec_name,width,height,nb_read_frames,duration", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)["streams"][0]


@needs_ffmpeg
async def test_the_film_is_made_into_a_file(studio, footage):
    pid = studio.create_project("Trip", str(footage)).film.id
    await studio.jobs.wait_idle(60)
    with pytest.raises(Exception, match="no cut yet"):
        studio.make_film(pid)
    studio.apply_op(pid, "update_brief", {"duration_s": 12, "sound": "music_live", "settled": True})
    studio.draft_story(pid)
    studio.make_music(pid)
    await studio.jobs.wait_idle(60)
    film = studio.view(pid).film
    assert any(s.title for s in film.story.shots()) and film.sound.track

    job = studio.make_film(pid, "720")
    assert job.kind == "render"
    await studio.jobs.wait_idle(120)
    assert job.status == "done", job.error
    (made,) = studio.view(pid).exports
    path = studio.export_file(pid, made.id)
    assert path.name == "Trip.mp4" and path.parent.name == "exports" and made.size_bytes == path.stat().st_size > 20_000
    frames = round(film.story.duration(film.titles.on) * render.FPS)
    picture, sound_ = await asyncio.to_thread(probe, path, "v:0"), await asyncio.to_thread(probe, path, "a:0")
    assert (picture["codec_name"], picture["width"], picture["height"]) == ("h264", 1280, 720)
    assert abs(int(picture["nb_read_frames"]) - frames) <= len(film.story.shots()), "every shot has its frames"
    assert sound_["codec_name"] == "aac" and abs(float(sound_["duration"]) - made.duration_s) < 0.1
    assert (made.width, made.height, made.film_at) == (1280, 720, film.updated_at)
    assert not (studio.project_dir(pid) / "cache" / "render" / job.id).exists(), "the pieces are cleared away"

    # A second one does not replace the first; a file removed is gone from the list.
    again = studio.make_film(pid, "720")
    await studio.jobs.wait_idle(120)
    assert again.status == "done" and [e.file for e in studio.view(pid).exports] == ["Trip.mp4", "Trip 2.mp4"]
    assert [e.file for e in studio.remove_export(pid, made.id).exports] == ["Trip 2.mp4"] and not path.exists()


def save_hdr_clip(path, source: str = "testsrc2=s=640x360:r=30", transfer: str = "arib-std-b67",
                  rotation: int = 0) -> None:
    """One second of HDR: HEVC 10 bits, BT.2020, HLG unless told otherwise, optionally filmed upright."""
    flat = path.with_name(f"flat_{path.name}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"{source},format=gbrp10le,scale=out_color_matrix=bt2020nc:out_range=tv,format=yuv420p10le",
                    "-t", "1", "-c:v", "libx265", "-x265-params",
                    f"colorprim=bt2020:transfer={transfer}:colormatrix=bt2020nc:log-level=error",
                    "-tag:v", "hvc1", str(flat)], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-display_rotation", str(rotation), "-i", str(flat),
                    "-c", "copy", str(path)], check=True)


@needs_ffmpeg
async def test_an_hdr_clip_is_brought_to_sdr_and_stays_upright(tmp_path):
    clip = tmp_path / "hlg.mov"
    await asyncio.to_thread(save_hdr_clip, clip, rotation=90)
    a = Asset(id="a1", label="V001", kind="video", path=str(clip), name="hlg.mov", source="s", hdr=True,
              duration_s=1.0, width=360, height=640)
    shot = Shot(asset="a1", duration=1.0)
    piece = render.Piece(0, shot, a, 0, 30)
    out = tmp_path / "piece.h264"
    await render._clip_piece(piece, TitleStyle(), 1280, 720, out, tmp_path)
    made = await asyncio.to_thread(probe, out, "v:0")
    assert (made["width"], made["height"], int(made["nb_read_frames"])) == (1280, 720, 30)

    from homecut import analysis

    proxy = tmp_path / "proxy.mp4"
    await analysis._encode_proxy(a, proxy)
    small = await asyncio.to_thread(probe, proxy, "v:0")
    assert int(small["height"]) > int(small["width"]), "an upright clip stays upright"


@needs_ffmpeg
@pytest.mark.parametrize("transfer", ["arib-std-b67", "smpte2084"])
async def test_the_colours_of_an_hdr_clip_are_bt709(tmp_path, transfer):
    from homecut import analysis

    clip, proxy = tmp_path / "red.mov", tmp_path / "proxy.mp4"
    await asyncio.to_thread(save_hdr_clip, clip, "color=red:s=320x320:r=30", transfer)
    a = Asset(id="a1", label="V001", kind="video", path=str(clip), name="red.mov", source="s", hdr=True,
              duration_s=1.0, width=320, height=320)
    await analysis._encode_proxy(a, proxy)
    raw = await asyncio.to_thread(
        subprocess.run, ["ffmpeg", "-loglevel", "error", "-i", str(proxy), "-frames:v", "1", "-pix_fmt", "yuv420p",
                         "-f", "rawvideo", "-"], check=True, capture_output=True)
    y, u, v = raw.stdout[0], raw.stdout[320 * 320], raw.stdout[320 * 320 * 5 // 4]
    # Red is (63, 102, 240) in BT.709 and (74, 97, 240) in BT.2020.
    assert abs(y - 63) <= 3 and abs(u - 102) <= 2 and v >= 236
