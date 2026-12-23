"""GET /api/system and the global SSE stream GET /api/events."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .. import titles
from ..events import sse
from .deps import StudioDep

router = APIRouter(prefix="/api")

PING_INTERVAL_S = 15.0


@router.get("/system")
async def get_system(s: StudioDep, refresh: bool = False):
    return await s.system(refresh=refresh)


@router.get("/fonts")
async def get_fonts():
    """The fonts of this Mac that a film's titles can use."""
    return {"fonts": titles.available()}


@router.post("/pick-folder")
async def pick_folder():
    """Ask for a folder with the Mac's own dialog; the app is local, so the dialog
    opens on the screen the user is sitting at. {path} or {path: null} on cancel."""
    script = 'POSIX path of (choose folder with prompt "Choose a folder of photos and videos")'
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", script, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    path = out.decode().strip()
    return {"path": path.rstrip("/") or None if path else None}


@router.get("/events")
async def events(s: StudioDep, request: Request):
    sub = s.bus.subscribe()

    async def stream():
        try:
            hello = {"system": s.system_snapshot(), "jobs": [j.model_dump(mode="json") for j in s.jobs.list()]}
            yield sse("hello", json.dumps(hello, ensure_ascii=False))
            while True:
                item = await sub.get(timeout=PING_INTERVAL_S)
                if item is None:
                    if await request.is_disconnected():
                        break
                    yield ": ping\n\n"
                    continue
                yield sse(*item)
        finally:
            s.bus.unsubscribe(sub)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )
