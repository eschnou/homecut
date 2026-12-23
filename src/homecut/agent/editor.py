"""The editor: the language model proposes a cut the way a person would.

It is given the brief and a map of the library (its moments), looks closer where
it wants to (it opens moments, searches, looks at pictures), then proposes the
film as chapters: what is shown, in which order, under which names and titles,
and why. `story.compose` turns that plan into a cut and says what is wrong with
it (too long, an item that does not exist, a picture shown twice…), and the
model corrects it until it holds.

The split is deliberate. The model decides what only a reader of the footage can
decide: which moments matter, how the film opens and ends, what a chapter is. The
arithmetic keeps what it is good at: how long a shot lasts, which part of a clip,
the length asked for. Nothing here changes a film: the caller applies the result
(one `set_story`, one undo step) or just shows it.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .. import moments as moments_mod
from .. import story
from ..describe import image_url
from ..models import TITLE_S, AssetView, Film, Story
from .jsonrepair import ArgsError, parse_args
from .llm import LLM, LLMError, RequestOptions
from .stream import RoundAccumulator

log = logging.getLogger("homecut.editor")

MAX_ROUNDS = 30
MAX_PROPOSALS = 7  # after this many refused plans, the best one so far is what there is
OPEN_AT_ONCE = 8
LISTED = 16  # items of a moment shown at once, the best first
ON_THE_MAP = 2  # items the map shows under each moment
HOLDS = 2  # times one kind of weakness can hold a plan back
WORTH_OPENING = 75  # an unseen item scoring this much is worth a look before the film is settled
FOUND = 16
LOOK_AT_ONCE = 4
LOOK_PX = 768

Event = Callable[[dict], None]


@dataclass
class Proposal:
    title: str = ""
    idea: str = ""
    chapters: list[dict] = field(default_factory=list)  # {name, title, why, items}
    story: Story | None = None
    problems: list[str] = field(default_factory=list)
    remarks: list[str] = field(default_factory=list)
    note: str = ""  # what the editor said at the end
    accepted: bool = False
    rounds: int = 0
    tools: list[dict] = field(default_factory=list)  # {name, args, summary}
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0


SYSTEM = """You are a film editor. You cut family films from the photos and clips a family shot on a trip or an occasion. You work for them: the film is for the people who were there, to watch together and smile.

How you work:
1. Read the brief and the map of the library. The map lists the moments of the footage, in order: when, how many photos and clips, the best score in it, where it is and what it shows. Under each moment are its best items; the others are there too, unseen until you open the moment.
2. Look closer before you choose. Open every moment that could carry the film with open_moments (several at once, call it again for the rest): a film cut from the map alone misses what is in the footage. Use search to find something specific. Use look when words are not enough to choose between items (it costs time: only when it matters).
3. Decide what the film is: how it opens, what its big moments are, how it ends. Then call propose_cut with the whole film.
4. propose_cut answers with the film's real length and what is wrong or weak. Correct the plan and call it again until it is accepted. Then say in two or three sentences what film you made, and stop.

What makes a good cut:
- It tells the occasion, it does not list it. An opening that says where we are and who is there, a build-up, high points, a close that feels like an end.
- Chapters are the parts of the story, not the calendar: an arrival, an afternoon by the pool, a night out, a last morning. A day can be two chapters; two quiet days can be one. Three to seven chapters for a film of a few minutes. Name them the way the family would say it ("First night at Ushuaïa"), from what the footage shows; never invent a place or a name you have not read.
- A chapter's title is the few words shown on screen when it opens. Give one to the chapters that start something new; leave it empty where the film should just flow. The first chapter's title opens the film.
- Variety: wide views and faces, day and night, quiet and loud. Not five shots in a row of the same thing, even when they all score high. People matter more than scenery: the family wants to see themselves.
- Keep things in the order they happened, chapter after chapter and inside each chapter, unless you open with one strong picture from later. Items are shown in the order you list them; the last item of the last chapter is the picture the film ends on: choose it.
- Scores say how good an item looks (sharp, well lit, interesting), not how much it matters to the story. Prefer high scores, but a weaker picture of a moment that matters beats a fourth excellent one of the same stage.
- Clips bring life. A clip marked "speaks" has someone of the family talking: those are precious.
- Items the user KEPT must be in the film.

