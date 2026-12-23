"""Film operations: the one vocabulary for changing a film.

The UI calls them through `POST /api/projects/{id}/ops`; the assistant calls the
same ones as tools. Each op is a pure function `Film -> Film` with a pydantic
argument model, so its JSON schema doubles as the tool definition the model sees.

    result = apply_op(film, "mark", {"ids": ["a1b2c3d4e5"], "pick": "keep"})
    result.film      # the new film (the input is never mutated)
    result.summary   # one human line: "Kept 1 item"
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .models import (
    TITLE_S,
    Film,
    Framing,
    Mark,
    Material,
    Section,
    Shape,
    Shot,
    SoundPlan,
    Source,
    Story,
    TitleOn,
    TitlePlace,
)


class OpError(ValueError):
    """The op was understood but cannot be applied (unknown id, bad value…).
    The message is written for the caller: the assistant reads it and corrects itself."""


@dataclass
class OpResult:
    film: Film
    summary: str
    data: dict[str, Any] = field(default_factory=dict)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class OpSpec:
    name: str
    description: str
    args: type[_Args]
    fn: Callable[[Film, Any], OpResult]
    agent: bool = True

    def tool_schema(self) -> dict[str, Any]:
        """OpenAI-style function tool definition."""
        schema = self.args.model_json_schema()
        schema.pop("title", None)
        _strip_titles(schema)
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": schema}}


OPS: dict[str, OpSpec] = {}


def op(name: str, description: str, *, agent: bool = True):
    def register(fn):
        args_type = fn.__annotations__["a"]
        if isinstance(args_type, str):
            args_type = globals()[args_type]
        OPS[name] = OpSpec(name=name, description=description, args=args_type, fn=fn, agent=agent)
        return fn

    return register


def apply_op(film: Film, name: str, args: dict[str, Any] | None = None) -> OpResult:
    spec = OPS.get(name)
    if spec is None:
        raise OpError(f"Unknown operation '{name}'. Available: {', '.join(sorted(OPS))}")
    try:
        parsed = spec.args.model_validate(args or {})
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc']) or 'args'}: {err['msg']}" for err in e.errors())
        raise OpError(f"Invalid arguments for {name}: {problems}") from e
    work = film.model_copy(deep=True)
    try:
        result = spec.fn(work, parsed)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        raise OpError(f"{name} produced an invalid film: {problems}") from e
    result.film.updated_at = time.time()
    return result


def agent_tools() -> list[dict[str, Any]]:
    return [spec.tool_schema() for spec in OPS.values() if spec.agent]


def _strip_titles(node: Any) -> None:
    if isinstance(node, dict):
        node.pop("title", None)
        for v in node.values():
            _strip_titles(v)
    elif isinstance(node, list):
        for v in node:
            _strip_titles(v)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# ───────────────────────────── the film ─────────────────────────────


class RenameFilm(_Args):
    title: str = Field(min_length=1, max_length=120)


@op("rename_film", "Change the film's title.")
def rename_film(film: Film, a: RenameFilm) -> OpResult:
    film.title = a.title.strip()
    return OpResult(film, f"Title → “{film.title}”")


class UpdateBrief(_Args):
    about: str | None = Field(None, description="What the film is about")
    duration_s: float | None = Field(None, ge=10, le=3600, description="Target length in seconds")
    language: str | None = Field(None, description="Language spoken in the footage: fr, en…; empty = detect")
    utc_offset_min: int | None = Field(None, ge=-720, le=840, description="Local time of the footage, minutes from UTC")
    notes: str | None = None
    material: Material | None = Field(
        None, description="mix_videos: clips lead. mix_photos: photos lead. photos / videos: only those")
    sound: SoundPlan | None = Field(
        None, description="music_live: music with the best clips' sound over it. music: music only. "
        "live: the clips' own sound only. song: a song the user supplies")
    shape: Shape | None = Field(None, description="days: one chapter a day. best: best moments, no chapters. story: the editor chooses the chapters")
    framing: Framing | None = Field(
        None, description="landscape / portrait: only items shot that way. any: both, in a landscape film")
    settled: bool | None = Field(None, description="True once the user has answered the brief")


@op("update_brief", "Change what the film is about: its length, what it is made of (photos, clips), its sound, "
    "its shape, or the language and local time of the footage. Changing it does not change an existing cut.")
def update_brief(film: Film, a: UpdateBrief) -> OpResult:
    changed = a.model_dump(exclude_unset=True)
    if not changed:
        raise OpError("Nothing to change: give at least one field.")
    for key, value in changed.items():
        setattr(film.brief, key, value.strip() if isinstance(value, str) else value)
    return OpResult(film, "Brief: " + ", ".join(sorted(changed)) + " changed")


# ───────────────────────────── sources ─────────────────────────────


class AddSource(_Args):
    path: str = Field(description="A folder of photos and videos on this computer")


@op("add_source", "Add a folder of footage to the film. Scan the library afterwards.", agent=False)
def add_source(film: Film, a: AddSource) -> OpResult:
    folder = Path(a.path).expanduser()
    if not folder.is_dir():
        raise OpError(f"'{a.path}' is not a folder on this computer.")
    resolved = str(folder.resolve())
    if any(str(Path(s.path).expanduser().resolve()) == resolved for s in film.sources):
        raise OpError(f"'{folder.name}' is already a source of this film.")
    film.sources.append(Source(path=resolved))
    return OpResult(film, f"Added the folder “{folder.name}”")


class RemoveSource(_Args):
    id: str


@op("remove_source", "Remove a folder of footage from the film (the folder itself is not touched).", agent=False)
def remove_source(film: Film, a: RemoveSource) -> OpResult:
    source = next((s for s in film.sources if s.id == a.id), None)
    if source is None:
        raise OpError(f"No source '{a.id}'.")
    film.sources.remove(source)
    return OpResult(film, f"Removed the folder “{Path(source.path).name}”")


# ───────────────────────────── marks ─────────────────────────────


class MarkItems(_Args):
    ids: list[str] = Field(min_length=1, description="Library item ids")
    pick: Literal["keep", "drop", "none"] | None = Field(
        None, description="keep: it should be in the film. drop: it should not. none: undecided again")
    note: str | None = Field(None, description="A note about these items (replaces the existing one)")


@op("mark", "Keep or drop library items for the film, or write a note on them.")
def mark(film: Film, a: MarkItems) -> OpResult:
    if a.pick is None and a.note is None:
        raise OpError("Give a pick, a note, or both.")
    for item_id in a.ids:
        m = film.marks.get(item_id) or Mark()
        if a.pick is not None:
            m.pick = None if a.pick == "none" else a.pick
        if a.note is not None:
            m.note = a.note.strip()
        if m.pick is None and not m.note:
            film.marks.pop(item_id, None)
        else:
            film.marks[item_id] = m
    what = {"keep": "Kept", "drop": "Dropped", "none": "Cleared the pick of", None: "Noted"}[a.pick]
    return OpResult(film, f"{what} {_plural(len(a.ids), 'item')}", {"ids": a.ids})


# ───────────────────────────── the story ─────────────────────────────


def _story(film: Film) -> Story:
    if film.story is None or not film.story.sections:
        raise OpError("The film has no cut yet. Make a first cut before changing shots.")
    return film.story


def _find(story: Story, shot_id: str) -> tuple[Section, int]:
    for section in story.sections:
        for i, shot in enumerate(section.shots):
            if shot.id == shot_id:
                return section, i
    raise OpError(f"No shot '{shot_id}' in the film.")


def _section(story: Story, section_id: str) -> Section:
    for section in story.sections:
        if section.id == section_id:
            return section
    raise OpError(f"No chapter '{section_id}' in the film.")


class ShotIn(_Args):
    asset: str = Field("", description="Library item id; empty for a title")
    title: str | None = Field(None, max_length=300, description="For a title: its words")
    start: float = Field(0.0, ge=0, description="For a clip: where the shot begins in it, seconds")
    duration: float = Field(3.0, ge=0.5, le=120, description="Seconds on screen")
    sound: bool = Field(True, description="For a clip: whether its own sound is heard")
    level: float = Field(1.0, ge=0.05, le=1, description="For a clip that is heard: how loud. 1 in front of the "
                                                         "music, around 0.4 under it")


class SectionIn(_Args):
    title: str = ""
    note: str = Field("", description="What the chapter does in the film, in a sentence")
    shots: list[ShotIn] = Field(default_factory=list)


class SetStory(_Args):
    sections: list[SectionIn] = Field(description="The whole film: chapters, each a list of shots, in order")
    idea: str = Field("", description="The film in a sentence or two: what it tells and how")


@op("set_story", "Replace the whole cut: every chapter and every shot, in order. For a new cut or a deep rework; "
    "for small changes use the shot operations.")
def set_story(film: Film, a: SetStory) -> OpResult:
    for s in a.sections:
        for shot in s.shots:
            if not shot.asset and not (shot.title or "").strip():
                raise OpError("Every shot needs a library item (asset) or, for a title, its words (title).")
    sections = [
        Section(title=s.title.strip(), note=s.note.strip()[:300], shots=[Shot(**shot.model_dump()) for shot in s.shots])
        for s in a.sections if s.shots
    ]
    film.story = Story(idea=a.idea.strip()[:600], sections=sections)
    count = len(film.story.shots())
    return OpResult(film, f"New cut: {_plural(count, 'shot')}, {film.story.duration(film.titles.on):.0f} s",
                    {"assets": [s.asset for s in film.story.shots() if s.asset]})


class ClearStory(_Args):
    pass


@op("clear_story", "Throw the cut away (the library and the brief stay).", agent=False)
def clear_story(film: Film, a: ClearStory) -> OpResult:
    film.story = None
    return OpResult(film, "Cut cleared")


class RemoveShots(_Args):
    ids: list[str] = Field(min_length=1, description="Shot ids")


@op("remove_shots", "Take shots out of the film.")
def remove_shots(film: Film, a: RemoveShots) -> OpResult:
    story = _story(film)
    for shot_id in a.ids:
        section, i = _find(story, shot_id)
        del section.shots[i]
    story.sections = [s for s in story.sections if s.shots]
    return OpResult(film, f"Removed {_plural(len(a.ids), 'shot')}")


class UpdateShot(_Args):
    id: str
    start: float | None = Field(None, ge=0, description="For a clip: where the shot begins in it, seconds")
    duration: float | None = Field(None, ge=0.5, le=120, description="Seconds on screen")
    sound: bool | None = Field(None, description="For a clip: whether its own sound is heard")
    level: float | None = Field(None, ge=0.05, le=1, description="For a clip that is heard: how loud its own sound "
                                "is. 1 in front (the music goes down under it), around 0.4 under the music")
    asset: str | None = Field(None, description="Show another library item in this place")
    title: str | None = Field(None, max_length=300, description="For a title: its new words")


@op("update_shot", "Trim a shot (start, duration), turn a clip's sound on or off or set how loud it is (level), "
    "put another item in its place, or change a title's words.")
def update_shot(film: Film, a: UpdateShot) -> OpResult:
    section, i = _find(_story(film), a.id)
    changed = a.model_dump(exclude_unset=True, exclude={"id"})
    if not changed:
        raise OpError("Nothing to change: give start, duration, sound, level, asset or title.")
    shot = section.shots[i]
    if "title" in changed and shot.title is None:
        raise OpError("This shot is a picture, not a title: add a title with add_title.")
    if shot.title is not None and (a.asset or a.start or a.sound or a.level is not None):
        raise OpError("A title has words and a length, nothing else.")
    if a.title is not None and not a.title.strip():
        raise OpError("A title needs words. To take it out, remove the shot.")
    for key, value in changed.items():
        if value is not None:
            setattr(shot, key, value)
    return OpResult(film, "Shot: " + ", ".join(sorted(changed)) + " changed", {"assets": [shot.asset] if shot.asset else []})


class MoveShot(_Args):
    id: str
    before: str | None = Field(None, description="The shot it goes in front of; empty = the end of the chapter")
    section: str | None = Field(None, description="The chapter it goes to, when `before` is empty")


@op("move_shot", "Move a shot in front of another one, or to the end of a chapter.")
def move_shot(film: Film, a: MoveShot) -> OpResult:
    story = _story(film)
    source, i = _find(story, a.id)
    if a.before == a.id:
        raise OpError("A shot cannot go in front of itself.")
    target = _find(story, a.before)[0] if a.before else _section(story, a.section) if a.section else source
    shot = source.shots.pop(i)
    at = _find(story, a.before)[1] if a.before else len(target.shots)
    target.shots.insert(at, shot)
    story.sections = [s for s in story.sections if s.shots]
    return OpResult(film, "Moved a shot")


class AddShot(_Args):
    asset: str = Field(description="Library item id")
    after: str | None = Field(None, description="The shot it comes after")
    before: str | None = Field(None, description="The shot it goes in front of (instead of `after`)")
    section: str | None = Field(None, description="The chapter whose end it goes to, when neither is given")
    start: float = Field(0.0, ge=0)
    duration: float | None = Field(None, ge=0.5, le=120, description="Seconds on screen; empty = a usual length")


@op("add_shot", "Put a library item into the film: after or in front of a shot, at the end of a chapter, or (with "
    "no place given) where it belongs in time.")
def add_shot(film: Film, a: AddShot) -> OpResult:
    if film.story is None:
        film.story = Story()
    story = film.story
    shot = Shot(asset=a.asset, start=a.start, duration=a.duration or 3.0)
    if a.after or a.before:
        section, i = _find(story, a.after or a.before)  # type: ignore[arg-type]
        section.shots.insert(i + 1 if a.after else i, shot)
    else:
        if not story.sections:
            story.sections.append(Section())
        (_section(story, a.section) if a.section else story.sections[-1]).shots.append(shot)
    return OpResult(film, "Added a shot", {"assets": [a.asset], "shot": shot.id, "usual_length": a.duration is None,
                                           "placed": bool(a.after or a.before or a.section)})


class RenameSection(_Args):
    id: str
    title: str = Field(max_length=80)


@op("rename_section", "Change a chapter's title (empty = no title on screen).")
def rename_section(film: Film, a: RenameSection) -> OpResult:
    _section(_story(film), a.id).title = a.title.strip()
    return OpResult(film, "Chapter title changed")


class ShotChange(_Args):
    id: str
    start: float | None = Field(None, ge=0, description="For a clip: where the shot begins in it, seconds")
    duration: float | None = Field(None, ge=0.5, le=120, description="Seconds on screen")
    sound: bool | None = Field(None, description="For a clip: whether its own sound is heard")
    level: float | None = Field(None, ge=0.05, le=1, description="For a clip that is heard: how loud. 1 in front of "
                                                                 "the music, around 0.4 under it")


class UpdateShots(_Args):
    shots: list[ShotChange] = Field(min_length=1, description="One entry per shot to change")
    why: str = Field("", description="A few words for the history: 'cuts moved onto the beat'")


@op("update_shots", "Change several shots at once (lengths, trims, whose sound is heard and how loud), as one step.")
def update_shots(film: Film, a: UpdateShots) -> OpResult:
    story = _story(film)
    touched: list[str] = []
    for change in a.shots:
        section, i = _find(story, change.id)
        shot = section.shots[i]
        for key, value in change.model_dump(exclude_unset=True, exclude={"id"}).items():
            if value is not None and getattr(shot, key) != value:
                setattr(shot, key, value)
                touched.append(shot.id)
    n = len(set(touched))
    return OpResult(film, (a.why.strip() or "Shots changed") + f": {_plural(n, 'shot')}", {"changed": n})


# ───────────────────────────── sound ─────────────────────────────


class UpdateSound(_Args):
    prompt: str | None = Field(None, max_length=1500, description="How the music should sound")
    bpm: int | None = Field(None, ge=50, le=200, description="Beats a minute; null: the music model decides")
    music_level: float | None = Field(None, ge=0, le=1)
    live_level: float | None = Field(None, ge=0, le=1)
    duck: float | None = Field(None, ge=0, le=1, description="What is left of the music under a clip's own sound")


@op("update_sound", "Describe the music, set its tempo, or set how loud the music and the clips' own sound are.")
def update_sound(film: Film, a: UpdateSound) -> OpResult:
    changed = a.model_dump(exclude_unset=True)
    if not changed:
        raise OpError("Nothing to change: give prompt, bpm, music_level, live_level or duck.")
    for key, value in changed.items():
        if value is None and key != "bpm":  # only the tempo can be handed back to the model
            continue
        setattr(film.sound, key, value.strip() if isinstance(value, str) else value)
    return OpResult(film, "Sound: " + ", ".join(sorted(changed)) + " changed")


class ChooseTrack(_Args):
    id: str | None = Field(description="The take of music to use; null: no music")


@op("choose_track", "Use one of the takes of music in the film, or none.")
def choose_track(film: Film, a: ChooseTrack) -> OpResult:
    film.sound.track = a.id
    return OpResult(film, "Music chosen" if a.id else "Music taken out", {"track": a.id})


# ───────────────────────────── titles ─────────────────────────────


class AddTitle(_Args):
    text: str = Field(min_length=1, max_length=300, description="The words; the first line is the largest")
    before: str | None = Field(None, description="The shot it goes in front of")
    after: str | None = Field(None, description="The shot it comes after (instead of `before`)")
    section: str | None = Field(None, description="The chapter it opens, when neither is given")
    duration: float = Field(TITLE_S, ge=0.5, le=30, description="Seconds on screen")


@op("add_title", "Put a title in the film: words on screen for a few seconds, in front of a shot, after one, or "
    "at the head of a chapter. It is a shot like the others: it can be moved, changed and removed.")
def add_title(film: Film, a: AddTitle) -> OpResult:
    story = _story(film)
    if not a.text.strip():
        raise OpError("A title needs words.")
    shot = Shot(title=a.text.strip(), duration=a.duration, sound=False)
    if a.before or a.after:
        section, i = _find(story, a.before or a.after)  # type: ignore[arg-type]
        section.shots.insert(i if a.before else i + 1, shot)
    else:
        (_section(story, a.section) if a.section else story.sections[0]).shots.insert(0, shot)
    return OpResult(film, "Added a title", {"shot": shot.id})


class UpdateTitles(_Args):
    font: str | None = Field(None, max_length=60, pattern=r"^[\w .'-]+$", description="Name of a font on this Mac")
    size: float | None = Field(None, ge=3, le=20, description="Height of the first line, % of the picture's height")
    bold: bool | None = None
    upper: bool | None = Field(None, description="All capitals")
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    place: TitlePlace | None = None
    on: TitleOn | None = Field(None, description="picture: over the next picture. black: on a black card")
    dim: float | None = Field(None, ge=0, le=0.9, description="How much the picture is darkened under the words")


@op("update_titles", "Change how every title of the film looks: font, size, weight, capitals, colour, place, "
    "and whether it sits over the next picture or on black.")
def update_titles(film: Film, a: UpdateTitles) -> OpResult:
    changed = {k: v for k, v in a.model_dump(exclude_unset=True).items() if v is not None}
    if not changed:
        raise OpError("Nothing to change: give font, size, bold, upper, color, place, on or dim.")
    for key, value in changed.items():
        setattr(film.titles, key, value)
    return OpResult(film, "Titles: " + ", ".join(sorted(changed)) + " changed")


class JoinSection(_Args):
    id: str = Field(description="The chapter that joins the one before it")


@op("join_section", "Join a chapter with the one before it: its shots go to the end of that one.")
def join_section(film: Film, a: JoinSection) -> OpResult:
    story = _story(film)
    section = _section(story, a.id)
    at = story.sections.index(section)
    if at == 0:
        raise OpError("The first chapter has none before it to join.")
    story.sections[at - 1].shots += section.shots
    del story.sections[at]
    return OpResult(film, "Joined two chapters")


class SplitSection(_Args):
    shot: str = Field(description="The shot that opens the new chapter")
    title: str = Field("", max_length=80, description="The new chapter's name on the board")


@op("split_section", "Start a new chapter at a shot: it and the shots after it leave their chapter for a new one.")
def split_section(film: Film, a: SplitSection) -> OpResult:
    story = _story(film)
    section, i = _find(story, a.shot)
    if i == 0:
        raise OpError("A chapter already starts at this shot.")
    new = Section(title=a.title.strip(), shots=section.shots[i:])
    del section.shots[i:]
    story.sections.insert(story.sections.index(section) + 1, new)
    return OpResult(film, "Started a new chapter", {"section": new.id})
