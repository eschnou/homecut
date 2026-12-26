"""The film as a file.

Every shot is drawn at the film's own size from the footage itself (not from the
small copies the page plays), titles lie on the shots as they do on the page, the
sound is mixed the way the page plays it, and the pieces are joined into one mp4.

How: each shot that takes time becomes a piece of H.264 with exactly its number of
frames. A photo or a title card is drawn here frame by frame and handed to ffmpeg;
a clip is cut, fitted and given its titles by ffmpeg. The pieces have the same
settings and no B-frames, so they are joined byte for byte and nothing is encoded
twice. The sound is mixed in numpy over files mapped from disk, so a long film
does not need its sound in memory.

What the page does is the reference: the numbers here (the photos' slow move, the
titles' fade, how the music goes down under a clip) are the page's, in `Player.tsx`.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import subprocess
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import titles
from .media import FFMPEG, ToolError, ffmpeg
from .models import Asset, Export, Film, Shot, TitleStyle
from .ops import OpError

try:  # HEIC from iPhones
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover - a dependency of the project
    pillow_heif = None

FPS = 30
RATE = 48000
SIZES = {"720": 720, "1080": 1080, "2160": 2160}  # the frame's short side
QUALITY = {720: 23, 1080: 20, 2160: 20}  # x264's crf: the small size is for sending, the others for keeping
WORKERS = 3  # pieces drawn at once

TITLE_FADE_S = 0.4
ZOOM = 0.07  # a photo grows or shrinks by this much while it is on screen
DRIFT = 0.016  # and slides sideways by this share of its width
LIVE_EDGE_S = 0.15  # a clip's own sound comes and goes over this long at a cut
DUCK_S = 0.25  # the music takes this long to go down under a clip, and to come back
END_FADE_S = 2.0  # the music goes out over the last seconds of the film
CEILING = 0.9  # above this the mix is eased, so that music and a loud clip never clip

Progress = Callable[[float, str], Awaitable[None]]


class RenderError(ToolError):
    """The film cannot be made as it is, and why, in words for the user."""


@dataclass
class Words:
    """A title's words and when they are on screen, in the film's seconds."""

    text: str
    t0: float
    until: float
    over: bool  # over a shot (the picture darkens a little); otherwise on a black card

    def opacity(self, t: float) -> float:
        return max(0.0, min(1.0, (t - self.t0) / TITLE_FADE_S, (self.until - t) / TITLE_FADE_S))


@dataclass
class Piece:
    """A shot that takes time in the film, in frames."""

    index: int  # its place among all shots, titles included: which way a photo moves, as on the page
    shot: Shot
    asset: Asset | None  # None: a title on a card of its own
    f0: int
    f1: int
    words: list[Words] = field(default_factory=list)

    @property
    def frames(self) -> int:
        return self.f1 - self.f0

    @property
    def t0(self) -> float:
        return self.f0 / FPS

    @property
    def t1(self) -> float:
        return self.f1 / FPS

    @property
    def still(self) -> bool:
        return self.asset is None or self.asset.kind == "photo"

    @property
    def heard(self) -> bool:
        return self.asset is not None and self.asset.kind != "photo" and self.asset.has_audio and self.shot.sound


def frame_size(film: Film, size: str) -> tuple[int, int]:
    short = SIZES.get(size)
    if short is None:
        raise RenderError(f"No size '{size}'. One of: {', '.join(SIZES)}.")
    long = short * 16 // 9
    return (short, long) if film.brief.framing == "portrait" else (long, short)


def plan(film: Film, assets: dict[str, Asset]) -> list[Piece]:
    """The film in frames: the shots that take time, each with the titles that lie on it.
    The same rule as `Story.run` and the page's `buildTimeline`."""
    if film.story is None or not film.story.shots():
        raise RenderError("There is no cut yet: there is nothing to make a film of.")
    entries: list[tuple[int, Shot, float, float]] = []
    t = 0.0
    for i, (shot, takes) in enumerate(film.story.run(film.titles.on)):
        entries.append((i, shot, t, t + takes))
        t += takes
    total, words, stop = t, [], t
    for _, shot, t0, t1 in reversed(entries):
        if shot.title is None:
            continue
        over = t1 <= t0
        # Words over a shot stay for their length, but make way for the next title and stop with the film.
        words.append(Words(shot.title, t0, min(t0 + shot.duration, stop) if over else t1, over))
        stop = t0
    pieces = []
    for i, shot, t0, t1 in entries:
        f0, f1 = round(t0 * FPS), round(t1 * FPS)
        if f1 <= f0:
            continue
        asset = assets.get(shot.asset) if shot.title is None else None
        if shot.title is None and asset is None:
            raise RenderError("A shot of the film shows an item that is no longer in the library. Take it out of "
                              "the story, or scan the folders again.")
        if asset is not None and not Path(asset.path).is_file():
            raise RenderError(f"{asset.label} ({asset.name}) is no longer where it was: the film needs the footage "
                              "itself. Put the folder back, or take the shot out.")
        mine = [w for w in words if w.t0 < t1 and w.until > t0]
        pieces.append(Piece(i, shot, asset, f0, f1, sorted(mine, key=lambda w: w.t0)))
    if not pieces or total <= 0:
        raise RenderError("The cut is empty: there is nothing to make a film of.")
    return pieces


