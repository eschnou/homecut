"""Projects, film operations, the library and its files."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ..sound import OWN_MUSIC_MAX
from .deps import StudioDep

router = APIRouter(prefix="/api/projects")

IMMUTABLE = "public, max-age=31536000, immutable"
MEDIA = {"thumb.jpg": "thumb", "preview.jpg": "preview", "proxy.mp4": "proxy", "sheet.jpg": "sheet", "original": "original"}


class CreateBody(BaseModel):
    title: str = ""
    folder: str | None = None


class OpBody(BaseModel):
    op: str
    args: dict[str, Any] = Field(default_factory=dict)


class AnalyseBody(BaseModel):
    steps: list[str] | None = None
    ids: list[str] | None = None
    force: bool = False


class RevealBody(BaseModel):
    asset_id: str | None = None


@router.get("")
async def list_projects(s: StudioDep):
    return [p.model_dump(mode="json") for p in s.list_projects()]


@router.post("")
async def create_project(s: StudioDep, body: CreateBody):
    return s.create_project(body.title, body.folder).model_dump(mode="json")


@router.get("/{pid}")
async def get_project(s: StudioDep, pid: str):
    return s.view(pid).model_dump(mode="json")


@router.delete("/{pid}")
async def delete_project(s: StudioDep, pid: str):
    s.delete_project(pid)
    return {"ok": True}


@router.post("/{pid}/ops")
async def post_op(s: StudioDep, pid: str, body: OpBody):
    return s.apply_op(pid, body.op, body.args)


@router.post("/{pid}/undo")
async def undo(s: StudioDep, pid: str):
    return s.undo(pid).model_dump(mode="json")


@router.post("/{pid}/redo")
async def redo(s: StudioDep, pid: str):
    return s.redo(pid).model_dump(mode="json")


@router.get("/{pid}/film.yaml")
async def film_yaml(s: StudioDep, pid: str):
    return PlainTextResponse(s.store.read_yaml(pid), media_type="text/yaml")


@router.get("/{pid}/library")
async def get_library(s: StudioDep, pid: str):
    return {"assets": [a.model_dump(mode="json") for a in s.library(pid)]}


@router.post("/{pid}/analyse")
async def analyse(s: StudioDep, pid: str, body: AnalyseBody | None = None):
    body = body or AnalyseBody()
    return {"jobs": [j.model_dump(mode="json") for j in s.analyse(pid, body.steps, body.ids, body.force)]}


@router.get("/{pid}/brief/advice")
async def brief_advice(pid: str, s: StudioDep):
    return s.advice(pid)


@router.post("/{pid}/story/draft")
async def draft_story(pid: str, s: StudioDep):
    return s.draft_story(pid)


@router.post("/{pid}/story/edit")
async def edit_story(pid: str, s: StudioDep):
    """Ask the editor (the language model) for a cut. Answers at once with the job."""
    return {"job": s.edit_story(pid).model_dump(mode="json")}


@router.get("/{pid}/sound/advice")
async def sound_advice(pid: str, s: StudioDep):
    return s.sound_advice(pid)


@router.post("/{pid}/sound/music")
async def make_music(pid: str, s: StudioDep):
    return {"job": s.make_music(pid).model_dump(mode="json")}


@router.get("/{pid}/sound/beat")
async def beat_state(pid: str, s: StudioDep):
    return s.beat_state(pid)


@router.post("/{pid}/sound/beat")
async def cut_on_the_beat(pid: str, s: StudioDep):
    return s.cut_on_the_beat(pid)


@router.post("/{pid}/sound/live")
async def live_sound(pid: str, s: StudioDep):
    return s.live_sound(pid)


@router.post("/{pid}/sound/tracks")
async def import_track(pid: str, request: Request, s: StudioDep, name: str = Query(min_length=1, max_length=300)):
    """Bring in music of the user's own. The request's body is the file itself
    (mp3, m4a, wav, flac…), `name` its file name. It becomes a take, used by the film."""
    incoming = s.incoming(pid, name)
    try:
        size = 0
        with incoming.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > OWN_MUSIC_MAX:
                    return JSONResponse({"error": "This file is too large to be a piece of music for a film."},
                                        status_code=413)
                out.write(chunk)
        return (await s.import_track(pid, name, incoming)).model_dump(mode="json")
    finally:
        incoming.unlink(missing_ok=True)


@router.delete("/{pid}/sound/tracks/{track_id}")
async def remove_track(pid: str, track_id: str, s: StudioDep):
    return s.remove_track(pid, track_id).model_dump(mode="json")


@router.get("/{pid}/sound/tracks/{track_id}/peaks")
async def track_peaks(pid: str, track_id: str, s: StudioDep):
    """How loud a take of music is over time: `{rate, duration_s, peaks}`, `rate` values
    a second, each 0 to 1. Measured on first asking, then kept beside the take."""
    return JSONResponse((await s.track_peaks(pid, track_id)).model_dump(mode="json"), headers={"Cache-Control": IMMUTABLE})


@router.get("/{pid}/sound/tracks/{name}")
async def get_track(pid: str, name: str, s: StudioDep):
    """A take of music: `<id>.m4a` (what the page plays) or `<id>.flac` (the original)."""
    track_id, _, kind = name.rpartition(".")
    path = s.track_file(pid, track_id, kind)
    if not path.is_file():
        return JSONResponse({"error": f"'{name}' is not on disk"}, status_code=404)
    return FileResponse(path, headers={"Cache-Control": IMMUTABLE})


class ExportBody(BaseModel):
    size: str = "1080"


@router.post("/{pid}/exports")
async def make_film(pid: str, s: StudioDep, body: ExportBody | None = None):
    """Make the film as a file (an mp4), from the cut, the titles and the sound as they
    are. `size`: 720, 1080 or 2160, the frame's short side."""
    return {"job": s.make_film(pid, (body or ExportBody()).size).model_dump(mode="json")}


