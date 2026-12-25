"""ffmpeg and ffprobe, run as subprocesses that die with the task that awaits them."""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from pathlib import Path

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


# HDR clips (HLG or PQ) brought to the SDR BT.709 of the film. Homebrew's ffmpeg has no
# zscale, so VideoToolbox does the tone mapping: the frames come upright from the decoder,
# go to the GPU, are converted by scale_vt and come back. setparams tells the filters that
# follow about the new matrix; without it they convert the colours back to BT.2020.
# Put HDR_DEVICE before the inputs and HDR_TO_SDR first in the clip's filter chain.
HDR_DEVICE = ["-init_hw_device", "videotoolbox=vt", "-filter_hw_device", "vt"]
HDR_TO_SDR = ("format=p010le,hwupload,"
              "scale_vt=color_matrix=bt709:color_primaries=bt709:color_transfer=bt709,"
              "hwdownload,format=p010le,"
              "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709")


class ModelUnavailable(RuntimeError):
    """The language model cannot answer right now (not running, out of memory, busy
    restarting). Nothing is wrong with the item that was being worked on, so the
    job stops there instead of failing every item after it."""


class ToolError(RuntimeError):
    """A tool (ffmpeg, the speech model, the language model) failed. The message is for the user."""


async def ffmpeg(args: list[str], *, capture: bool = False, what: str = "ffmpeg") -> bytes:
    """Run `ffmpeg -y -hide_banner -loglevel error -nostdin <args>`. With `capture`,
    returns what it wrote to standard output (use an output of `-`). Cancelling the
    awaiting task kills ffmpeg. Raises ToolError with the end of its messages."""
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostdin", *args]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as e:
        raise ToolError("ffmpeg was not found. Install it with `brew install ffmpeg`.") from e
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        raise
    if proc.returncode != 0:
        tail = "\n".join(err.decode(errors="replace").strip().splitlines()[-4:])
        raise ToolError(f"{what} failed: {tail or f'exit code {proc.returncode}'}")
    return out or b""


def remove_quietly(*paths: Path | None) -> None:
    for p in paths:
        if p is not None:
            with contextlib.suppress(OSError):
                p.unlink()
