"""Shared fixtures: a tiny generated footage folder, a temp home, the mock engine.

Nothing here touches a language model or the speech model. ffmpeg is needed (the
small copies of videos are made with it)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from homecut.config import Settings
from homecut.pipeline import Studio

DEAD_LLM = "http://127.0.0.1:9/v1"  # nothing listens there: never touch a real model

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


def picture(seed: int, size: tuple[int, int] = (800, 600)) -> Image.Image:
    """A picture with enough detail to hash and to measure, different for each seed."""
    rng = np.random.default_rng(seed)
    img = Image.new("RGB", size, tuple(int(v) for v in rng.integers(40, 200, 3)))
    draw = ImageDraw.Draw(img)
    for _ in range(40):
        x, y = int(rng.integers(0, size[0])), int(rng.integers(0, size[1]))
        w, h = int(rng.integers(20, 240)), int(rng.integers(20, 240))
        draw.rectangle([x, y, x + w, y + h], fill=tuple(int(v) for v in rng.integers(0, 255, 3)))
    return img


def save_photo(path: Path, img: Image.Image, taken: str | None = None, offset: str | None = "+02:00",
               model: str = "Pixel 6 Pro") -> None:
    exif = Image.Exif()
    exif[0x010F], exif[0x0110] = "Google", model
    if taken:
        ifd = exif.get_ifd(0x8769)
        ifd[0x9003] = taken  # DateTimeOriginal
        if offset:
            ifd[0x9011] = offset  # OffsetTimeOriginal
    img.save(path, quality=90, exif=exif)


def save_video(path: Path, seconds: float = 2.0, size: str = "640x360", audio: bool = True) -> None:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"smptebars=s={size}:r=30:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:d={seconds}", "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)


@pytest.fixture(scope="session")
def footage_master(tmp_path_factory) -> Path:
    """A holiday in ten files, made once for the whole run."""
    folder = tmp_path_factory.mktemp("footage") / "Trip"
    folder.mkdir()
    # Day one. Two takes of the same picture four seconds apart: the second is soft.
    burst = picture(1)
    save_photo(folder / "PXL_20260613_081000000.jpg", burst, "2026:06:13 10:10:00")
    save_photo(folder / "PXL_20260613_081004000.jpg", burst.filter(ImageFilter.GaussianBlur(3)), "2026:06:13 10:10:04")
    save_photo(folder / "PXL_20260613_120000000.jpg", picture(2), "2026:06:13 14:00:00")
    # A Samsung file: its name is local time, and it carries no EXIF time.
    save_photo(folder / "20260613_183000.jpg", picture(3), None, model="SM-S921B")
    # After midnight still belongs to the evening before.
    save_photo(folder / "PXL_20260614_003000000.jpg", picture(4), "2026:06:14 02:30:00")
    # Day two.
    save_photo(folder / "PXL_20260614_090000000.jpg", picture(5), "2026:06:14 11:00:00")
    save_photo(folder / "IMG-20260614-WA0003.jpg", picture(6), None, model="")
    # A Live Photo: a picture and a short clip with the same name.
    save_photo(folder / "IMG_0007.JPG", picture(7), "2026:06:14 12:00:00", model="iPhone SE")
    if shutil.which("ffmpeg"):
        save_video(folder / "IMG_0007.MOV", 1.5, audio=False)
        save_video(folder / "PXL_20260614_100000000.mp4", 3.0)
    (folder / "notes.txt").write_text("not a picture")
    (folder / ".hidden.jpg").write_bytes(b"x")
    return folder


@pytest.fixture
def footage(footage_master, tmp_path) -> Path:
    """A private copy, so a test may add or delete files."""
    folder = tmp_path / "Trip"
    shutil.copytree(footage_master, folder)
    return folder


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings(home=tmp_path / "home", engine="mock")
    s.llm.base_url = DEAD_LLM
    return s


@pytest.fixture
async def studio(settings):
    st = Studio(settings)
    await st.start(health=False)
    yield st
    await st.stop()