@router.get("/{pid}/exports/{name}")
async def get_export(pid: str, name: str, s: StudioDep):
    """A film file: `<id>.mp4`. Range requests are supported, so the page can play it."""
    export_id, _, kind = name.rpartition(".")
    if kind != "mp4":
        return JSONResponse({"error": f"No file '{name}'."}, status_code=404)
    path = s.export_file(pid, export_id)
    return FileResponse(path, media_type="video/mp4", filename=path.name, content_disposition_type="inline",
                        headers={"Cache-Control": IMMUTABLE})


@router.delete("/{pid}/exports/{export_id}")
async def remove_export(pid: str, export_id: str, s: StudioDep):
    return s.remove_export(pid, export_id).model_dump(mode="json")


@router.post("/{pid}/exports/{export_id}/reveal")
async def reveal_export(pid: str, export_id: str, s: StudioDep):
    s.reveal_export(pid, export_id)
    return {"ok": True}


@router.post("/{pid}/reveal")
async def reveal(s: StudioDep, pid: str, body: RevealBody | None = None):
    s.reveal(pid, (body or RevealBody()).asset_id)
    return {"ok": True}


@router.get("/{pid}/media/{asset_id}/peaks")
async def asset_peaks(s: StudioDep, pid: str, asset_id: str):
    """How loud a clip's own sound is over time, like a take's. Empty for a photo or a
    clip with no sound. The page adds ?v= like for the other copies."""
    return JSONResponse((await s.asset_peaks(pid, asset_id)).model_dump(mode="json"), headers={"Cache-Control": IMMUTABLE})


@router.get("/{pid}/media/{asset_id}/{name}")
async def get_media(s: StudioDep, pid: str, asset_id: str, name: str):
    """A file of one library item: thumb.jpg, preview.jpg, proxy.mp4, sheet.jpg or
    `original` (the footage itself). Range requests are supported."""
    what = MEDIA.get(name)
    if what is None:
        return JSONResponse({"error": f"No file '{name}'. One of: {', '.join(MEDIA)}"}, status_code=404)
    path = s.asset_file(pid, asset_id, what)
    if not path.is_file():
        return JSONResponse({"error": f"'{path.name}' is not on disk any more"}, status_code=404)
    # Copies are rebuilt under the same name when a step is forced: the page adds ?v=.
    return FileResponse(path, headers={"Cache-Control": IMMUTABLE if what != "original" else "no-cache"})