Each item's line gives the seconds it will take in the film. {titles_take} Add them up to aim at the length asked for. Only use labels you have read in a tool's answer (P014, V003). Write names, titles and reasons in {language}.
"""


def _titles_take(film: Film) -> str:
    """What a title costs in time, for the model's sums."""
    if film.titles.on == "black":
        return f"Each title is a card of its own and takes {TITLE_S:g} seconds."
    return ("A title takes no time of its own: its words lie over the first seconds of the chapter's first item "
            "while it plays, so open a titled chapter on an item that can carry words.")


def _day_name(day: str) -> str:
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def _clock(at: str) -> str:
    return at[11:16] if len(at) >= 16 else "?"


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _kind(remark: str) -> str:
    """What a remark is about, so that the same weakness in other words is not new."""
    return next((key for key in ("Not where", "runs over", "Clips are", "nearly the same", "not opened")
                 if key in remark), remark)


class Desk:
    """What the editor has on its desk: the film's brief, the usable items, the moments,
    and the tools to look at them."""

    def __init__(self, film: Film, views: list[AssetView], project_dir: Path | None = None):
        self.film = film
        self.views = views
        self.project_dir = project_dir
        self.pool = story.candidates(views, film.brief.framing)
        self.by_label = {v.label.upper(): v for v in self.pool}
        self.moments = moments_mod.find(self.pool)
        self.moment_of = {v.id: m.id for m in self.moments for v in m.items}
        self.undated = [v for v in self.pool if v.id not in self.moment_of]
        self.proposal = Proposal()
        self.best: Proposal | None = None
        self.proposals = 0
        self.seen: set[str] = set()  # ids of the items the editor has read a line about
        self.told: set[str] = set()  # remarks already made: said again, the editor means it
        self.held: dict[str, int] = {}  # how often each kind of remark has held a plan back
        self.images: list[tuple[str, str]] = []

    # ── what the model reads ──

    def line(self, v: AssetView) -> str:
        length = story.shot_length(v)
        if v.kind == "photo":
            what = "photo"
        else:
            sound = "speaks" if v.speaks else "music playing" if v.speech and v.speech.music else "live sound"
            what = f"clip {v.duration_s or 0:.0f}s, {sound}"
        parts = [f"{v.label}  {what}  {_clock(v.taken_at or '')}  {length:.1f}s in the film  score {v.score}"]
        if v.pick == "keep":
            parts.append("KEPT")
        d = v.describe
        text = _short(d.caption, 110) if d and d.caption else "(not described)"
        if d and d.people:
            text += f" [{d.people} people]"
        if v.speaks and v.speech and v.speech.text:
            text += f' says: "{_short(v.speech.text, 90)}"'
        if v.note:
            text += f" (the user's note: {_short(v.note, 80)})"
        return "  ".join(parts) + " | " + text

    def map(self) -> str:
        lines = []
        day = None
        for m in self.moments:
            if m.day != day:
                day = m.day
                lines.append(f"\n{story.day_title(day)}")
            span = _clock(m.start) if _clock(m.start) == _clock(m.end) else f"{_clock(m.start)}-{_clock(m.end)}"
            count = ", ".join(x for x in (f"{m.photos} photos" if m.photos else "", f"{m.clips} clips" if m.clips else "")
                              if x)
            said = f", {m.said()} with speech" if m.said() else ""
            kept = sum(1 for v in m.items if v.pick == "keep")
            lines.append(f"{m.id}  {span}  {count}{said}  best {m.best}{f'  {kept} KEPT' if kept else ''}  "
                         f"{m.place() or '?'}: {', '.join(m.shows(5))}")
            front = self._front(m)
            self.seen.update(v.id for v in front)
            lines += ["    " + self.line(v) for v in front]
        if self.undated:
            lines.append(f"\nWith no date: {', '.join(v.label for v in self.undated[:30])}")
        return "\n".join(lines).strip()

    def _front(self, m: moments_mod.Moment) -> list[AssetView]:
        """What the map shows of a moment: its best photo and its best clip, or its two best."""
        ranked = sorted(m.items, key=lambda v: (-(v.pick == "keep"), -v.score, v.label))
        front = [next((v for v in ranked if v.kind == kind), None) for kind in ("photo", "video")]
        chosen = [v for v in front if v is not None]
        chosen += [v for v in ranked if v not in chosen]
        return sorted(chosen[:ON_THE_MAP], key=lambda v: (v.taken_at or "", v.label))

    def brief(self) -> str:
        b = self.film.brief
        material = {"mix_photos": "photos and clips, photos leading", "mix_videos": "photos and clips, clips leading",
                    "photos": "photos only", "videos": "clips only"}[b.material]
        sound = {"music_live": "music, with the clips' own sound where it is worth hearing", "music": "music only",
                 "live": "the clips' own sound", "song": "a song of the family's"}[b.sound]
        framing = {"any": "", "landscape": " Landscape items only (the others are not in the map).",
                   "portrait": " Portrait items only (the others are not in the map)."}[b.framing]
        days = sorted({m.day for m in self.moments})
        minutes = b.duration_s / 60
        return (
            f'The film: "{self.film.title}". {len(self.pool)} usable items over {len(days)} days '
            f"({_day_name(days[0])} to {_day_name(days[-1])}), in {len(self.moments)} moments.\n"
            f"The brief: about {minutes:g} minutes ({b.duration_s} s, roughly {round(b.duration_s / 3.6)} shots), "
            f"{material}, {sound}.{framing}\n"
            "A night out counts with the day it began on, so 01:30 under Saturday is the night from Saturday to Sunday."
        ) if days else f'The film: "{self.film.title}". The library has nothing usable yet.'

    # ── tools ──

    def open_moments(self, ids: list[str]) -> tuple[bool, str, str]:
        wanted = [str(i).strip().upper() for i in ids][:OPEN_AT_ONCE]
        by = {m.id: m for m in self.moments}
        out, seen = [], 0
        for mid in wanted:
            m = by.get(mid)
            if m is None:
                out.append(f"{mid}: there is no such moment (they go from M01 to M{len(self.moments):02d}).")
                continue
            items = sorted(m.items, key=lambda v: (-(v.pick == "keep"), -v.score, v.label))
            shown = sorted(items[:LISTED], key=lambda v: (v.taken_at or "", v.label))
            seen += len(shown)
            self.seen.update(v.id for v in shown)
            out.append(f"{m.id}  {story.day_title(m.day)} {_clock(m.start)}-{_clock(m.end)}  {m.place()}")
            out += ["  " + self.line(v) for v in shown]
            if len(items) > LISTED:
                out.append(f"  … and {len(items) - LISTED} weaker ones (best of them: score {items[LISTED].score}).")
        if len(ids) > OPEN_AT_ONCE:
            out.append(f"(Only {OPEN_AT_ONCE} moments at once: ask again for the others.)")
        return seen > 0, f"{seen} items of {', '.join(wanted)}", "\n".join(out)

    def search(self, words: str, kind: str = "") -> tuple[bool, str, str]:
        terms = [w for w in words.lower().replace(",", " ").split() if len(w) > 1]
        if not terms:
            return False, "Nothing to search for", "Give one or more words."
        hits = []
        for v in self.pool:
            if kind in ("photo", "clip") and (v.kind == "photo") != (kind == "photo"):
                continue
            d = v.describe
            hay = " ".join([v.label, d.caption if d else "", " ".join(d.tags) if d else "", d.setting if d else "",
                            v.speech.text if v.speaks and v.speech else "", v.note]).lower()
            n = sum(1 for t in terms if t in hay)
            if n:
                hits.append((n, v))
        hits.sort(key=lambda h: (-h[0], -h[1].score, h[1].label))
        if not hits:
            return True, f'Nothing for "{words}"', f'No item mentions "{words}". Captions are short: try another word.'
        self.seen.update(v.id for _, v in hits[:FOUND])
        lines = [f"{self.moment_of.get(v.id, '--')}  {_day_name(v.day or '')}  " + self.line(v) for _, v in hits[:FOUND]]
        more = f"\n… and {len(hits) - FOUND} more." if len(hits) > FOUND else ""
        return True, f'{len(hits)} items for "{words}"', "\n".join(lines) + more

    def look(self, items: list[str]) -> tuple[bool, str, str]:
        if self.project_dir is None:
            return False, "No pictures here", "Pictures cannot be shown here: choose from the descriptions."
        said, shown = [], 0
        for raw in items[:LOOK_AT_ONCE]:
            label = str(raw).strip().upper()
            v = self.by_label.get(label)
            if v is None or v.media is None:
                said.append(f"{label}: no such item.")
                continue
            file = v.media.sheet if v.kind == "video" and v.media.sheet else v.media.preview
            try:
                url = image_url(self.project_dir / file, LOOK_PX)
            except OSError:
                said.append(f"{label}: its picture could not be read.")
                continue
            self.images.append((f"{label}" + (" (frames of the clip, in order)" if v.kind == "video" else ""), url))
            said.append(f"{label}: shown below.")
            shown += 1
        return shown > 0, f"Looked at {shown} items", "\n".join(said)

    def propose_cut(self, title: str, idea: str, chapters: list[Any]) -> tuple[bool, str, str]:
        self.proposals += 1
        clean: list[dict] = []
        for c in chapters if isinstance(chapters, list) else []:
            if not isinstance(c, dict):
                continue
            items = c.get("items") or []
            if isinstance(items, str):
                items = items.replace(",", " ").split()
            clean.append({"name": str(c.get("name") or "").strip(), "title": str(c.get("title") or "").strip(),
                          "why": str(c.get("why") or "").strip(), "items": [str(i).strip().upper() for i in items]})
        made, problems, remarks = story.compose(self.film, self.views, clean)
        unseen = self._unseen({label for c in clean for label in c["items"]})
        if unseen:
            remarks.append("You chose from moments you have not opened, and they hold good items you have not seen: "
                           + ", ".join(unseen) + ". Open them and see whether one serves the film better.")
        if not clean:
            problems = ["The plan has no chapters: give `chapters`, each with `name` and `items`."]
        # A weakness holds the plan back the first time it is seen: said again, the editor means it.
        news = [r for r in remarks if r not in self.told and self.held.get(_kind(r), 0) < HOLDS]
        self.told.update(remarks)
        held = bool(news) and not problems and self.proposals < MAX_PROPOSALS
        if held:
            for kind in {_kind(r) for r in news}:
                self.held[kind] = self.held.get(kind, 0) + 1
        p = Proposal(title=str(title or "").strip(), idea=str(idea or "").strip(), chapters=clean, story=made,
                     problems=problems, remarks=remarks, accepted=not problems and not held)
        # Kept even when refused: if the model never gets it right, the closest plan is still worth showing.
        if self.best is None or p.accepted or (not self.best.accepted and len(p.problems) <= len(self.best.problems)):
            self.best = p
        pictures = len(made.pictures())
        titles = len(made.shots()) - pictures
        on = self.film.titles.on
        length = story._clock(made.duration(on))
        cards = f" ({titles * TITLE_S:g} s)" if on == "black" else ""
        head = (f"The plan makes a film of {length} with {pictures} shots"
                + (f" and {titles} titles{cards}" if titles else "") + f" in {len(made.sections)} chapters.")
        if held:
            return False, f"Held back: {_short(news[0], 90)}", (
                f"{head} It holds, but it can be better:\n- " + "\n- ".join(news[:8])
                + "\nCorrect what you agree with and call propose_cut again with the whole film; what you leave as it "
                "is will be taken as meant.")
        if not problems:
            notes = ("\nLeft as you meant it:\n- " + "\n- ".join(remarks)) if remarks else ""
            return True, f"Accepted: {length}, {pictures} shots, {len(made.sections)} chapters", (
                f"{head} Accepted.{notes}\nNow tell the family in two or three sentences what film this is.")
        text = f"{head} Not accepted yet:\n- " + "\n- ".join(problems[:12])
        if remarks:
            text += "\nAlso:\n- " + "\n- ".join(remarks[:6])
        if self.proposals >= MAX_PROPOSALS:
            text += "\nThis was your last try: say what film you made, as it stands."
        else:
            text += "\nCorrect the plan and call propose_cut again with the whole film."
        return False, f"Refused: {_short(problems[0], 90)}", text

    def _unseen(self, labels: set[str]) -> list[str]:
        """The moments the plan draws on whose good items the editor never read about."""
        used = {self.moment_of.get(v.id) for label in labels if (v := self.by_label.get(label)) is not None}
        found = []
        for m in self.moments:
            hidden = [v for v in m.items if v.id not in self.seen and v.score >= WORTH_OPENING]
            if m.id in used and hidden:
                found.append((len(hidden), f"{m.id} ({len(hidden)} more scoring {WORTH_OPENING} or better)"))
        return [text for _, text in sorted(found, key=lambda f: -f[0])[:OPEN_AT_ONCE]]

    def run(self, name: str, args: dict) -> tuple[bool, str, str]:
        if name == "open_moments":
            ids = args.get("ids") or args.get("moments") or []
            return self.open_moments(ids if isinstance(ids, list) else str(ids).replace(",", " ").split())
        if name == "search":
            return self.search(str(args.get("words") or args.get("query") or ""), str(args.get("kind") or ""))
        if name == "look":
            items = args.get("items") or []
            return self.look(items if isinstance(items, list) else str(items).replace(",", " ").split())
        if name == "propose_cut":
            return self.propose_cut(args.get("title", ""), args.get("idea", ""), args.get("chapters") or [])
        return False, f"No tool {name}", f"There is no tool named {name}."


