"""What is in a photo or a clip, as the local language model sees it.

One request per item, with no memory of the others: a photo as one picture, a
clip as its sheet of frames in time order plus what is said in it. The model
answers with one JSON object. It is asked for what an editor would write in a
log (who, what, where, how it is framed) and for a first opinion on how much the
family will want to see it again. The opinion is one input to the score, never
the decision: `scoring.py` combines it with what was measured and what the user
marked.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

from .agent import jsonrepair, llm
from .config import Settings
from .media import ModelUnavailable, ToolError
from .models import Asset, Describe

log = logging.getLogger("homecut.describe")

DESCRIBE_V = 1
PHOTO_PX = 768
SHEET_PX = 1280

SHOTS = ("wide", "medium", "close", "selfie", "detail", "other")
ISSUES = ("blurry", "dark", "overexposed", "obstructed", "eyes closed", "accidental", "screenshot", "document")

SYSTEM = f"""You log family holiday footage for a film editor. You are shown one item: a photo, or frames \
of one video clip in time order (each frame carries its time in seconds). Describe only what is visible. \
Do not invent names, places or relations.

Answer with one JSON object and nothing else:
{{
  "caption": "one sentence: who or what, doing what, where. For a clip, what happens from start to end",
  "tags": ["3 to 8 lowercase words an editor would search for"],
  "people": 0,
  "shot": "one of: {', '.join(SHOTS)}",
  "setting": "two or three words: beach at sunset, restaurant terrace, inside a car",
  "issues": ["any of: {', '.join(ISSUES)}"],
  "interest": 3,
  "reason": "a few words on why that interest"
}}

"people" is the number of people clearly visible. "issues" is an empty list when the picture is fine.
"interest" is how much a family would want this in the film of their trip:
5 = a moment to keep: faces with emotion, people doing something together, action, a striking view with the family in it
4 = good: clear, pleasant, shows who was there or what the place was like
3 = usable as context: scenery, food, details, a posed picture like many others
2 = weak: nothing happens, people from behind or far away, cluttered
1 = not for a film: accidental, unreadable, a screenshot, a document, a ticket"""


class Describer(Protocol):
    async def describe(self, asset: Asset, project_dir: Path, language: str = "") -> Describe: ...


def image_url(path: Path, max_px: int) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def facts(asset: Asset, language: str = "") -> str:
    """What is already known about the item, for the model: short and factual."""
    from .library import speaks

    lines = []
    if asset.kind == "photo":
        lines.append("A photo.")
    else:
        what = {"live": "The short clip recorded with a photo", "animation": "An animated picture"}.get(asset.kind, "A video clip")
        lines.append(f"{what}, {asset.duration_s or 0:.0f} seconds long. The frames are in time order.")
    if asset.taken_at and asset.time_precision == "second":
        lines.append(f"Shot at {asset.taken_at[11:16]}.")
    if asset.look and asset.look.steadiness:
        lines.append({"fixed": "The camera does not move.", "steady": "The camera is held steady.",
                      "moving": "The camera moves."}[asset.look.steadiness])
    if asset.speech and asset.speech.music:
        lines.append("Music is playing.")
    if speaks(asset, language):
        lines.append(f'Someone says ({asset.speech.language or "?"}): "{asset.speech.text[:500]}"')  # type: ignore[union-attr]
    elif asset.kind == "video" and asset.speech is not None and not asset.speech.music:
        lines.append("Nobody speaks.")
    return " ".join(lines)


def parse(text: str, model: str) -> Describe:
    """The model's answer as a Describe. Raises ToolError when no object can be read."""
    try:
        data = jsonrepair.parse_args(text)
    except ValueError as e:
        raise ToolError(f"The model did not answer with JSON: {text[:120]!r}") from e
    if not isinstance(data, dict) or not data.get("caption"):
        raise ToolError(f"The model's answer has no caption: {text[:120]!r}")

    def words(value: Any, limit: int) -> list[str]:
        items = value if isinstance(value, list) else str(value or "").split(",")
        return [str(x).strip().lower() for x in items if str(x).strip()][:limit]

    def number(value: Any, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(float(value))))
        except (TypeError, ValueError):
            return default

    shot = str(data.get("shot") or "").strip().lower()
    return Describe(
        v=DESCRIBE_V, model=model, caption=str(data["caption"]).strip(), tags=words(data.get("tags"), 8),
        people=number(data.get("people"), 0, 0, 99), shot=shot if shot in SHOTS else "other",
        setting=str(data.get("setting") or "").strip().lower()[:60],
        issues=[i for i in words(data.get("issues"), 6) if i in ISSUES],
        interest=number(data.get("interest"), 3, 1, 5), reason=str(data.get("reason") or "").strip()[:200],
    )


