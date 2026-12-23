"""Music from ACE Music V1 Flash, through its own local service (127.0.0.1:23765).

``POST /api/sessions`` starts a piece, ``GET .../events?since=N&progress=1`` follows
it, ``GET .../flac`` downloads it (48 kHz stereo). When the service is not running
it is started with ``settings.music.start_command`` and we wait until its models are
loaded. A service this app started is shut down after the piece, so its memory comes
back; one that was already running is never touched.

Everything is instrumental: empty lyrics make it so inside the model, and its
documentation asks for the word "instrumental" in the description, which is added
when missing. The model first rewrites the description into its own plan and may
drift from it, so the description is also sent as ``plan_caption``.

The mock engine writes a click track with ffmpeg: a pulse at the tempo asked for,
which the beat tracker and the tests can find.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import MusicSettings
from .media import ModelUnavailable, ToolError, ffmpeg, remove_quietly

logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every poll of the service otherwise

POLL_S = 0.5
READY_TIMEOUT_S = 300.0
WORKSPACE_NAME = "Homecut"  # pieces go to their own workspace in the ACE library
SHORTEST_S, LONGEST_S = 15.0, 600.0  # what the model makes in one piece
TOOL = "The music model (ACE Music)"

KNOWN_BINARIES = [
    "~/.local/bin/acemusic",
    "/opt/homebrew/bin/acemusic",
    "/usr/local/bin/acemusic",
    "/Applications/ACE Music.app/Contents/MacOS/acemusic",
]

# Seconds of work per second of music, measured on an M5 Pro;
# only used to weigh the progress bar's phases.
START_S, PLAN_S, SERVICE_START_S = 3.0, 1.5, 43.0
PER_SECOND = {"abc": 0.4, "tokens": 0.16, "dit": 0.46, "decode": 0.06}
LABELS = {"service": "Starting the music model", "start": "Waking the music model", "plan": "Planning the piece",
          "abc": "Writing the score", "tokens": "Composing", "dit": "Rendering the sound", "decode": "Finishing"}

Progress = Callable[[float, str], Awaitable[None]]


@dataclass
class MusicRequest:
    prompt: str
    duration_s: float
    seed: int
    bpm: int | None = None


@dataclass
class MusicResult:
    duration_s: float
    bpm: float | None = None
    key: str | None = None
    beats_per_bar: int = 4
    engine: str = "ace-music-v1-flash"


def estimate_s(duration_s: float, cold: bool = True) -> float:
    """About how long a piece of this length takes to make."""
    return (SERVICE_START_S if cold else 0) + START_S + PLAN_S + sum(PER_SECOND.values()) * duration_s


class _Phases:
    """Progress over phases of known weight: a fraction and a message."""

    def __init__(self, duration_s: float, cold: bool, report: Progress | None):
        d = max(duration_s, 1.0)
        weights = {"start": START_S, "plan": PLAN_S, **{k: v * d for k, v in PER_SECOND.items()}}
        self.weights = {"service": SERVICE_START_S, **weights} if cold else weights
        self.order = list(self.weights)
        self.total = sum(self.weights.values())
        self.report = report
        self.at = -1

    async def set(self, name: str, part: float = 0.0, message: str = "") -> None:
        if name not in self.weights:
            return
        i = self.order.index(name)
        if i < self.at:  # events can arrive late: never go back
            return
        self.at = i
        done = sum(self.weights[n] for n in self.order[:i]) + self.weights[name] * max(0.0, min(1.0, part))
        if self.report:
            await self.report(min(0.99, done / self.total), message or LABELS[name])


def resolve_start_command(cmd: list[str]) -> list[str]:
    """`acemusic` is often not on PATH (the desktop app, a build from source): look
    where its installers put it."""
    if not cmd:
        return cmd
    exe = cmd[0]
    if os.sep in exe:
        return [str(Path(exe).expanduser()), *cmd[1:]]
    if shutil.which(exe):
        return cmd
    for cand in KNOWN_BINARIES:
        p = Path(cand).expanduser()
        if p.name == exe and p.is_file() and os.access(p, os.X_OK):
            return [str(p), *cmd[1:]]
    return cmd


def start_command_available(cmd: list[str]) -> bool:
    resolved = resolve_start_command(cmd)
    if not resolved:
        return False
    exe = resolved[0]
    return Path(exe).is_file() if os.sep in exe else shutil.which(exe) is not None


def caption_for(prompt: str) -> str:
    caption = " ".join(prompt.split())
    if "instrumental" not in caption.lower():
        caption = f"{caption.rstrip('.').rstrip(',')}, instrumental"
    return caption[:2048]


def session_body(req: MusicRequest, workspace: str | None = None) -> dict:
    caption = caption_for(req.prompt)
    body: dict = {"caption": caption, "plan_caption": caption, "lyrics": "",
                  "duration": round(float(req.duration_s), 2), "seed": int(req.seed)}
    if req.bpm:
        body["bpm"] = round(req.bpm)
    if workspace:
        body["workspace"] = workspace
    return body


def _client(settings: MusicSettings, timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=settings.base_url.rstrip("/"), timeout=timeout)


def _error_text(r: httpx.Response) -> str:
    try:
        return str(r.json().get("error") or r.text)
    except ValueError:
        return r.text[:300]


async def service_state(settings: MusicSettings, timeout: float = 1.5) -> dict | None:
    """`/api/info` of a running ACE Music service, or None when nothing answers."""
    try:
        async with _client(settings, timeout) as c:
            ident = await c.get("/api/identity")
            if ident.status_code != 200 or ident.json().get("service") != "acemusic":
                return None
            info = await c.get("/api/info")
            return info.json() if info.status_code == 200 else {"readiness": "unknown"}
    except (httpx.HTTPError, ValueError):
        return None


# True while a music service that this process started is running. Only such a
# service is ever shut down by us.
_started_here = False


async def release(settings: MusicSettings) -> bool:
    """Shut the music service down if we started it. The next piece starts it again."""
    global _started_here
    if not _started_here or settings.keep_loaded:
        return False
    _started_here = False
    try:
        async with _client(settings, 5.0) as c:
            await c.post("/api/shutdown", json={})
    except httpx.HTTPError:
        return False
    return True


async def _run(cmd: list[str], timeout_s: float) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout_s)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        raise
    return proc.returncode or 0, out.decode(errors="replace")


async def ensure_ready(settings: MusicSettings, on_status: Callable[[str], Awaitable[None]] | None = None) -> dict:
    """Start the service if needed and wait until its models are loaded."""
    global _started_here
    state = await service_state(settings)
    if state is None:
        cmd = resolve_start_command(list(settings.start_command))
        if not start_command_available(cmd):
            raise ModelUnavailable(
                "The music model is not running and `acemusic` was not found. Install ACE Music, or set "
                "music.start_command in ~/.homecut/config.yaml to where it is.")
        if on_status:
            await on_status("Starting the music model")
        try:
            code, out = await _run(cmd, READY_TIMEOUT_S)
        except TimeoutError as e:
            raise ModelUnavailable(f"The music model did not start within {READY_TIMEOUT_S:.0f} s.") from e
        if code != 0:
            tail = "\n".join(out.strip().splitlines()[-4:])
            raise ModelUnavailable(f"The music model did not start: {tail or f'exit code {code}'}")
        _started_here = True
    deadline = time.monotonic() + READY_TIMEOUT_S
    woke = False
    while True:
        state = await service_state(settings)
        readiness = (state or {}).get("readiness")
        if readiness == "ready":
            return state or {}
        if readiness == "failed":
            raise ModelUnavailable("The music model failed to load. See ~/.config/acemusic/service.log.")
        if readiness == "cold" and not woke:
            async with _client(settings) as c:
                await c.post("/api/model/wake", json={})
            woke = True
        if time.monotonic() > deadline:
            raise ModelUnavailable(
                f"The music model was not ready within {READY_TIMEOUT_S:.0f} s (state: {readiness}).")
        if on_status:
            await on_status(f"The music model is loading ({readiness or 'starting'})")
        await asyncio.sleep(1.0)


async def _workspace_id(c: httpx.AsyncClient) -> str | None:
    """Best effort: the id of our workspace in the ACE library."""
    try:
        lib = (await c.get("/api/library")).json()
        for ws in lib.get("workspaces", []):
            if ws.get("name") == WORKSPACE_NAME:
                return ws["id"]
        lib = (await c.post("/api/library", json={"action": "create_workspace", "name": WORKSPACE_NAME})).json()
        for ws in lib.get("workspaces", []):
            if ws.get("name") == WORKSPACE_NAME:
                return ws["id"]
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return None


class _Follower:
    """Turns the service's events into progress and keeps the model's plan."""

    def __init__(self, phases: _Phases, duration_s: float):
        self.phases = phases
        self.tokens = max(1, int(25 * max(duration_s, 1.0)))  # 25 music tokens per second of sound
        self.score = max(1, int(140 * max(duration_s, 1.0)))  # about 140 score tokens per second
        self.metadata: dict = {}
        self.errors: list[str] = []
        self.samples = 0

    async def event(self, e: dict) -> None:
        kind, p = e.get("event"), self.phases
        if kind == "status":
            if e.get("status") == "queued":
                await p.set("start", 0, "Waiting: the music model is busy with another piece")
            if e.get("samples"):
                self.samples = int(e["samples"])
        elif kind in ("metadata", "metadata_preview"):
            self.metadata.update(e.get("metadata") or {})
        elif kind == "lm_progress":
            stage, tokens = e.get("stage"), int(e.get("tokens") or 0)
            if stage == "plan":
                await p.set("plan")
            elif stage == "abc":
                await p.set("abc", tokens / self.score)
            elif stage == "music":
                await p.set("tokens", tokens / self.tokens)
        elif kind == "stage_end":
            nxt = {"plan": "abc", "abc": "tokens", "music": "dit"}.get(str(e.get("stage")))
            if nxt:
                await p.set(nxt)
        elif kind == "stage_handoff":
            await p.set("dit")
        elif kind == "dit":
            end = int(e.get("end") or 0)
            await (p.set("decode") if end >= self.tokens else p.set("dit", end / self.tokens))
        elif kind == "error":
            self.errors.append(str(e.get("message") or "unknown error"))

    async def snapshot(self, s: dict | None) -> None:
        if not s:
            return
        stage, cur, total = s.get("stage"), s.get("current"), s.get("total")
        if not isinstance(cur, int) or not isinstance(total, int) or total <= 0:
            return
        if stage in ("first_window", "music"):
            await self.phases.set("tokens", cur / total)
        elif stage == "dit":
            await self.phases.set("dit", cur / total)


def _result(metadata: dict, duration_s: float) -> MusicResult:
    bpm, sig = metadata.get("bpm"), metadata.get("timesignature")
    try:
        beats = int(str(sig).split("/")[0]) if sig else 4
    except ValueError:
        beats = 4
    return MusicResult(duration_s=round(duration_s, 3), bpm=float(bpm) if isinstance(bpm, (int, float)) else None,
                       key=metadata.get("keyscale") or None, beats_per_bar=beats if 1 <= beats <= 12 else 4)


async def audio_duration(path: Path) -> float | None:
    try:
        p = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        return None
    out, _ = await p.communicate()
    try:
        return float(out.decode().strip())
    except ValueError:
        return None


async def _stop(settings: MusicSettings, song_id: str) -> None:
    with contextlib.suppress(httpx.HTTPError):
        async with _client(settings, 5.0) as c:
            await c.post(f"/api/sessions/{song_id}/stop", json={})


async def generate(settings: MusicSettings, req: MusicRequest, output: Path, progress: Progress | None) -> MusicResult:
    """Make one piece and write it to `output` (.flac)."""
    if not req.prompt.strip():
        raise ToolError("The music has no description: say how it should sound first.")
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.stem}.{uuid.uuid4().hex[:8]}.part.flac")
    song_id: str | None = None
    try:
        state = await service_state(settings)
        cold = state is None or state.get("readiness") != "ready"
        phases = _Phases(req.duration_s, cold, progress)

        async def status(message: str) -> None:
            await phases.set("service" if cold else "start", 0, message)

        await ensure_ready(settings, status)
        await phases.set("start")
        follower = _Follower(phases, req.duration_s)
        async with _client(settings) as c:
            r = await c.post("/api/sessions", json=session_body(req, await _workspace_id(c)))
            if r.status_code == 503:
                raise ModelUnavailable("The music model is still loading; try again in a moment.")
            if r.status_code != 200:
                raise ToolError(f"{TOOL} refused the request: {_error_text(r)}")
            song_id = r.json()["id"]
            seen = 0
            while True:
                r = await c.get(f"/api/sessions/{song_id}/events", params={"since": seen, "progress": 1})
                if r.status_code != 200:
                    raise ToolError(f"{TOOL} stopped answering: {_error_text(r)}")
                page = r.json()
                for e in page.get("events", []):
                    seen = max(seen, int(e.get("seq", seen)))
                    await follower.event(e)
                await follower.snapshot(page.get("progress"))
                st = page.get("status")
                if st == "complete":
                    break
                if st in ("failed", "stopped", "paused"):
                    why = follower.errors[-1] if follower.errors else f"the piece was {st} in ACE Music"
                    raise ToolError(f"{TOOL} failed: {why}")
                await asyncio.sleep(POLL_S)
            await phases.set("decode", 0.5, "Fetching the piece")
            async with c.stream("GET", f"/api/sessions/{song_id}/flac") as audio:
                if audio.status_code != 200:
                    await audio.aread()
                    raise ToolError(f"Could not fetch the piece: {_error_text(audio)}")
                with tmp.open("wb") as f:
                    async for chunk in audio.aiter_bytes():
                        f.write(chunk)
        duration = await audio_duration(tmp) or (follower.samples / 48000 if follower.samples else req.duration_s)
        os.replace(tmp, output)
        song_id = None  # finished: nothing to stop
        return _result(follower.metadata, duration)
    except asyncio.CancelledError:
        if song_id:
            await asyncio.shield(_stop(settings, song_id))
        raise
    except httpx.HTTPError as e:
        if song_id:
            await _stop(settings, song_id)
        raise ModelUnavailable(f"Lost the connection to the music model at {settings.base_url} ({e}).") from e
    finally:
        remove_quietly(tmp)
        with contextlib.suppress(Exception):
            await asyncio.shield(release(settings))


async def mock_generate(req: MusicRequest, output: Path, progress: Progress | None) -> MusicResult:
    """A click track at the tempo asked for (120 when none is): no model involved."""
    bpm = float(req.bpm or 120)
    beat = 60.0 / bpm
    output.parent.mkdir(parents=True, exist_ok=True)
    if progress:
        await progress(0.3, "Composing (mock)")
    # a short decaying tone on every beat, a higher one on the first of each bar
    tone = (f"0.5*sin(2*PI*(220+220*lt(mod(t\\,{4 * beat:.6f})\\,{beat / 2:.6f}))*t)"
            f"*exp(-18*mod(t\\,{beat:.6f}))")
    await ffmpeg(["-f", "lavfi", "-i", f"aevalsrc={tone}:s=48000:d={req.duration_s:.3f}", "-ac", "2",
                  "-c:a", "flac", str(output)], what="writing the mock music")
    if progress:
        await progress(0.95, "Finishing")
    return MusicResult(duration_s=round(req.duration_s, 3), bpm=bpm, key="A minor", engine="mock")