def tools(vision: bool) -> list[dict]:
    def fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
        return {"type": "function", "function": {"name": name, "description": description, "parameters": {
            "type": "object", "properties": properties, "required": required}}}

    out = [
        fn("open_moments", f"List the items of one or more moments (up to {OPEN_AT_ONCE} at once): label, kind, time, "
           "seconds in the film, score, what it shows.",
           {"ids": {"type": "array", "items": {"type": "string"}, "description": "Moment ids, e.g. [\"M03\", \"M17\"]"}},
           ["ids"]),
        fn("search", "Find items by words in their description, tags, place or what is said in them.",
           {"words": {"type": "string", "description": "One or more words, e.g. \"sunset boat\""},
            "kind": {"type": "string", "enum": ["photo", "clip"], "description": "Only photos or only clips"}},
           ["words"]),
    ]
    if vision:
        out.append(fn("look", f"See up to {LOOK_AT_ONCE} items with your own eyes, to choose between them.",
                      {"items": {"type": "array", "items": {"type": "string"}, "description": "Labels, e.g. [\"P014\"]"}},
                      ["items"]))
    out.append(fn(
        "propose_cut", "Propose the whole film. It is measured and checked, and the answer says what to correct.",
        {"title": {"type": "string", "description": "The film's title"},
         "idea": {"type": "string", "description": "The film in one or two sentences: what it tells and how"},
         "chapters": {"type": "array", "description": "The chapters, in order", "items": {
             "type": "object", "properties": {
                 "name": {"type": "string", "description": "The chapter's name"},
                 "title": {"type": "string", "description": "Words shown on screen when it opens; empty for none"},
                 "why": {"type": "string", "description": "One sentence: what this chapter does in the film"},
                 "items": {"type": "array", "items": {"type": "string"},
                           "description": "The items shown, in order, by label"}},
             "required": ["name", "items"]}}},
        ["title", "idea", "chapters"]))
    return out


