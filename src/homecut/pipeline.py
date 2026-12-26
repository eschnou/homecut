"""The Studio: projects, the library and the jobs that fill it.

One object the API (and later the assistant) talks to. It owns the film store,
the library store, the event bus and the job queue, and it is the only place
where a step's result is written to the library.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from . import __version__, analysis, ingest, library, llmhost, music, render, sound, speech, story, titles
from .agent import editor, llm
from .config import Settings
from .describe import Describer, LLMDescriber, MockDescriber
from .events import EventBus
from .jobs import ORDER, JobContext, JobQueue
from .library import LibraryStore
from .media import ModelUnavailable, ToolError
from .models import (
    STEPS,
    Asset,
    AssetView,
    BriefAdvice,
    Export,
    Film,
    Job,
    JobKind,
    Peaks,
    ProjectSummary,
    ProjectView,
    SoundAdvice,
    Source,
    Step,
    Story,
    Track,
)
from .ops import OpError, apply_op
from .store import Store, atomic_write

log = logging.getLogger("homecut.pipeline")

FLUSH_S = 1.0  # how often changed items are sent to the UI while a job runs
SAVE_S = 10.0  # how often the library is written to disk while a job runs
SYSTEM_POLL_S = 30.0
VIDEO_WORKERS = 3  # the hardware encoder fails with more sessions at once
PHOTO_WORKERS = 6
STEP_LABELS = {"scan": "Reading the folders", "previews": "Making small copies", "look": "Measuring",
               "speech": "Listening", "describe": "Describing", "music": "Making the music",
               "cut": "Cutting the film", "render": "Making the film"}
EDITOR_S = 120.0  # what the editor usually takes, for the first estimate
# Steps that need no large model: they follow a scan on their own.
AUTO_STEPS: tuple[Step, ...] = ("previews", "look", "speech")
STORY_OPS = {"set_story", "update_shot", "update_shots", "add_shot"}  # ops that name library items or trim them


def available_gb() -> float | None:
    """Memory a new process can get without pushing anything into swap, in GiB."""
    try:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"page size of (\d+) bytes", out)
    if not m:
        return None
    pages = sum(int(n.group(1)) for name in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable")
                if (n := re.search(rf"{name}:\s+(\d+)", out)))
    return pages * int(m.group(1)) / 1024**3


class Studio:
    def __init__(self, settings: Settings, describer: Describer | None = None, editor_llm: llm.LLM | None = None):
        self.settings = settings
        self.editor_llm = editor_llm  # tests hand in a scripted one
        self.store = Store(settings.projects_dir)
        self.libs = LibraryStore(self.store.home)
        self.bus = EventBus()
        self.jobs = JobQueue(self.bus, self._run_job, on_finish=self._job_finished)
        self.describer = describer or (MockDescriber() if settings.engine == "mock" else LLMDescriber(settings))
        self._system: dict[str, Any] = self._system_base()
        self._poll: asyncio.Task | None = None
        self._measuring = asyncio.Semaphore(3)  # sounds read at once for their waveforms

    # ───────────────────────────── lifecycle ─────────────────────────────

    async def start(self, health: bool = True) -> None:
        self.jobs.start()
        if health:
            self._poll = asyncio.create_task(self._poll_system(), name="homecut-system")

    async def stop(self) -> None:
        if self._poll:
            self._poll.cancel()
            with contextlib.suppress(BaseException):
                await self._poll
        await self.jobs.stop()
        for pid in list(self.libs._cache):
            self.libs.save(pid)

    # ───────────────────────────── system ─────────────────────────────

    def _system_base(self) -> dict[str, Any]:
        s = self.settings
        whisper = shutil.which(s.speech.command)
        if s.engine == "mock":
            speech_info = {"ok": True, "detail": "mock"}
        elif whisper is None:
            speech_info = {"ok": False, "detail": f"`{s.speech.command}` not found (brew install whisper.cpp)"}
        elif not s.speech.model.is_file():
            speech_info = {"ok": False, "detail": f"model missing: {s.speech.model}"}
        else:
            speech_info = {"ok": True, "detail": s.speech.model.stem.removeprefix("ggml-")}
        ffmpeg_ok = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
        return {
            "version": __version__, "engine": s.engine, "home": str(s.projects_dir),
            "llm": {"ok": s.engine == "mock", "detail": "mock" if s.engine == "mock" else "checking…",
                    "model": s.llm.model, "base_url": s.llm.base_url, "vision": True},
            "speech": speech_info,
            "ffmpeg": {"ok": ffmpeg_ok, "detail": "" if ffmpeg_ok else "not found (brew install ffmpeg)"},
        }

    def system_snapshot(self) -> dict[str, Any]:
        return self._system

    async def system(self, refresh: bool = False) -> dict[str, Any]:
        info = self._system_base()
        if self.settings.engine != "mock":
            info["llm"] = await llm.health(self.settings)
        if info != self._system:
            self._system = info
            self.bus.publish("system", {"system": info})
        return info

    async def _poll_system(self) -> None:
        while True:
            try:
                await self.system()
            except Exception:
                log.exception("system check failed")
            await asyncio.sleep(SYSTEM_POLL_S)

    # ───────────────────────────── projects ─────────────────────────────

    def project_dir(self, pid: str) -> Path:
        return self.store.require(pid)

    def list_projects(self) -> list[ProjectSummary]:
        out = []
        for pid in self.store.list_ids():
            try:
                film = self.store.load(pid)
            except ValueError:
                continue
            lib = self.libs.load(pid)
            assets = list(lib.assets.values())
            cover = next((a for a in assets if a.media and a.kind == "photo" and a.group_best), None) or next(
                (a for a in assets if a.media), None)
            out.append(ProjectSummary(
                id=pid, title=film.title, updated_at=film.updated_at, sources=[s.path for s in film.sources],
                total=len(assets), photos=sum(1 for a in assets if a.kind == "photo"),
                videos=sum(1 for a in assets if a.kind in ("video", "animation")), cover=cover.id if cover else None,
            ))
        return sorted(out, key=lambda p: p.updated_at, reverse=True)

    def create_project(self, title: str = "", folder: str | None = None) -> ProjectView:
        sources = []
        if folder:
            path = Path(folder).expanduser()
            if not path.is_dir():
                raise OpError(f"'{folder}' is not a folder on this computer.")
            sources.append(Source(path=str(path.resolve())))
            title = title.strip() or path.name
        title = title.strip() or "Untitled"
        film = Film(id=self.store.new_id(title), title=title, sources=sources)
        self.store.create(film)
        self.bus.publish("projects", {})
        if sources:
            self.analyse(film.id, ["scan", *AUTO_STEPS])
        return self.view(film.id)

    def delete_project(self, pid: str) -> None:
        self.jobs.cancel_all(pid)
        self.store.trash(pid)
        self.libs.forget(pid)
        self.bus.publish("projects", {})

    def view(self, pid: str) -> ProjectView:
        film = self.store.load(pid)
        _, can_undo, can_redo = self.store.history_state(pid)
        return ProjectView(film=film, stats=library.stats(self.libs.load(pid), film), can_undo=can_undo,
                           can_redo=can_redo, tracks=sound.load_tracks(self.project_dir(pid)),
                           exports=render.load_exports(self.project_dir(pid)))

    def _publish_project(self, pid: str) -> ProjectView:
        view = self.view(pid)
        self.bus.publish("project", {"project_id": pid, "view": view.model_dump(mode="json")})
        return view

    # ───────────────────────────── film ─────────────────────────────

    def apply_op(self, pid: str, name: str, args: dict[str, Any] | None = None, source: str = "user") -> dict[str, Any]:
        film = self.store.load(pid)
        result = apply_op(film, name, args)
        wanted = result.data.get("track") if name == "choose_track" else None
        if wanted and not any(t.id == wanted for t in sound.load_tracks(self.project_dir(pid))):
            raise OpError(f"No piece of music '{wanted}'.")
        if name == "mark":  # an id nobody has (a typo, an assistant's invention) must not pass silently
            known = self.libs.load(pid).assets
            unknown = [i for i in result.data.get("ids", []) if i not in known]
            if unknown:
                raise OpError(f"No library item '{unknown[0]}'.")
        if name == "update_titles" and (args or {}).get("font") and not any(
            f["name"] == result.film.titles.font for f in titles.available()
        ):
            raise OpError(f"This Mac has no font '{result.film.titles.font}' for titles. "
                          f"There are: {', '.join(f['name'] for f in titles.available())}.")
        if result.film.story is not None and name in STORY_OPS:
            lib = self.libs.load(pid)
            if result.data.get("usual_length"):  # a shot added without a length gets the usual one for its item
                shot = next(s for s in result.film.story.shots() if s.id == result.data["shot"])
                seen = library.views(lib, result.film, [shot.asset])
                if seen and seen[0].kind != "photo":
                    shot.start, shot.duration = story.window(seen[0], story.shot_length(seen[0]))
                    # heard or not as the brief's sound plan has it, like the clips of the first cut
                    mix = story.live_sound(seen[0], result.film.brief.sound)
                    shot.sound, shot.level = mix["sound"], mix["level"]
                elif seen:
                    shot.duration, shot.sound = story.shot_length(seen[0]), False
            if name == "update_shot" and (args or {}).get("asset"):
                # Another item in this place: the place keeps its length, the item gives its best part.
                shot = next(s for s in result.film.story.shots() if s.id == (args or {})["id"])
                seen = library.views(lib, result.film, [shot.asset])
                if seen and seen[0].kind == "photo":
                    shot.start, shot.sound = 0.0, False
                elif seen and "start" not in (args or {}):
                    was_clip = film.story is not None and any(
                        s.id == shot.id and getattr(lib.assets.get(s.asset), "kind", "") == "video"
                        for s in film.story.shots())
                    wanted = shot.duration
                    shot.start, shot.duration = story.window(seen[0], wanted)
                    shot.duration = min(wanted, shot.duration) if not seen[0].speaks else shot.duration
                    shot.sound = shot.sound if was_clip else True
            # An item nobody has must not come into a shot. A shot whose file was taken away since
            # is as it was: it must not stand in the way of mending the cut, a shot at a time.
            was = {s.id: s.asset for s in film.story.shots()} if film.story is not None else {}
            gone = set(story.fit(result.film.story, lib.assets))
            unknown = [s.asset for s in result.film.story.shots() if s.asset in gone and was.get(s.id) != s.asset]
            if unknown:
                raise OpError(f"No library item '{unknown[0]}'.")
            if name == "add_shot" and not result.data.get("placed"):
                story.place_in_time(result.film.story, result.data["shot"], lib.assets)
        renamed = result.film.title != film.title
        offset_changed = result.film.brief.utc_offset_min != film.brief.utc_offset_min
        self.store.save(pid, result.film, source=source, label=result.summary)
        view = self._publish_project(pid)
        if renamed:
            self.bus.publish("projects", {})
        if name == "mark":
            self._publish_assets(pid, result.data.get("ids"))
        if name in ("add_source", "remove_source") or offset_changed:
            self.analyse(pid, ["scan", *AUTO_STEPS], force_scan=offset_changed)
        return {"view": view.model_dump(mode="json"), "summary": result.summary, "data": result.data}

    # ───────────────────────────── story ─────────────────────────────

    def advice(self, pid: str) -> BriefAdvice:
        """What the library suggests for the brief's questions."""
        return story.advice(self.library(pid))

    def draft_story(self, pid: str, source: str = "user") -> dict[str, Any]:
        """Make a first cut from the brief and the scores. It replaces the cut there is,
        as one step that can be undone."""
        film = self.store.load(pid)
        cut = story.first_cut(film, self.library(pid))
        if not cut.sections:
            raise OpError("Nothing in the library can go in a film yet. Wait for the small copies, or check "
                          "that not everything was dropped.")
        return self._set_story(pid, cut, source)

    def _set_story(self, pid: str, cut: Story, source: str) -> dict[str, Any]:
        return self.apply_op(pid, "set_story", {"idea": cut.idea, "sections": [
            {"title": sec.title, "note": sec.note, "shots": [s.model_dump(exclude={"id"}) for s in sec.shots]}
            for sec in cut.sections
        ]}, source=source)

    def edit_story(self, pid: str) -> Job:
        """Queue the editor: the language model reads the library and proposes the cut,
        its chapters and their titles. The cut there is stays until it has one that holds."""
        self.store.require(pid)
        if not story.candidates(self.library(pid), self.store.load(pid).brief.framing):
            raise OpError("Nothing in the library can go in a film yet. Wait for the small copies, or check "
                          "that not everything was dropped.")
        return self.jobs.submit(Job(project_id=pid, kind="cut", label=STEP_LABELS["cut"]))

    async def _run_cut(self, job: Job, ctx: JobContext) -> None:
        pid = job.project_id
        film, views = self.store.load(pid), self.library(pid)
        if self.editor_llm is None and self.settings.engine == "mock":
            # No model here: the arithmetic stands in, so that the page can be worked on.
            await ctx.progress(0.5, "Reading the footage")
            await asyncio.sleep(0.6)
            cut = story.first_cut(film, views)
            cut.idea = "A stand-in cut: the mock engine has no editor."
        else:
            model, vision = self.editor_llm, False
            if model is None:
                await self._wake_llm(ctx, room=self.settings.llm.editor_room_gb)
                vision = bool((await llm.health(self.settings)).get("vision"))
                model = llm.OpenAILLM(self.settings)
            ctx.set_estimate(EDITOR_S)
            await ctx.progress(0.02, "Reading the map of the footage")
            steps = cuts = 0
            pending: set[asyncio.Task] = set()

            def tell(e: dict) -> None:
                nonlocal steps, cuts
                if e["event"] != "tool":
                    return
                steps += 1
                if e["name"] == "propose_cut":
                    cuts += 1
                    text = (f"The cut holds: {e['summary'].removeprefix('Accepted: ')}" if e["ok"]
                            else "A first cut is there: checking it" if cuts == 1 else "Reworking the cut")
                else:
                    text = {"open_moments": f"Reading {e['summary']}", "search": f"Searching: {e['summary']}"}.get(
                        e["name"], e["summary"])
                task = asyncio.ensure_future(ctx.progress(min(0.95, 1 - 0.85 ** steps), text))
                pending.add(task)
                task.add_done_callback(pending.discard)

            try:
                out = await editor.propose(film, views, model, project_dir=self.project_dir(pid), vision=vision,
                                           wish=film.brief.about, on_event=tell)
            except llm.LLMError as e:
                raise ToolError(str(e)) from e
            if out.story is None or not out.accepted:
                why = f" ({out.problems[0]})" if out.problems else ""
                raise ToolError(f"The editor did not reach a cut that holds{why}. The film is as it was: try again, "
                                "or choose another shape.")
            cut = out.story
            cut.idea = out.idea
        if not cut.sections:
            raise ToolError("Nothing in the library can go in a film yet.")
        self._set_story(pid, cut, "editor")
        shots = len(cut.pictures())
        job.message = f"{story._clock(cut.duration(film.titles.on))}, {shots} shots in {len(cut.sections)} chapters"

    # ───────────────────────────── sound ─────────────────────────────

    def sound_advice(self, pid: str) -> SoundAdvice:
        """What the film suggests for its music and for which clips are heard."""
        return sound.advice(self.store.load(pid), self.library(pid))

    def _track(self, pid: str) -> Track:
        film = self.store.load(pid)
        track = next((t for t in sound.load_tracks(self.project_dir(pid)) if t.id == film.sound.track), None)
        if track is None:
            raise OpError("The film has no music yet: make a piece, or choose one, first.")
        return track

    def make_music(self, pid: str) -> Job:
        """Queue a new take of music for the cut as it is now, from the film's
        description of it (or the suggestion when there is none)."""
        film = self.store.load(pid)
        hint = sound.advice(film, self.library(pid))
        prompt = film.sound.prompt.strip() or hint.prompt
        params = {"prompt": prompt, "bpm": film.sound.bpm, "duration_s": hint.music_s,
                  "seed": random.randrange(1, 2**31 - 1)}
        return self.jobs.submit(Job(project_id=pid, kind="music", label=STEP_LABELS["music"], params=params))

    def beat_state(self, pid: str) -> dict[str, Any]:
        """Where the cuts stand against the music's beats."""
        film = self.store.load(pid)
        if film.story is None:
            raise OpError("There is no cut yet.")
        track = self._track(pid)
        on, cuts = sound.cuts_on_beat(film.story, track.beats, film.titles.on)
        would = sound.on_the_beat(film.story, track.beats, self.libs.load(pid).assets, film.titles.on)
        # What the user is told: the cuts that are off a beat and can be put on one.
        return {"cuts": cuts, "on_beat": on, "would_move": cuts - on if would else 0, "bpm": track.bpm,
                "beats_from": track.beats_from}

    def cut_on_the_beat(self, pid: str, source: str = "user") -> dict[str, Any]:
        """Move every cut onto the nearest beat of the film's music: one step, which can be undone."""
        film = self.store.load(pid)
        if film.story is None:
            raise OpError("There is no cut yet.")
        track = self._track(pid)
        if not track.beats:
            raise OpError("No beat was found in this piece of music, so there is nothing to cut on.")
        changes = sound.on_the_beat(film.story, track.beats, self.libs.load(pid).assets, film.titles.on)
        if not changes:
            raise OpError("Every cut is already on a beat.")
        return self.apply_op(pid, "update_shots", {"shots": changes, "why": "Cuts moved onto the beat"}, source=source)

    def live_sound(self, pid: str, source: str = "user") -> dict[str, Any]:
        """Set which clips are heard, and how loud, as the brief's sound plan would have it."""
        film = self.store.load(pid)
        changes = sound.live_changes(film, self.library(pid))
        if not changes:
            raise OpError("The clips' sound is already as the brief asks.")
        return self.apply_op(pid, "update_shots", {"shots": changes, "why": "Live sound set from the brief"},
                             source=source)

    def incoming(self, pid: str, name: str) -> Path:
        """Where a piece of the user's own music is written while it arrives."""
        self.store.require(pid)
        ending = Path(name).suffix.lower()
        if ending not in sound.OWN_MUSIC:
            raise OpError(f"'{name}' is not a music file the app reads. It reads: "
                          f"{', '.join(e[1:] for e in sound.OWN_MUSIC)}.")
        folder = sound.folder(self.project_dir(pid))
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"incoming_{secrets.token_hex(4)}{ending}"

    async def import_track(self, pid: str, name: str, source: Path) -> ProjectView:
        """Bring in music of the user's own (`source`, already on disk) as a take: kept
        as the takes are, its beats found, and used as the film's music. The copy
        stays on this Mac, in the film's folder; `source` is the caller's to remove."""
        folder = self.project_dir(pid)
        track = Track(name=Path(name).stem.strip()[:120] or "My music", engine="file")
        flac = sound.folder(folder) / f"{track.id}.flac"
        try:
            try:
                await sound.bring_in(source, flac)
            except ToolError as e:
                raise OpError(f"'{name}' could not be read as music.") from e
            await sound.small_copy(flac)
            length = await music.audio_duration(flac) or 0.0
            if length < 1:
                raise OpError(f"'{name}' has no sound in it.")
            samples = await sound.decode(flac)
            beats, bpm, beats_from = await asyncio.to_thread(sound.measure, samples, None, length)
        except BaseException:
            for path in (flac, flac.with_suffix(".m4a")):
                path.unlink(missing_ok=True)
            raise
        track = track.model_copy(update={"asked_s": round(length, 2), "duration_s": round(length, 2), "bpm": bpm,
                                         "beats": beats, "beats_from": beats_from})
        sound.save_track(folder, track)
        self.apply_op(pid, "choose_track", {"id": track.id})
        return self._publish_project(pid)

    def track_file(self, pid: str, track_id: str, kind: str) -> Path:
        self.store.require(pid)
        return sound.track_file(self.project_dir(pid), track_id, kind)

    async def track_peaks(self, pid: str, track_id: str) -> Peaks:
        """How loud a take of music is over time, for the timeline to draw."""
        flac = self.track_file(pid, track_id, "flac")
        if not flac.is_file():
            raise KeyError(f"No piece of music '{track_id}'.")
        async with self._measuring:
            return await sound.peaks(flac, flac.with_suffix(".peaks.json"))

    async def asset_peaks(self, pid: str, asset_id: str) -> Peaks:
        """How loud a clip's own sound is over time. Nothing for a photo or a silent clip."""
        asset = self.asset(pid, asset_id)
        folder = self.project_dir(pid)
        nothing = Peaks(v=sound.PEAKS_V, rate=sound.PEAKS_PER_S)
        if asset.kind == "photo" or not asset.has_audio:
            return nothing
        # The small copy has the same sound and is read much faster than a 4K file.
        small = folder / asset.media.proxy if asset.media and asset.media.proxy else None
        source = small if small and small.is_file() else Path(asset.path)
        if not source.is_file():
            raise KeyError(f"'{asset.name}' is not on disk any more")
        try:
            async with self._measuring:
                return await sound.peaks(source, analysis.media_dir(folder, asset.id) / "peaks.json")
        except ToolError:  # a sound that cannot be read is drawn as no sound
            return nothing

    def remove_track(self, pid: str, track_id: str) -> ProjectView:
        """Delete a take of music from disk. This cannot be undone; the film stops using it."""
        folder = self.project_dir(pid)
        for kind in ("flac", "m4a"):
            sound.track_file(folder, track_id, kind).unlink(missing_ok=True)
        sound.track_file(folder, track_id, "flac").with_suffix(".peaks.json").unlink(missing_ok=True)
        (sound.folder(folder) / f"{track_id}.json").unlink(missing_ok=True)
        if self.store.load(pid).sound.track == track_id:
            self.apply_op(pid, "choose_track", {"id": None})
        return self._publish_project(pid)

    async def _run_music(self, job: Job, ctx: JobContext) -> None:
        pid, p = job.project_id, job.params
        folder = self.project_dir(pid)
        req = music.MusicRequest(prompt=str(p["prompt"]), duration_s=float(p["duration_s"]), seed=int(p["seed"]),
                                 bpm=p.get("bpm"))
        track = Track(prompt=req.prompt, seed=req.seed, asked_s=req.duration_s)
        flac = sound.folder(folder) / f"{track.id}.flac"

        async def progress(fraction: float, message: str) -> None:
            await ctx.progress(fraction * 0.94, message)

        if self.settings.engine == "mock":
            made = await music.mock_generate(req, flac, progress)
        else:
            state = await music.service_state(self.settings.music)
            free, need = available_gb(), self.settings.music.need_gb
            if state is None and free is not None and free < need:
                raise ModelUnavailable(
                    f"The music model needs about {need:.0f} GB of free memory and {free:.1f} GB is free. Close "
                    "something heavy (another model, a video call) and try again.")
            ctx.set_estimate(music.estimate_s(req.duration_s, cold=state is None))
            made = await music.generate(self.settings.music, req, flac, progress)
        try:
            await ctx.progress(0.95, "Finding the beat")
            await sound.small_copy(flac)
            samples = await sound.decode(flac)
            beats, bpm, beats_from = await asyncio.to_thread(sound.measure, samples, made.bpm, made.duration_s)
        except BaseException:
            for path in (flac, flac.with_suffix(".m4a")):
                path.unlink(missing_ok=True)
            raise
        track = track.model_copy(update={
            "duration_s": made.duration_s, "bpm": bpm, "key": made.key, "beats_per_bar": made.beats_per_bar,
            "beats": beats, "beats_from": beats_from, "engine": made.engine})
        sound.save_track(folder, track)
        self.apply_op(pid, "choose_track", {"id": track.id}, source="music")
        job.message = f"{story._spoken(made.duration_s)} of music" + (f", {bpm:.0f} beats a minute" if bpm else "")

    # ───────────────────────────── the film as a file ─────────────────────────────

    def make_film(self, pid: str, size: str = "1080") -> Job:
        """Queue the making of the film as a file, from the cut, the titles and the sound as they are."""
        film = self.store.load(pid)
        render.frame_size(film, size)
        try:
            render.plan(film, self.libs.load(pid).assets)  # what cannot be made is said now, not in a minute
        except render.RenderError as e:
            raise OpError(str(e)) from e
        return self.jobs.submit(Job(project_id=pid, kind="render", label=STEP_LABELS["render"], params={"size": size}))

    async def _run_render(self, job: Job, ctx: JobContext) -> None:
        pid = job.project_id
        folder = self.project_dir(pid)
        film = self.store.load(pid)
        track = film.sound.track if any(t.id == film.sound.track for t in sound.load_tracks(folder)) else None
        made = Export(file=render.free_name(folder, film.title), film_at=film.updated_at)
        render.folder(folder).mkdir(parents=True, exist_ok=True)
        out, work = render.folder(folder) / made.file, folder / "cache" / "render" / job.id
        try:
            facts = await render.render(
                film, self.libs.load(pid).assets, sound.track_file(folder, track, "flac") if track else None,
                out, work, str(job.params.get("size") or "1080"), ctx.progress)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        made = made.model_copy(update={**facts, "size_bytes": out.stat().st_size})
        atomic_write(render.folder(folder) / f"{made.id}.json", json.dumps(made.model_dump(mode="json"), indent=1))
        job.message = f"{made.file}: {story._clock(made.duration_s)}, {made.size_bytes / 1e6:.0f} MB"

    def export_file(self, pid: str, export_id: str) -> Path:
        self.store.require(pid)
        return render.export_file(self.project_dir(pid), export_id)

    def remove_export(self, pid: str, export_id: str) -> ProjectView:
        """Delete a film file from disk. This cannot be undone."""
        path = self.export_file(pid, export_id)
        path.unlink(missing_ok=True)
        (path.parent / f"{export_id}.json").unlink(missing_ok=True)
        return self._publish_project(pid)

    def reveal_export(self, pid: str, export_id: str) -> None:
        subprocess.Popen(["open", "-R", str(self.export_file(pid, export_id))])

    def _after_history(self, pid: str, moved: bool) -> ProjectView:
        if moved:
            self.bus.publish("library", {"project_id": pid})  # marks may have changed on any item
            self.bus.publish("projects", {})
        return self._publish_project(pid)

    def undo(self, pid: str) -> ProjectView:
        return self._after_history(pid, self.store.undo(pid))

    def redo(self, pid: str) -> ProjectView:
        return self._after_history(pid, self.store.redo(pid))

    # ───────────────────────────── library ─────────────────────────────

    def library(self, pid: str) -> list[AssetView]:
        self.store.require(pid)
        return library.views(self.libs.load(pid), self.store.load(pid))

    def asset(self, pid: str, asset_id: str) -> Asset:
        self.store.require(pid)
        lib = self.libs.load(pid)
        asset = lib.assets.get(asset_id) or next((a for a in lib.assets.values() if a.label == asset_id.upper()), None)
        if asset is None:
            raise KeyError(f"No item '{asset_id}' in this library")
        return asset

    def asset_file(self, pid: str, asset_id: str, what: str) -> Path:
        asset = self.asset(pid, asset_id)
        if what == "original":
            return Path(asset.path)
        rel = getattr(asset.media, what, None) if asset.media else None
        if not rel:
            raise KeyError(f"No {what} for {asset.label} yet")
        return self.project_dir(pid) / rel

    def _publish_assets(self, pid: str, ids: list[str] | None) -> None:
        if not ids or not self.bus.subscriber_count:
            return
        film, lib = self.store.load(pid), self.libs.load(pid)
        self.bus.publish("assets", {
            "project_id": pid,
            "assets": [v.model_dump(mode="json") for v in library.views(lib, film, ids)],
            "stats": library.stats(lib, film).model_dump(mode="json"),
        })

    def analyse(self, pid: str, steps: list[str] | None = None, ids: list[str] | None = None,
                force: bool = False, force_scan: bool = False) -> list[Job]:
        """Queue steps over a project's library. `steps`: any of scan, previews, look,
        speech, describe (default: all that need no large model). `ids`: only these
        items. `force`: do them again even where they are done."""
        self.store.require(pid)
        wanted = list(steps) if steps else list(AUTO_STEPS)
        steps_there = ("scan", *STEPS)  # the other kinds of job (music, cut, render) have their own way in
        unknown = [s for s in wanted if s not in steps_there]
        if unknown:
            raise OpError(f"Unknown step '{unknown[0]}'. Steps: {', '.join(steps_there)}")
        jobs = []
        for kind in ORDER:
            if kind not in wanted:
                continue
            params: dict[str, Any] = {"ids": ids, "force": force}
            if kind == "scan":
                params = {"ids": None, "force": force_scan or (force and steps == ["scan"])}
            jobs.append(self.jobs.submit(Job(project_id=pid, kind=kind, label=STEP_LABELS[kind], params=params)))
        return jobs

    def reveal(self, pid: str, asset_id: str | None = None) -> None:
        target = Path(self.asset(pid, asset_id).path) if asset_id else self.project_dir(pid)
        subprocess.Popen(["open", "-R", str(target)] if asset_id else ["open", str(target)])

    # ───────────────────────────── jobs ─────────────────────────────

    def _job_finished(self, job: Job) -> None:
        if self.store.exists(job.project_id):
            self.libs.save(job.project_id)
            self._publish_project(job.project_id)

    async def _run_job(self, job: Job, ctx: JobContext) -> None:
        pid = job.project_id
        self.store.require(pid)
        if job.kind == "scan":
            await self._run_scan(job, ctx)
        elif job.kind == "music":
            try:
                await self._run_music(job, ctx)
            except ModelUnavailable as e:
                raise ToolError(str(e)) from e
        elif job.kind == "cut":
            await self._run_cut(job, ctx)
        elif job.kind == "render":
            await self._run_render(job, ctx)
        else:
            await self._run_step(job, ctx, job.kind)

    async def _run_scan(self, job: Job, ctx: JobContext) -> None:
        pid = job.project_id
        film = self.store.load(pid)
        loop = asyncio.get_running_loop()

        def progress(fraction: float, message: str) -> None:
            loop.call_soon_threadsafe(lambda: asyncio.ensure_future(ctx.progress(fraction, message)))

        lib, summary = await asyncio.to_thread(
            ingest.scan, film, self.libs.load(pid), progress, force=bool(job.params.get("force")))
        analysis.group_photos(list(lib.assets.values()))
        self.libs.replace(pid, lib)
        parts = [f"{summary['added']} new"] if summary["added"] else []
        parts += [f"{summary['removed']} gone"] if summary["removed"] else []
        parts += [f"{len(summary['unreadable'])} unreadable"] if summary["unreadable"] else []
        job.message = f"{len(lib.assets)} items" + (f" ({', '.join(parts)})" if parts else "")
        self.bus.publish("library", {"project_id": pid})
        self.bus.publish("projects", {})

    def _todo(self, pid: str, step: Step, ids: list[str] | None, force: bool) -> list[Asset]:
        lib = self.libs.load(pid)
        assets = [lib.assets[i] for i in ids if i in lib.assets] if ids else list(lib.assets.values())
        if force:
            for a in assets:
                if library.applies(a, step):
                    library.clear(a, step)
        else:
            for a in assets:  # a failure is tried again when the step is asked for again
                a.errors.pop(step, None)
        if ids:  # asked for by id: also the items the step normally leaves out
            todo = [a for a in assets if library.missing(a, step) and (step != "speech" or speech.wanted(a))]
        else:
            todo = [a for a in assets if library.needs(a, step)]
        if step == "describe":  # clips first: there are fewer and they carry the film
            todo.sort(key=lambda a: (a.kind != "video", a.taken_at or "9999"))
        if step != "previews":
            todo = [a for a in todo if a.media is not None]
        return todo

    async def _run_step(self, job: Job, ctx: JobContext, step: Step) -> None:
        pid = job.project_id
        project_dir = self.project_dir(pid)
        film = self.store.load(pid)
        todo = self._todo(pid, step, job.params.get("ids"), bool(job.params.get("force")))
        if not todo:
            job.message = "Nothing to do"
            return
        if step == "describe":
            await self._wake_llm(ctx)
        total, done, failed = len(todo), 0, 0
        # Progress counts work, not items: a minute of video costs far more than a photo,
        # and the estimate of the time left would otherwise be wrong by a wide margin.
        work_total, work_done = sum(_work(a, step) for a in todo), 0.0
        dirty: list[str] = []
        last_flush = last_save = time.monotonic()
        noun = {"previews": "Small copies", "look": "Measured", "speech": "Listened to", "describe": "Described"}[step]

        async def one(asset: Asset) -> None:
            nonlocal done, failed, last_flush, last_save, work_done
            if stopped:
                return
            try:
                if step == "previews":
                    asset.media = await analysis.make_previews(asset, project_dir)
                elif step == "look":
                    asset.look = await analysis.measure(asset, project_dir)
                elif step == "speech":
                    if self.settings.engine == "mock":
                        asset.speech = speech.Speech(v=speech.SPEECH_V)
                    else:
                        asset.speech = await speech.transcribe(
                            asset, analysis.media_dir(project_dir, asset.id), self.settings)
                else:
                    asset.describe = await self.describer.describe(asset, project_dir, film.brief.language)
                asset.errors.pop(step, None)
            except ModelUnavailable as e:
                stopped.append(str(e))
                return
            except (ToolError, OSError, ValueError) as e:
                failed += 1
                asset.errors[step] = str(e)[:300]
                log.warning("%s failed on %s: %s", step, asset.name, e)
            done += 1
            work_done += _work(asset, step)
            dirty.append(asset.id)
            now = time.monotonic()
            if now - last_flush >= FLUSH_S or done == total:
                last_flush = now
                sent, dirty[:] = list(dirty), []
                self._publish_assets(pid, sent)
            if now - last_save >= SAVE_S:
                last_save = now
                self.libs.save(pid)
            await ctx.progress(work_done / work_total, f"{noun} {done} of {total}")

        stopped: list[str] = []  # why the model gave up, when it did
        workers = 1
        if step == "previews":
            workers = VIDEO_WORKERS
        elif step == "look":
            workers = PHOTO_WORKERS
        try:
            if step == "previews":
                # photos first: they are quick and fill the page
                photos = [a for a in todo if a.kind == "photo"]
                await _run_pool(photos, one, PHOTO_WORKERS)
                await _run_pool([a for a in todo if a.kind != "photo"], one, workers)
            else:
                await _run_pool(todo, one, workers)
        finally:
            if step == "look":
                analysis.group_photos(list(self.libs.load(pid).assets.values()))
                self.bus.publish("library", {"project_id": pid})
            self.libs.save(pid)
        job.message = f"{noun} {done - failed} of {total}" + (f", {failed} failed" if failed else "")
        if stopped:
            raise ToolError(stopped[0])
        if failed == total:
            first = next((a.errors.get(step, "") for a in todo if step in a.errors), "")
            raise ToolError(f"{STEP_LABELS[step]} failed for every item. {first}")

    async def _wake_llm(self, ctx: JobContext, room: float = 0.0) -> None:
        s = self.settings
        if s.engine == "mock" or await llmhost.reachable(s):
            return
        if not llmhost.managed(s):
            raise ToolError(llm.unreachable_message(s.llm.base_url))
        free = available_gb()
        need = s.llm.need_gb + room
        if free is not None and free < need and not llmhost.starting(s):
            raise ToolError(
                f"The language model needs about {need:.0f} GB of free memory and {free:.0f} GB is free. "
                "Close some apps and try again.")

        async def status(text: str) -> None:
            await ctx.progress(0.0, "Starting the language model (about half a minute)")

        try:
            await llmhost.wake(s, status)
        except llmhost.LLMHostError as e:
            raise ToolError(str(e)) from e
        await self.system()


def _work(asset: Asset, step: Step) -> float:
    """Roughly how much a step costs on one item, in "photos" (measured on an M5 Pro)."""
    seconds = asset.duration_s or 0.0
    if asset.kind == "photo":
        return 1.0
    if step == "previews":
        return 8.0 + seconds * 0.6
    if step == "look":
        return 4.0 + seconds * 0.3
    if step == "speech":
        return 1.0 + seconds * 0.1
    return 3.0


async def _run_pool(items: list, fn, workers: int) -> None:
    """Run `fn` over `items`, at most `workers` at a time. Cancelling the caller
    cancels what is running and starts nothing more."""
    if not items:
        return
    queue: asyncio.Queue = asyncio.Queue()
    for item in items:
        queue.put_nowait(item)

    async def worker() -> None:
        while True:
            try:
                item = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            await fn(item)

    tasks = [asyncio.create_task(worker()) for _ in range(min(workers, len(items)))]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


__all__ = ["STEPS", "JobKind", "Studio", "available_gb"]
