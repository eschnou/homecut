"""The HTTP API against a live server (mock engine, temp home)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
import uvicorn
from conftest import needs_ffmpeg

from homecut.api.app import create_app
from homecut.pipeline import Studio

pytestmark = needs_ffmpeg


@pytest.fixture
async def server(settings):
    studio = Studio(settings)
    app = create_app(settings, studio, health=False)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on"))
    task = asyncio.create_task(srv.serve())
    for _ in range(200):
        if srv.started:
            break
        await asyncio.sleep(0.02)
    port = srv.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
        client.studio = studio  # type: ignore[attr-defined]
        yield client
    srv.should_exit = True
    await task


async def test_a_film_from_folder_to_marks(server, footage):
    r = await server.post("/api/projects", json={"folder": str(footage)})
    assert r.status_code == 200, r.text
    pid = r.json()["film"]["id"]
    assert r.json()["film"]["title"] == "Trip", "the folder names the film"
    await server.studio.jobs.wait_idle(60)

    view = (await server.get(f"/api/projects/{pid}")).json()
    assert view["stats"]["total"] == 10 and view["stats"]["utc_offset_min"] == 120
    assets = (await server.get(f"/api/projects/{pid}/library")).json()["assets"]
    assert len(assets) == 10 and all(a["media"] for a in assets)
    assert [a["label"] for a in assets][:2] == ["P001", "P002"], "the library comes in the order it was shot"
    assert (await server.get("/api/projects")).json()[0]["total"] == 10

    photo = next(a for a in assets if a["kind"] == "photo")
    clip = next(a for a in assets if a["kind"] == "video")
    r = await server.get(f"/api/projects/{pid}/media/{photo['id']}/thumb.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    r = await server.get(f"/api/projects/{pid}/media/{clip['id']}/proxy.mp4", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100, "the player seeks with byte ranges"
    assert (await server.get(f"/api/projects/{pid}/media/{photo['id']}/proxy.mp4")).status_code == 404
    assert (await server.get(f"/api/projects/{pid}/media/nope/thumb.jpg")).status_code == 404

    r = await server.post(f"/api/projects/{pid}/ops", json={"op": "mark", "args": {"ids": [photo["id"]], "pick": "keep"}})
    assert r.status_code == 200, r.text
    assets = (await server.get(f"/api/projects/{pid}/library")).json()["assets"]
    assert next(a for a in assets if a["id"] == photo["id"])["pick"] == "keep"
    assert (await server.post(f"/api/projects/{pid}/undo")).json()["can_redo"]

    r = await server.post(f"/api/projects/{pid}/ops", json={"op": "mark", "args": {"ids": [photo["id"]], "pick": "love"}})
    assert r.status_code == 400 and "error" in r.json()
    r = await server.post(f"/api/projects/{pid}/analyse", json={"steps": ["render"]})
    assert r.status_code == 400

    yaml_text = (await server.get(f"/api/projects/{pid}/film.yaml")).text
    assert "sources:" in yaml_text and str(footage) in yaml_text

    assert (await server.delete(f"/api/projects/{pid}")).status_code == 200
    assert (await server.get(f"/api/projects/{pid}")).status_code == 404
    assert footage.is_dir() and len(list(footage.iterdir())) == 12, "deleting a film never touches the footage"


async def test_bad_requests_say_what_is_wrong(server, tmp_path):
    r = await server.post("/api/projects", json={"folder": str(tmp_path / "nowhere")})
    assert r.status_code == 400 and "nowhere" in r.json()["error"]
    assert (await server.get("/api/projects/none")).status_code == 404
    assert (await server.get("/api/system")).json()["engine"] == "mock"


async def test_the_sound_of_a_film_over_http(server, footage):
    pid = (await server.post("/api/projects", json={"folder": str(footage)})).json()["film"]["id"]
    await server.studio.jobs.wait_idle(60)
    await server.post(f"/api/projects/{pid}/ops", json={"op": "update_brief", "args": {"duration_s": 20, "settled": True}})
    assert (await server.post(f"/api/projects/{pid}/story/draft")).status_code == 200

    advice = (await server.get(f"/api/projects/{pid}/sound/advice")).json()
    assert advice["prompt"] and advice["mood"] in {m["id"] for m in advice["moods"]} and advice["music_s"] >= 15
    r = await server.get(f"/api/projects/{pid}/sound/beat")
    assert r.status_code == 400 and "no music yet" in r.json()["error"]

    assert (await server.post(f"/api/projects/{pid}/sound/music")).json()["job"]["kind"] == "music"
    assert (await server.post(f"/api/projects/{pid}/story/edit")).json()["job"]["kind"] == "cut"
    await server.studio.jobs.wait_idle(60)
    view = (await server.get(f"/api/projects/{pid}")).json()
    (track,) = view["tracks"]
    assert view["film"]["sound"]["track"] == track["id"] and track["prompt"] == advice["prompt"]
    audio = await server.get(f"/api/projects/{pid}/sound/tracks/{track['id']}.m4a")
    assert audio.status_code == 200 and len(audio.content) > 2000
    assert (await server.get(f"/api/projects/{pid}/sound/tracks/../film.yaml")).status_code in (400, 404)
    assert (await server.get(f"/api/projects/{pid}/sound/tracks/{track['id']}.json")).status_code == 400
    beat = (await server.get(f"/api/projects/{pid}/sound/beat")).json()
    assert beat["cuts"] == len([s for sec in view["film"]["story"]["sections"] for s in sec["shots"] if s["title"] is None]) - 1

    # What the timeline draws: how loud the music is over time, and each clip's own sound.
    peaks = (await server.get(f"/api/projects/{pid}/sound/tracks/{track['id']}/peaks")).json()
    assert abs(len(peaks["peaks"]) / peaks["rate"] - track["duration_s"]) < 0.5 and max(peaks["peaks"]) > 0.05
    kept = server.studio.project_dir(pid) / "sound" / f"{track['id']}.peaks.json"
    assert kept.is_file(), "measured once, kept beside the take"
    assert (await server.get(f"/api/projects/{pid}/sound/tracks/tk_00/peaks")).status_code == 404
    assets = (await server.get(f"/api/projects/{pid}/library")).json()["assets"]
    clip = next(a for a in assets if a["kind"] == "video" and a["has_audio"])
    own = (await server.get(f"/api/projects/{pid}/media/{clip['id']}/peaks")).json()
    assert abs(own["duration_s"] - clip["duration_s"]) < 0.3 and max(own["peaks"]) > 0.05
    photo = next(a for a in assets if a["kind"] == "photo")
    assert (await server.get(f"/api/projects/{pid}/media/{photo['id']}/peaks")).json()["peaks"] == []
    assert (await server.get(f"/api/projects/{pid}/media/nope/peaks")).status_code == 404

    gone = (await server.delete(f"/api/projects/{pid}/sound/tracks/{track['id']}")).json()
    assert gone["tracks"] == [] and gone["film"]["sound"]["track"] is None
    assert not kept.exists(), "a take leaves nothing behind"


async def test_a_song_of_ones_own_becomes_the_films_music(server, footage, tmp_path):
    from homecut.media import ffmpeg

    pid = (await server.post("/api/projects", json={"folder": str(footage)})).json()["film"]["id"]
    await server.studio.jobs.wait_idle(60)
    # Twelve seconds with a click twice a second: 120 beats a minute, as an mp3.
    song = tmp_path / "Our summer song.mp3"
    await ffmpeg(["-f", "lavfi", "-i", "aevalsrc=0.6*sin(2*PI*330*t)*exp(-18*mod(t\\,0.5)):s=44100:d=12", str(song)])
    r = await server.post(f"/api/projects/{pid}/sound/tracks", params={"name": song.name}, content=song.read_bytes())
    assert r.status_code == 200, r.text
    view = r.json()
    (track,) = view["tracks"]
    assert track["name"] == "Our summer song" and track["engine"] == "file" and abs(track["duration_s"] - 12) < 0.3
    assert track["beats_from"] == "sound" and abs(track["bpm"] - 120) < 1.5, "its beats are found, for cutting on them"
    assert view["film"]["sound"]["track"] == track["id"], "it is the film's music straight away"
    assert (await server.get(f"/api/projects/{pid}/sound/tracks/{track['id']}.m4a")).status_code == 200
    sound_dir = server.studio.project_dir(pid) / "sound"
    assert not list(sound_dir.glob("incoming_*")), "what arrived is not left lying around"
    undone = (await server.post(f"/api/projects/{pid}/undo")).json()
    assert undone["film"]["sound"]["track"] is None and len(undone["tracks"]) == 1, "one step back; the take stays"

    # What is not music is refused, and leaves nothing behind.
    r = await server.post(f"/api/projects/{pid}/sound/tracks", params={"name": "notes.txt"}, content=b"hello")
    assert r.status_code == 400 and "not a music file" in r.json()["error"]
    r = await server.post(f"/api/projects/{pid}/sound/tracks", params={"name": "broken.mp3"}, content=b"not sound at all")
    assert r.status_code == 400 and "could not be read as music" in r.json()["error"]
    assert len((await server.get(f"/api/projects/{pid}")).json()["tracks"]) == 1
    assert sorted(p.suffix for p in sound_dir.iterdir()) == [".flac", ".json", ".m4a"]