async def propose(film: Film, views: list[AssetView], llm: LLM, *, project_dir: Path | None = None,
                  vision: bool = False, language: str = "", wish: str = "", on_event: Event | None = None,
                  effort: str | None = "low", max_tokens: int = 6144) -> Proposal:
    """Let the model research the library and propose a cut. Never raises for a
    plan that is not good enough: the result says so (`accepted`, `problems`)."""
    desk = Desk(film, views, project_dir if vision else None)
    emit = on_event or (lambda _e: None)
    started = time.monotonic()
    if not desk.moments:
        return Proposal(problems=["The library has nothing usable yet."])
    schema = tools(vision and project_dir is not None)
    known = {t["function"]["name"] for t in schema}
    spoken = {"fr": "French", "en": "English", "de": "German", "es": "Spanish", "it": "Italian",
              "nl": "Dutch", "pt": "Portuguese"}.get((language or film.brief.language or "").lower()[:2], "English")
    ask = desk.brief() + "\n\nThe map of the library:\n" + desk.map()
    if wish.strip():
        ask += f"\n\nWhat the family asks for this time: {wish.strip()}"
    ask += "\n\nLook closer where you need to, then propose the film."
    messages: list[dict] = [{"role": "system", "content": SYSTEM.replace("{language}", spoken).replace("{titles_take}", _titles_take(film))},
                            {"role": "user", "content": ask}]
    options = RequestOptions(reasoning_effort=effort, max_tokens=max_tokens, temperature=0.5)
    out = Proposal()
    nudges = 0
    for round_no in range(1, MAX_ROUNDS + 1):
        out.rounds = round_no
        acc = RoundAccumulator()
        async for chunk in llm.stream(messages, schema, options):
            for kind, delta in acc.feed(chunk):
                emit({"event": kind, "delta": delta})
        for kind, delta in acc.finish():
            emit({"event": kind, "delta": delta})
        if acc.usage:
            out.prompt_tokens += acc.usage.get("prompt_tokens", 0)
            out.completion_tokens += acc.usage.get("completion_tokens", 0)
        if acc.aborted:
            raise LLMError("The language model stopped in the middle of its answer (it may be short of memory).")
        calls = acc.tool_calls(known, round_no)
        done = desk.best is not None and (desk.best.accepted or desk.proposals >= MAX_PROPOSALS)
        if not calls:
            if done or nudges >= 2:
                out.note = acc.text.strip()
                break
            nudges += 1
            messages.append({"role": "assistant", "content": acc.text or "…"})
            messages.append({"role": "user", "content": "Go on: use the tools, and finish by calling propose_cut "
                             "with the whole film." if desk.best is None else
                             "The plan is not accepted yet: correct it and call propose_cut again."})
            continue
        truncated = acc.finish_reason == "length"
        parsed: list[dict | None] = []
        for call in calls:
            try:
                parsed.append(None if truncated else parse_args(call.arguments))
            except ArgsError:
                parsed.append(None)
        messages.append({"role": "assistant", "content": acc.text or None, "tool_calls": [
            {"id": c.id, "type": "function", "function": {
                "name": c.name, "arguments": json.dumps(a if a is not None else {}, ensure_ascii=False)}}
            for c, a in zip(calls, parsed, strict=True)]})
        for call, args in zip(calls, parsed, strict=True):
            if args is None:
                ok, summary, content = False, "The call could not be read", (
                    "Your answer was cut off before the call was complete: make it again, shorter." if truncated
                    else f"The arguments of {call.name} were not valid JSON: call it again.")
            elif call.name not in known:
                ok, summary, content = False, f"No tool {call.name}", f"There is no tool named {call.name}."
            else:
                ok, summary, content = desk.run(call.name, args)
            record = {"name": call.name, "args": args if args is not None else {}, "ok": ok, "summary": summary}
            out.tools.append(record)
            emit({"event": "tool", **record})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
        if desk.images:
            # This server reads pictures in a user message: they follow the tools' answers.
            parts: list[dict] = [{"type": "text", "text": "The items you asked to see:"}]
            for caption, url in desk.images:
                parts += [{"type": "text", "text": caption}, {"type": "image_url", "image_url": {"url": url}}]
            messages.append({"role": "user", "content": parts})
            desk.images = []
    best = desk.best
    if best is not None:
        for name in ("title", "idea", "chapters", "story", "problems", "remarks", "accepted"):
            setattr(out, name, getattr(best, name))
    else:
        out.problems = ["The editor did not propose a film."]
    out.seconds = round(time.monotonic() - started, 1)
    log.info("editor: %d rounds, %d tool calls, %.0fs, accepted=%s", out.rounds, len(out.tools), out.seconds,
             out.accepted)
    return out
