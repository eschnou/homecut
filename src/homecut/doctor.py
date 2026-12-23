"""`homecut doctor`: is everything the app needs installed? Loads nothing."""

from __future__ import annotations

import shutil
import subprocess

from . import llmhost, music
from .api.app import WEB_DIST
from .config import CONFIG_PATH, load_settings
from .pipeline import available_gb


def _has_x264() -> bool:
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=10,
                             check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "libx264" in out


def run() -> int:
    s = load_settings()
    ok = True

    def line(good: bool, what: str, detail: str, fix: str = "", needed: bool = True) -> None:
        nonlocal ok
        ok = ok and (good or not needed)
        mark = "ok " if good else ("NO " if needed else "-- ")
        print(f"  {mark} {what:<16} {detail}" + (f"\n      fix: {fix}" if fix and not good else ""))

    print(f"Homecut doctor  (settings: {CONFIG_PATH if CONFIG_PATH.exists() else 'defaults'})")
    print(f"  films are kept in {s.projects_dir}")
    print("Needed:")
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        line(path is not None, tool, path or "not found", "brew install ffmpeg")
    line(_has_x264(), "film encoder", "libx264 in ffmpeg (the export)" if _has_x264() else "this ffmpeg has no libx264",
         "brew install ffmpeg")
    line((WEB_DIST / "index.html").is_file(), "the page", str(WEB_DIST) if (WEB_DIST / "index.html").is_file()
         else "not built yet", "scripts/start.sh builds it (or: cd web && npm ci && npm run build)")
    print("For the full app (each is used by one thing; without it, that thing is not offered or fails with a message):")
    whisper = shutil.which(s.speech.command)
    line(whisper is not None, "speech tool", whisper or f"`{s.speech.command}` not found: no listening for speech",
         "brew install whisper.cpp", needed=False)
    line(s.speech.model.is_file(), "speech model", str(s.speech.model),
         f"download ggml-large-v3-turbo.bin from huggingface.co/ggerganov/whisper.cpp to {s.speech.model.parent}",
         needed=False)
    start = s.llm.start_command
    line(llmhost.can_start(s) or not s.llm.managed, "language model",
         (" ".join(start) if s.llm.managed else f"you run it yourself at {s.llm.base_url}")
         if llmhost.can_start(s) or not s.llm.managed else f"`{start[0] if start else '?'}` not found: no descriptions, "
         "no editor (\"As a story\")",
         "brew install youssofal/mtplx/mtplx && mtplx pull Youssofal/Qwen4-35B-A3B-MTPLX-Optimized-Speed", needed=False)
    has_music = music.start_command_available(s.music.start_command)
    line(has_music, "music model", " ".join(music.resolve_start_command(s.music.start_command)) if has_music
         else "`acemusic` not found: no music made here (a music file of your own still works)",
         f"install ACE Music V1 Flash and say where `acemusic` is in {CONFIG_PATH} (music.start_command)", needed=False)
    free = available_gb()
    total = llmhost.physical_gb()
    print(f"  memory: {total:.0f} GB, {free:.0f} GB free now" if free is not None else f"  memory: {total:.0f} GB")
    print("All set." if ok else "Something needed is missing (see above).")
    return 0 if ok else 1