# ───────────────────────────── titles ─────────────────────────────


@lru_cache(maxsize=32)
def _faces(path: str) -> tuple[tuple[int, str, str], ...]:
    """The faces a font file holds: (index, family, style)."""
    out = []
    for i in range(64):
        try:
            family, style = ImageFont.truetype(path, 20, index=i).getname()
        except OSError:
            break
        out.append((i, family or "", style or ""))
    return tuple(out)


def _font(name: str, bold: bool, px: float) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = titles.font_file(name)
    if path is None:
        return ImageFont.load_default(size=max(8, round(px)))
    faces = _faces(str(path)) or ((0, name, ""),)
    own = [f for f in faces if f[1].lower() == name.lower()] or list(faces)
    upright = [f for f in own if "italic" not in f[2].lower() and "oblique" not in f[2].lower()] or own
    wanted = ("bold", "demi bold", "semibold", "heavy", "black") if bold else ("regular", "roman", "book", "medium", "")
    index = next((f[0] for want in wanted for f in upright if f[2].lower() == want), upright[0][0])
    return ImageFont.truetype(str(path), max(8, round(px)), index=index)


def _width(font, text: str, spacing: float) -> float:
    return font.getlength(text) + spacing * max(0, len(text) - 1)


def _wrap(font, text: str, spacing: float, room: float) -> list[str]:
    lines, line = [], ""
    for word in text.split(" "):
        longer = f"{line} {word}" if line else word
        if line and _width(font, longer, spacing) > room:
            lines.append(line)
            line = word
        else:
            line = longer
    return [*lines, line]


def _write(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, font, fill, spacing: float) -> None:
    if not spacing:
        draw.text((x, y), text, font=font, fill=fill, anchor="ls")
        return
    for ch in text:  # letters set apart, as the page's letter-spacing does
        draw.text((x, y), ch, font=font, fill=fill, anchor="ls")
        x += font.getlength(ch) + spacing