BUSY_WAITS_S = (3, 6, 12, 20, 30, 60, 60, 60)  # waits before trying again when the model has no room


def unavailable_message(error: Exception) -> str:
    text = str(error)
    if "insufficient memory" in text or "507" in text:
        return ("The language model has no memory left to work with: other apps on this Mac are using it. "
                "Close some apps, then run Describe again; it carries on where it stopped.")
    return f"The language model is not answering right now ({text[:160]}). Run Describe again in a moment."


class LLMDescriber:
    """Asks the OpenAI-compatible local server. Start the server first (`llmhost.wake`)."""

    def __init__(self, settings: Settings):
        from openai import AsyncOpenAI

        self.settings = settings
        self._client = AsyncOpenAI(
            base_url=settings.llm.base_url, api_key=settings.llm.api_key or "local",
            timeout=settings.llm.request_timeout_s, max_retries=0,
        )
        self._model: str | None = None

    async def describe(self, asset: Asset, project_dir: Path, language: str = "") -> Describe:
        import openai

        if asset.media is None:
            raise ToolError("no preview yet")
        if self._model is None:
            self._model = await llm.resolve_model(self.settings)
        if asset.kind == "photo" or not asset.media.sheet:
            url = image_url(project_dir / asset.media.preview, PHOTO_PX)
        else:
            url = image_url(project_dir / asset.media.sheet, SHEET_PX)
        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": facts(asset, language)},
                {"type": "image_url", "image_url": {"url": url}},
            ]},
        ]
        answer = None
        for wait in (*BUSY_WAITS_S, None):
            try:
                answer = await self._client.chat.completions.create(
                    model=self._model, messages=messages, max_tokens=self.settings.llm.max_tokens,  # type: ignore[arg-type]
                    temperature=self.settings.llm.temperature, reasoning_effort="none",  # type: ignore[arg-type]
                )
                break
            except openai.APIConnectionError as e:
                self._model = None  # it may come back as another model
                raise ModelUnavailable(llm.unreachable_message(self.settings.llm.base_url)) from e
            except openai.APIStatusError as e:
                if e.status_code not in (429, 502, 503, 507):
                    raise ToolError(f"The local model returned an error: {str(e)[:300]}") from e
                # Short of memory or busy: the server frees its caches and usually has room a
                # few seconds later. Only when it still refuses after four minutes does the job stop.
                if wait is None:
                    raise ModelUnavailable(unavailable_message(e)) from e
                log.info("the model is short of memory or busy (%s); trying again in %ss", e.status_code, wait)
                await asyncio.sleep(wait)
            except openai.APIError as e:
                raise ToolError(f"The local model returned an error: {str(e)[:300]}") from e
        assert answer is not None
        text = (answer.choices[0].message.content or "") if answer.choices else ""
        if not text.strip():
            # An empty answer is what a server that is shutting down sends: not this item's fault.
            raise ModelUnavailable("The language model answered with nothing. It may be restarting.")
        return parse(text, self._model)


class MockDescriber:
    """Placeholder answers without a model: for tests and UI work."""

    async def describe(self, asset: Asset, project_dir: Path, language: str = "") -> Describe:
        seed = int(asset.id[1:9], 16)
        return Describe(
            v=DESCRIBE_V, model="mock", caption=f"Placeholder description of {asset.name}.",
            tags=["mock", asset.kind, asset.orientation], people=seed % 4, shot=SHOTS[seed % len(SHOTS)],
            setting="nowhere in particular", issues=[], interest=1 + seed % 5, reason="made up for testing",
        )
