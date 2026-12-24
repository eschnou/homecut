"""The measuring steps of the library: small copies, and what can be read off them
without a model.

- `previews`: a thumbnail and a preview of every item; for a video also a small
  H.264 copy that any browser plays and scrubs (the originals are VP9, HEVC, 4K,
  rotated…) and a sheet of its frames in time order.
- `look`: brightness; for photos sharpness and a hash that brings near-identical
  pictures together; for videos how much the camera moves.

Everything is written under `<project>/cache/media/<asset id>/` and can be deleted:
it is made again from the footage.
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .media import HDR_DEVICE, HDR_TO_SDR, ToolError, ffmpeg, remove_quietly
from .models import Asset, Look, Media

MEDIA_V = 2  # 2: HDR clips tone-mapped to SDR (their copies were flat before)
LOOK_V = 1

THUMB_PX = 400
PREVIEW_PX = 1600
PROXY_PX = 960
PROXY_FPS = 30
TILE_PX = 320

NIGHT_BELOW = 40.0  # mean luma, of 255
# Camera movement, in % of the picture's long side per 0.2 s (see `video_look`).
FIXED_MEAN, FIXED_DRIFT = 0.1, 3.0  # as on a tripod
STEADY_MOVE = 1.2  # held by hand, standing still

# Photos taken at most this far apart that look alike are takes of one picture.
GROUP_GAP_S = 30.0
GROUP_HASH_BITS = 12  # of 64
COPY_HASH_BITS = 3  # the same picture saved twice (an edit, a messenger's copy)


def media_dir(project_dir: Path, asset_id: str) -> Path:
    return project_dir / "cache" / "media" / asset_id


def _rel(project_dir: Path, path: Path) -> str:
    return str(path.relative_to(project_dir))


# ───────────────────────────── previews ─────────────────────────────


def photo_previews(asset: Asset, project_dir: Path) -> Media:
    out = media_dir(project_dir, asset.id)
    out.mkdir(parents=True, exist_ok=True)
    with Image.open(asset.path) as im:
        im.draft("RGB", (PREVIEW_PX, PREVIEW_PX))  # JPEG: decode small, much faster
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((PREVIEW_PX, PREVIEW_PX), Image.Resampling.LANCZOS)
        im.save(out / "preview.jpg", "JPEG", quality=86)
        im.thumbnail((THUMB_PX, THUMB_PX), Image.Resampling.LANCZOS)
        im.save(out / "thumb.jpg", "JPEG", quality=80)
    return Media(v=MEDIA_V, thumb=_rel(project_dir, out / "thumb.jpg"), preview=_rel(project_dir, out / "preview.jpg"))


def sheet_times(duration_s: float) -> list[float]:
    """Where the frames of a sheet are taken: more of them for a longer clip."""
    n = 3 if duration_s < 3 else 6 if duration_s <= 20 else 9 if duration_s <= 60 else 12
    return [round((i + 0.5) * duration_s / n, 2) for i in range(n)]


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for name in ("/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def compose_sheet(frames: list[Image.Image], times: list[float]) -> Image.Image:
    """Frames left to right, top to bottom, each with its time in the corner."""
    w, h = frames[0].size
    cols = min(len(frames), 3 if w >= h else 6)
    rows = -(-len(frames) // cols)
    gap = 4
    sheet = Image.new("RGB", (cols * w + (cols - 1) * gap, rows * h + (rows - 1) * gap), (16, 16, 18))
    draw = ImageDraw.Draw(sheet)
    font = _font(15)
    for i, (frame, t) in enumerate(zip(frames, times, strict=False)):
        x, y = (i % cols) * (w + gap), (i // cols) * (h + gap)
        sheet.paste(frame, (x, y))
        label = f"{t:.1f}s"
        box = draw.textbbox((0, 0), label, font=font)
        draw.rectangle((x, y, x + box[2] + 10, y + box[3] + 8), fill=(0, 0, 0))
        draw.text((x + 5, y + 3), label, fill=(255, 255, 255), font=font)
    return sheet


async def _encode_proxy(asset: Asset, tmp: Path) -> None:
    scale = (
        (HDR_TO_SDR + "," if asset.hdr else "") +
        f"fps={PROXY_FPS},"
        f"scale='if(gte(iw,ih),min({PROXY_PX},iw),-2)':'if(gte(iw,ih),-2,min({PROXY_PX},ih))',"
        "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    )
    audio = ["-c:a", "aac", "-b:a", "128k", "-ac", "2"] if asset.has_audio else ["-an"]
    tail = ["-g", "15", *audio, "-movflags", "+faststart", "-f", "mp4", str(tmp)]
    device = HDR_DEVICE if asset.hdr else []
    try:
        await ffmpeg([*device, "-hwaccel", "videotoolbox", "-i", asset.path, "-vf", scale,
                      "-c:v", "h264_videotoolbox", "-b:v", "2600k", *tail])
        if tmp.stat().st_size > 2000:
            return
    except (ToolError, OSError):
        pass
    # The hardware encoder refuses odd sizes and more than a few sessions at once.
    await ffmpeg([*device, "-i", asset.path, "-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", *tail],
                 what=f"making a small copy of {asset.name}")


async def video_previews(asset: Asset, project_dir: Path) -> Media:
    out = media_dir(project_dir, asset.id)
    out.mkdir(parents=True, exist_ok=True)
    proxy, tmp = out / "proxy.mp4", out / "proxy.tmp"
    try:
        await _encode_proxy(asset, tmp)
        tmp.replace(proxy)
    finally:
        remove_quietly(tmp)
    duration = asset.duration_s or 1.0
    times = sheet_times(duration)
    portrait = asset.height > asset.width
    tw = TILE_PX if not portrait else max(2, round(TILE_PX * asset.width / asset.height / 2) * 2)
    th = TILE_PX if portrait else max(2, round(TILE_PX * asset.height / asset.width / 2) * 2)
    picks = "+".join(f"eq(n\\,{max(0, round(t * PROXY_FPS))})" for t in times)
    raw = await ffmpeg(
        ["-i", str(proxy), "-vf", f"select='{picks}',scale={tw}:{th}", "-fps_mode", "vfr",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture=True, what=f"reading frames of {asset.name}",
    )
    n = len(raw) // (tw * th * 3)
    if n == 0:  # shorter than its first sheet time (a GIF of a few frames): take what there is
        raw = await ffmpeg(["-i", str(proxy), "-vf", f"scale={tw}:{th}", "-frames:v", "1",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture=True)
        n, times = len(raw) // (tw * th * 3), [0.0]
    if n == 0:
        raise ToolError(f"No frame could be read from {asset.name}")
    frames = [Image.frombytes("RGB", (tw, th), raw[i * tw * th * 3 : (i + 1) * tw * th * 3]) for i in range(n)]
    times = times[:n]
    compose_sheet(frames, times).save(out / "sheet.jpg", "JPEG", quality=82)
    mid = max(0.0, duration / 2 - 1 / PROXY_FPS)
    poster = await ffmpeg(["-ss", f"{mid:.3f}", "-i", str(proxy), "-frames:v", "1", "-f", "image2pipe",
                           "-c:v", "mjpeg", "-q:v", "3", "-"], capture=True)
    with Image.open(io.BytesIO(poster)) if poster else frames[n // 2] as im:
        im = im.convert("RGB")
        im.save(out / "preview.jpg", "JPEG", quality=86)
        im.thumbnail((THUMB_PX, THUMB_PX), Image.Resampling.LANCZOS)
        im.save(out / "thumb.jpg", "JPEG", quality=80)
    return Media(
        v=MEDIA_V, thumb=_rel(project_dir, out / "thumb.jpg"), preview=_rel(project_dir, out / "preview.jpg"),
        proxy=_rel(project_dir, proxy), sheet=_rel(project_dir, out / "sheet.jpg"), sheet_times=times,
    )


async def make_previews(asset: Asset, project_dir: Path) -> Media:
    if asset.kind == "photo":
        return await asyncio.to_thread(photo_previews, asset, project_dir)
    return await video_previews(asset, project_dir)


# ───────────────────────────── look ─────────────────────────────


def dhash(gray: Image.Image) -> str:
    small = np.asarray(gray.resize((9, 8), Image.Resampling.LANCZOS), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def photo_look(preview: Path) -> Look:
    with Image.open(preview) as im:
        gray = im.convert("L")
        gray.thumbnail((512, 512), Image.Resampling.LANCZOS)
        g = np.asarray(gray, dtype=np.float32)
        lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
        brightness = float(g.mean())
        return Look(
            v=LOOK_V, brightness=round(brightness, 1), night=brightness < NIGHT_BELOW,
            sharpness=round(float(lap.var()), 1), dhash=dhash(gray),
        )


def measure_motion(frames: np.ndarray) -> tuple[float, float, float]:
    """(move, mean, drift) of grey frames taken 0.2 s apart, in % of the long side.

    How far the whole picture shifts from one frame to the next, by phase
    correlation. A camera on a tripod barely shifts; a pan or a walk does."""
    n, h, w = frames.shape
    fr = frames.astype(np.float32)
    win = np.outer(np.hanning(h), np.hanning(w))
    spec = np.fft.rfft2((fr - fr.mean(axis=(1, 2), keepdims=True)) * win)
    cross = spec[1:] * np.conj(spec[:-1])
    cross /= np.abs(cross) + 1e-6
    corr = np.fft.irfft2(cross, s=(h, w))
    idx = corr.reshape(n - 1, -1).argmax(axis=1)
    dy, dx = np.unravel_index(idx, (h, w))
    dy = np.where(dy > h // 2, dy - h, dy)
    dx = np.where(dx > w // 2, dx - w, dx)
    long_side = max(w, h)
    step = np.hypot(dx, dy) / long_side * 100
    drift = float(np.hypot(dx.sum(), dy.sum()) / long_side * 100)
    return float(np.percentile(step, 80)), float(step.mean()), drift


def steadiness(move: float, mean: float, drift: float) -> str:
    if mean <= FIXED_MEAN and drift <= FIXED_DRIFT:
        return "fixed"
    return "steady" if move <= STEADY_MOVE else "moving"


async def video_look(asset: Asset, proxy: Path) -> Look:
    portrait = asset.height > asset.width
    w = 192 if not portrait else max(2, round(192 * asset.width / asset.height / 2) * 2)
    h = 192 if portrait else max(2, round(192 * asset.height / asset.width / 2) * 2)
    raw = await ffmpeg(["-i", str(proxy), "-vf", f"fps=5,scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                       capture=True, what=f"measuring {asset.name}")
    n = len(raw) // (w * h)
    if n == 0:
        raise ToolError(f"No frame could be read from {asset.name}")
    frames = np.frombuffer(raw[: n * w * h], dtype=np.uint8).reshape(n, h, w)
    brightness = float(frames.mean())
    look = Look(v=LOOK_V, brightness=round(brightness, 1), night=brightness < NIGHT_BELOW)
    if n >= 3:
        move, mean, drift = await asyncio.to_thread(measure_motion, frames)
        look.move, look.mean, look.drift = round(move, 2), round(mean, 2), round(drift, 1)
        # a black picture has nothing to measure movement on
        look.steadiness = steadiness(move, mean, drift) if brightness > 8 else None  # type: ignore[assignment]
    return look


async def measure(asset: Asset, project_dir: Path) -> Look:
    if asset.media is None:
        raise ToolError("no preview yet")
    if asset.kind == "photo":
        return await asyncio.to_thread(photo_look, project_dir / asset.media.preview)
    if asset.media.proxy is None:
        raise ToolError("no small copy yet")
    return await video_look(asset, project_dir / asset.media.proxy)


# ───────────────────────────── grouping ─────────────────────────────


def _seconds(a: Asset) -> float | None:
    from datetime import datetime

    if not a.taken_at or a.time_precision != "second":
        return None
    return datetime.fromisoformat(a.taken_at).timestamp()


def group_photos(assets: list[Asset]) -> int:
    """Put takes of the same picture together and choose the one to show.

    Two photos are takes of one picture when they were shot within half a minute
    and look alike, or when they are the same picture saved twice (whenever).
    Sets `group`, `group_size` and `group_best` on every photo; returns the number
    of groups. The best take is the sharpest; an edited copy wins over its
    original, because somebody took the trouble.
    """
    photos = [a for a in assets if a.kind == "photo" and a.look and a.look.dhash]
    parent = {a.id: a.id for a in photos}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: str, y: str) -> None:
        parent[find(x)] = find(y)

    timed = sorted(((t, a) for a in photos if (t := _seconds(a)) is not None), key=lambda p: p[0])
    for i, (t, a) in enumerate(timed):
        for t2, b in timed[i + 1 :]:
            if t2 - t > GROUP_GAP_S:
                break
            if hamming(a.look.dhash, b.look.dhash) <= GROUP_HASH_BITS:  # type: ignore[union-attr,arg-type]
                union(a.id, b.id)
    for i, a in enumerate(photos):
        for b in photos[i + 1 :]:
            if hamming(a.look.dhash, b.look.dhash) <= COPY_HASH_BITS:  # type: ignore[union-attr,arg-type]
                union(a.id, b.id)

    groups: dict[str, list[Asset]] = {}
    for a in photos:
        groups.setdefault(find(a.id), []).append(a)
    n = 0
    for members in groups.values():
        if len(members) == 1:
            members[0].group, members[0].group_size, members[0].group_best = None, 1, True
            continue
        n += 1
        most = max(m.width * m.height for m in members)

        def quality(m: Asset, most: int = most) -> float:
            q = m.look.sharpness or 0.0  # type: ignore[union-attr]
            if m.width * m.height < 0.5 * most:
                q *= 0.6  # a messenger's small copy looks crisp at this size and is not
            return q * (1.25 if m.edited else 1.0)

        best = max(members, key=quality)
        gid = "g" + min(m.id for m in members)[1:9]
        for m in members:
            m.group, m.group_size, m.group_best = gid, len(members), m is best
    for a in assets:
        if a.kind != "photo" or not (a.look and a.look.dhash):
            a.group, a.group_size, a.group_best = None, 1, True
    return n