def title_image(text: str, look: TitleStyle, w: int, h: int, over: bool) -> Image.Image:
    """A title as the page shows it (`.title` in story.css), on a clear frame. Over a
    shot, the frame also carries the darkening and the words their soft shadow."""
    em = look.size / 100 * h  # the first line; the others are 0.45 of it
    pad_x, pad_y, gap = 0.07 * w, 0.08 * w, 0.25 * em
    rows: list[tuple[str, ImageFont.FreeTypeFont, float, float, int]] = []  # text, font, size, spacing, alpha
    for n, raw in enumerate(text.split("\n")):
        size = em if n == 0 else 0.45 * em
        font = _font(look.font, look.bold and n == 0, size)
        spacing = 0.0 if n == 0 else 0.04 * size
        words = (raw.upper() if look.upper else raw).strip()
        for line in _wrap(font, words, spacing, w - 2 * pad_x) if words else [""]:
            rows.append((line, font, size, spacing, 255 if n == 0 else 235))
    heights = [1.1 * size for _, _, size, _, _ in rows]
    block = sum(heights) + gap * (len(rows) - 1)
    top = (h - block) / 2 if look.place == "center" else h - pad_y - block
    color = tuple(int(look.color[i:i + 2], 16) for i in (1, 3, 5))

    ink = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shadow = Image.new("L", (w, h), 0)
    draw, cast = ImageDraw.Draw(ink), ImageDraw.Draw(shadow)
    for (line, font, size, spacing, alpha), height in zip(rows, heights, strict=True):
        ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (size * 0.8, size * 0.2)
        x = pad_x if look.place == "bottom_left" else (w - _width(font, line, spacing)) / 2
        base = top + (height - (ascent + descent)) / 2 + ascent
        _write(draw, x, base, line, font, (*color, alpha), spacing)
        _write(cast, x, base + 0.04 * em, line, font, 140, spacing)
        top += height + gap
    out = Image.new("RGBA", (w, h), (0, 0, 0, round(255 * look.dim) if over else 0))
    if over:
        soft = shadow.filter(ImageFilter.GaussianBlur(0.225 * em))
        out.alpha_composite(Image.merge("RGBA", (Image.new("L", (w, h), 0),) * 3 + (soft,)))
    out.alpha_composite(ink)
    return out


def _faded(image: Image.Image, opacity: float) -> Image.Image:
    if opacity >= 0.999:
        return image
    out = image.copy()
    out.putalpha(image.getchannel("A").point(lambda a: round(a * opacity)))
    return out


# ───────────────────────────── pictures ─────────────────────────────


def _encoder(w: int, h: int) -> list[str]:
    """The same for every piece, so that they join. No B-frames: a piece is then a
    plain run of frames, in order, that needs no clock of its own."""
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(QUALITY.get(min(w, h), 20)), "-profile:v", "high",
            "-level", "5.1" if min(w, h) > 1080 else "4.2", "-bf", "0", "-g", str(FPS * 2), "-pix_fmt", "yuv420p",
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-an", "-f", "h264"]


def _photo(path: str, w: int, h: int) -> tuple[Image.Image, Image.Image]:
    """A photo ready to move: itself blurred and darkened to fill the frame (what shows
    around a picture of another shape), and itself fitted in the frame, a little
    larger than needed so that it stays sharp when it grows."""
    with Image.open(path) as im:
        im.draft("RGB", (w * 2, h * 2))
        im = ImageOps.exif_transpose(im).convert("RGB")
    small = ImageOps.fit(im, (max(2, w // 8), max(2, h // 8)), Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(0.025 * w / 8)).point(lambda v: round(v * 0.45))
    back = small.resize((w, h), Image.Resampling.BILINEAR).convert("RGBA")
    grow = 1 + ZOOM
    fit = min(w * grow / im.width, h * grow / im.height)
    front = im.resize((max(2, round(im.width * fit)), max(2, round(im.height * fit))), Image.Resampling.LANCZOS)
    return back, front.convert("RGBA")


def _photo_frame(back: Image.Image, front: Image.Image, w: int, h: int, index: int, p: float) -> Image.Image:
    """The frame at `p` (0 to 1) of a photo's time: the page's slow move, to the part of a pixel."""
    grow = 1 + ZOOM
    scale = 1 + ZOOM * p if index % 2 == 0 else grow - ZOOM * p
    shift = (1 if index % 4 < 2 else -1) * (p - 0.5) * DRIFT * w * scale
    k = grow / scale  # frame pixels to the pixels of `front`
    moved = front.transform((w, h), Image.Transform.AFFINE,
                            (k, 0, front.width / 2 - (w / 2 + shift) * k, 0, k, front.height / 2 - h / 2 * k),
                            resample=Image.Resampling.BICUBIC, fillcolor=(0, 0, 0, 0))
    return Image.alpha_composite(back, moved)


def _draw_still(piece: Piece, look: TitleStyle, w: int, h: int, out: Path, stop: threading.Event) -> None:
    """A photo or a title card, drawn frame by frame and handed to ffmpeg. Blocking: runs in a thread."""
    if piece.asset is None:
        back, front = Image.new("RGBA", (w, h), (0, 0, 0, 255)), None
    else:
        back, front = _photo(piece.asset.path, w, h)
    words = [(wd, title_image(wd.text, look, w, h, wd.over)) for wd in piece.words]
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{w}x{h}", "-framerate", str(FPS), "-i", "-",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", *_encoder(w, h), str(out)]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except FileNotFoundError as e:
        raise ToolError("ffmpeg was not found. Install it with `brew install ffmpeg`.") from e
    try:
        for n in range(piece.frames):
            if stop.is_set():
                proc.kill()
                return
            frame = back if front is None else _photo_frame(back, front, w, h, piece.index, n / piece.frames)
            t = (piece.f0 + n) / FPS
            for wd, image in words:
                o = wd.opacity(t)
                if o > 0:
                    frame = Image.alpha_composite(frame, _faded(image, o))
            proc.stdin.write(frame.convert("RGB").tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        if proc.wait() != 0:
            raise ToolError(f"Drawing a shot failed: {err.strip().splitlines()[-1] if err.strip() else 'ffmpeg stopped'}")
    except BrokenPipeError as e:
        err = proc.stderr.read().decode(errors="replace").strip()
        raise ToolError(f"Drawing a shot failed: {err.splitlines()[-1] if err else 'ffmpeg stopped'}") from e
    finally:
        if proc.poll() is None:
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(5)


async def _in_thread(fn: Callable, *args, stop: threading.Event | None = None):
    """`fn(*args)` in a thread, waited for even when the export is stopped: a thread cannot be
    stopped from outside, and what it still writes would outlive the work folder. `stop` tells it
    to end at its next step."""
    job = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        if stop is not None:
            stop.set()
        while not job.done():  # stopped once more meanwhile (the film, then each of its workers): wait on
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait([job])
        if not job.cancelled():
            job.exception()  # what it failed with is of no use to anyone now
        raise


async def _still_piece(piece: Piece, look: TitleStyle, w: int, h: int, out: Path) -> None:
    stop = threading.Event()  # set when the export is stopped: the thread sees it at its next frame
    await _in_thread(_draw_still, piece, look, w, h, out, stop, stop=stop)


async def _clip_piece(piece: Piece, look: TitleStyle, w: int, h: int, out: Path, work: Path) -> None:
    """A part of a clip at the film's size: fitted in the frame over itself blurred, its
    titles fading on it, exactly its number of frames."""
    asset, shot, seconds = piece.asset, piece.shot, piece.frames / FPS
    assert asset is not None
    inputs = ["-ss", f"{shot.start:.3f}", "-t", f"{seconds + 0.5:.3f}", "-i", asset.path]
    bw, bh = max(2, w // 16 * 2), max(2, h // 16 * 2)
    graph = [
        f"[0:v]fps={FPS},split=2[a][b]",
        (f"[a]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
         f"gblur=sigma={0.025 * w / 8:.2f},lutyuv=y=val*0.45,scale={w}:{h}[back]"),
        f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[front]",
        # A clip that ends before its shot does holds its last frame, so the piece is never short.
        "[back][front]overlay=(W-w)/2:(H-h)/2,tpad=stop_mode=clone:stop_duration=3[v0]",
    ]
    last = "v0"
    for n, wd in enumerate(piece.words, start=1):
        png = work / f"title_{piece.index}_{n}.png"
        await _in_thread(lambda wd=wd, png=png: title_image(wd.text, look, w, h, wd.over).save(png))
        a, b = wd.t0 - piece.t0, wd.until - piece.t0  # when the words are up, in this piece's own time
        # Words that came up during the shot before are already part of the way in: their
        # picture runs on a clock that starts `lead` earlier, and that head is cut off.
        lead = max(0.0, -a, TITLE_FADE_S - b)
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{seconds + lead + 0.5:.3f}", "-i", str(png)]
        fades = ["format=rgba"]
        if a > -TITLE_FADE_S:
            fades.append(f"fade=t=in:st={a + lead:.3f}:d={TITLE_FADE_S}:alpha=1")
        if b < seconds + TITLE_FADE_S:
            fades.append(f"fade=t=out:st={b + lead - TITLE_FADE_S:.3f}:d={TITLE_FADE_S}:alpha=1")
        if lead:
            fades.append(f"trim=start={lead:.3f},setpts=PTS-STARTPTS")
        graph.append(f"[{n}:v]{','.join(fades)}[t{n}]")
        graph.append(f"[{last}][t{n}]overlay=0:0:enable='between(t,{max(0.0, a):.3f},{b:.3f})'[v{n}]")
        last = f"v{n}"
    graph.append(f"[{last}]format=yuv420p[out]")
    await ffmpeg([*inputs, "-filter_complex", ";".join(graph), "-map", "[out]", "-frames:v", str(piece.frames),
                  *_encoder(w, h), str(out)], what=f"drawing {asset.label}")


# ───────────────────────────── sound ─────────────────────────────


def music_gain(t: np.ndarray, level: float, dips: list[tuple[float, float, float]], total: float) -> np.ndarray:
    """How loud the music is at each time of `t`: its level, down under each clip that
    is heard (`dips`: from, to, how far down), and out over the film's last seconds."""
    down = np.zeros_like(t)
    for a, b, depth in dips:
        if b + DUCK_S < t[0] or a > t[-1]:
            continue
        shape = np.clip((t - a) / DUCK_S, 0, 1) * np.clip((b + DUCK_S - t) / DUCK_S, 0, 1)
        down = np.maximum(down, depth * shape)
    return level * (1 - down) * np.clip((total - t) / END_FADE_S, 0, 1)


def _lay_music(mix: np.memmap, raw: Path, level: float, dips: list[tuple[float, float, float]], total: float) -> None:
    music = np.memmap(raw, dtype="<f4", mode="r").reshape(-1, 2)
    n, step = min(len(music), len(mix)), RATE * 10
    for i in range(0, n, step):
        j = min(n, i + step)
        t = np.arange(i, j, dtype=np.float64) / RATE
        mix[i:j] += music[i:j] * music_gain(t, level, dips, total).astype(np.float32)[:, None]


def _lay_clip(mix: np.memmap, raw: bytes, at: float, gain: float) -> None:
    sound = np.frombuffer(raw[: len(raw) // 8 * 8], dtype="<f4").reshape(-1, 2)
    i = round(at * RATE)
    sound = sound[: max(0, len(mix) - i)]
    if not len(sound):
        return
    t = np.arange(len(sound), dtype=np.float32) / RATE
    edge = np.clip(np.minimum(t / LIVE_EDGE_S, (len(sound) / RATE - t) / LIVE_EDGE_S), 0, 1)
    mix[i:i + len(sound)] += sound * (gain * edge)[:, None]


def _ease(mix: np.memmap) -> None:
    """Keep the mix under full scale: what goes over the ceiling is rounded off, not cut."""
    room, step = 1 - CEILING, RATE * 10
    for i in range(0, len(mix), step):
        part = mix[i:i + step]
        loud = np.abs(part) > CEILING
        if loud.any():
            part[loud] = np.sign(part[loud]) * (CEILING + room * np.tanh((np.abs(part[loud]) - CEILING) / room))


async def mix_sound(film: Film, pieces: list[Piece], music: Path | None, work: Path) -> Path:
    """The film's sound as the page plays it, as raw samples on disk (float, 48 kHz, stereo)."""
    total = pieces[-1].t1
    out = work / "mix.f32"
    mix = np.memmap(out, dtype="<f4", mode="w+", shape=(round(total * RATE), 2))
    heard = [p for p in pieces if p.heard]
    if music is not None:
        raw = work / "music.f32"
        await ffmpeg(["-i", str(music), "-t", f"{total:.3f}", "-vn", "-ac", "2", "-ar", str(RATE), "-f", "f32le", str(raw)],
                     what="reading the music")
        # Only a real clip in front pushes the music down, as on the page.
        dips = [(p.t0, p.t1, (1 - film.sound.duck) * p.shot.level) for p in heard if p.asset.kind == "video"]
        await _in_thread(_lay_music, mix, raw, film.sound.music_level, dips, total)
    for p in heard:
        raw_clip = await ffmpeg(["-ss", f"{p.shot.start:.3f}", "-t", f"{p.frames / FPS:.3f}", "-i", p.asset.path, "-vn",
                                 "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"], capture=True,
                                what=f"reading the sound of {p.asset.label}")
        await _in_thread(_lay_clip, mix, raw_clip, p.t0, film.sound.live_level * p.shot.level)
    await _in_thread(_ease, mix)
    mix.flush()
    del mix
    return out


# ───────────────────────────── the files ─────────────────────────────


def folder(project_dir: Path) -> Path:
    return project_dir / "exports"


def load_exports(project_dir: Path) -> list[Export]:
    out = []
    for path in sorted(folder(project_dir).glob("ex_*.json")):
        try:
            export = Export.model_validate_json(path.read_text())
        except ValueError:
            continue
        if (folder(project_dir) / export.file).is_file():  # taken away in the Finder: it is gone
            out.append(export)
    return sorted(out, key=lambda e: e.created_at)


def export_file(project_dir: Path, export_id: str) -> Path:
    if not re.fullmatch(r"ex_[0-9a-f]+", export_id):
        raise OpError("No such film file.")
    export = next((e for e in load_exports(project_dir) if e.id == export_id), None)
    if export is None:
        raise OpError("This film file is no longer there.")
    return folder(project_dir) / export.file


def free_name(project_dir: Path, title: str) -> str:
    """A file name for the film that a person would give it, and that is not taken."""
    base = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", title).strip(" .")[:80] or "Film"
    name, n = f"{base}.mp4", 1
    while (folder(project_dir) / name).exists():
        n += 1
        name = f"{base} {n}.mp4"
    return name


# ───────────────────────────── the film ─────────────────────────────


async def render(film: Film, assets: dict[str, Asset], music: Path | None, out: Path, work: Path, size: str,
                 progress: Progress) -> dict:
    """Make the film: `out` (an mp4) from the cut, the titles and the sound as they are.
    `music`: the take the film uses, as kept on disk. `work`: a folder for the pieces,
    the caller's to remove. Returns what was made: width, height, fps, duration_s."""
    w, h = frame_size(film, size)
    pieces = plan(film, assets)
    work.mkdir(parents=True, exist_ok=True)
    total_frames = pieces[-1].f1
    done = shots = 0
    queue: asyncio.Queue[tuple[int, Piece]] = asyncio.Queue()
    for item in enumerate(pieces):
        queue.put_nowait(item)

    def file(n: int) -> Path:
        return work / f"piece_{n:04d}.h264"

    async def worker() -> None:
        nonlocal done, shots
        while True:
            try:
                n, piece = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            if piece.still:
                await _still_piece(piece, film.titles, w, h, file(n))
            else:
                await _clip_piece(piece, film.titles, w, h, file(n), work)
            done, shots = done + piece.frames, shots + 1
            await progress(0.9 * done / total_frames, f"Drawing the film: {shots} of {len(pieces)} shots")

    await progress(0.0, "Drawing the film")
    tasks = [asyncio.create_task(worker()) for _ in range(min(WORKERS, len(pieces)))]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise

    await progress(0.91, "Mixing the sound")
    sound = await mix_sound(film, pieces, music, work)

    await progress(0.96, "Putting it together")
    joined = work / "film.h264"
    with joined.open("wb") as whole:
        for n in range(len(pieces)):
            with file(n).open("rb") as part:
                shutil.copyfileobj(part, whole, 1 << 20)
    tmp = out.with_name(f".{out.stem}.making.mp4")
    try:
        await ffmpeg(["-f", "h264", "-framerate", str(FPS), "-i", str(joined),
                      "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(sound),
                      "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
                      "-metadata", f"title={film.title}", "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                     what="putting the film together")
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return {"width": w, "height": h, "fps": FPS, "duration_s": round(total_frames / FPS, 2)}
