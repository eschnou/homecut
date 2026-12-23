"""The data model.

Two documents per project, with different jobs:

- `Film` (film.yaml) is **intent**: what the user and the assistant decided. Sources,
  the brief, the marks on library items, and later the storyboard, sound and titles.
  It is small, readable, hand-editable and versioned (undo/redo).
- `Library` (library.json) is **facts**: one `Asset` per photo or video found in the
  sources, with everything measured or read from it. It can always be rebuilt from
  the footage, and it never holds a decision.

The footage itself is never copied or modified: an asset points at its file.
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AssetKind = Literal["photo", "video", "live", "animation"]
"""`live`: the short clip an iPhone records with a photo. `animation`: a GIF."""
Orientation = Literal["landscape", "portrait", "square"]
TimeFrom = Literal["exif", "name", "container", "file"]
TimePrecision = Literal["second", "day", "guess"]
Pick = Literal["keep", "drop"]
Step = Literal["previews", "look", "speech", "describe"]
JobKind = Literal["scan", "previews", "look", "speech", "describe", "music", "cut", "render"]
JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]

STEPS: tuple[Step, ...] = ("previews", "look", "speech", "describe")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(3)}"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ───────────────────────────── film.yaml (intent) ─────────────────────────────


Material = Literal["mix_videos", "mix_photos", "photos", "videos"]
SoundPlan = Literal["music_live", "music", "live", "song"]
Shape = Literal["days", "best", "story"]
Framing = Literal["any", "landscape", "portrait"]


class Brief(_Model):
    """What the user wants from the film: the few things that cannot be guessed."""

    about: str = Field("", description="What the film is about, in the user's words")
    duration_s: float = Field(180.0, ge=10, le=3600, description="Target length of the film in seconds")
    material: Material = Field(
        "mix_photos", description="mix_videos: clips lead, photos between. mix_photos: photos lead, the best "
        "clips between. photos / videos: only those")
    sound: SoundPlan = Field(
        "music_live", description="music_live: a music track with the sound of the best clips over it. music: "
        "music only. live: the clips' own sound only. song: a song the user supplies")
    shape: Shape = Field("days", description="days: in order, one chapter a day. best: the best moments, no chapters. "
        "story: an editor (the local model) reads the footage and chooses the chapters")
    framing: Framing = Field(
        "any", description="landscape / portrait: only items shot that way, and the film has that shape. "
        "any: both, in a landscape film (upright ones get blurred sides)")
    settled: bool = Field(False, description="The user has answered the brief (before that, these are defaults)")
    language: str = Field("", description="Language spoken in the footage (fr, en…); empty = detect")
    utc_offset_min: int | None = Field(
        None, description="Local time of the footage as minutes from UTC; empty = detected from the photos"
    )
    notes: str = ""


class Source(_Model):
    id: str = Field(default_factory=lambda: new_id("src"))
    path: str
    added_at: float = Field(default_factory=time.time)


class Mark(_Model):
    """A decision about one library item. Only items someone decided on have one."""

    pick: Pick | None = None
    note: str = ""


TITLE_S = 2.5  # how long a title stays when nobody says
LIVE_UNDER = 0.4  # a clip's own sound under the music: there, but the music leads
LIVE_FRONT = 1.0  # in front: the music goes down under it
TitlePlace = Literal["center", "bottom", "bottom_left"]
TitleOn = Literal["picture", "black"]


class TitleStyle(_Model):
    """How every title of the film looks. One look for all: titles that change
    their type from one to the next read as mistakes."""

    font: str = Field("Avenir Next", max_length=60, description="Name of a font on this Mac")
    size: float = Field(8.0, ge=3, le=20, description="Height of the first line, in % of the picture's height")
    bold: bool = True
    upper: bool = Field(False, description="All capitals")
    color: str = Field("#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    place: TitlePlace = "center"
    on: TitleOn = Field("picture", description="picture: over the shot that comes next while it plays, taking no "
                                              "time of its own. black: on a black card of its own")
    dim: float = Field(0.35, ge=0, le=0.9, description="How much the picture is darkened while the words are on it")


class Shot(_Model):
    """One piece of the film: a photo held for a time, a part of a clip, or a title
    (a shot with `title` set and no item: words on screen for a time, over the shot
    that follows or on a card of their own: see `Story.run`)."""

    id: str = Field(default_factory=lambda: new_id("sh"))
    asset: str = Field("", description="Library item id; empty for a title")
    title: str | None = Field(None, max_length=300, description="A title: its words, the first line largest. "
                                                               "Empty for a photo or a clip")
    start: float = Field(0.0, ge=0, description="For a clip: where in it the shot begins, in seconds")
    duration: float = Field(3.0, ge=0.5, le=120, description="How long it is on screen, in seconds")
    sound: bool = Field(True, description="For a clip: whether its own sound is heard")
    level: float = Field(LIVE_FRONT, ge=0.05, le=1, description="For a clip that is heard: how loud its own sound "
                         "is. 1: in front, the music goes down under it. Around 0.4: under the music, which "
                         "barely moves. In between: in between")


class Section(_Model):
    """A chapter: a day, or the whole film when it has no chapters."""

    id: str = Field(default_factory=lambda: new_id("sec"))
    title: str = ""
    note: str = ""  # what the chapter does in the film, when an editor said so
    shots: list[Shot] = Field(default_factory=list)


class Story(_Model):
    idea: str = ""  # the film in a sentence or two, when an editor said so
    sections: list[Section] = Field(default_factory=list)

    def shots(self) -> list[Shot]:
        return [s for sec in self.sections for s in sec.shots]

    def pictures(self) -> list[Shot]:
        """The shots that show a library item: every shot but the titles."""
        return [s for s in self.shots() if s.title is None]

    def run(self, on: TitleOn) -> list[tuple[Shot, float]]:
        """Every shot with the seconds of the film it takes. A title over the picture
        (`on`, the film's `titles.on`) takes none: its words lie over the shot that
        follows while it plays. With no picture after it, it is a card of its own."""
        shots = self.shots()
        return [
            (s, 0.0 if s.title is not None and on == "picture" and i + 1 < len(shots) and shots[i + 1].title is None
             else s.duration)
            for i, s in enumerate(shots)
        ]

    def duration(self, on: TitleOn) -> float:
        return round(sum(takes for _, takes in self.run(on)), 2)


class Sound(_Model):
    """How the film sounds: the music that was asked for, the take that is used, and
    how loud everything is. The takes themselves are files (`Track`), not decisions."""

    prompt: str = Field("", description="How the music should sound: genre, instruments, mood. Empty: the suggestion")
    bpm: int | None = Field(None, ge=50, le=200, description="Beats a minute; empty: the music model decides")
    track: str | None = Field(None, description="The take of music the film uses; empty: no music")
    music_level: float = Field(0.8, ge=0, le=1, description="How loud the music is, 0 to 1")
    live_level: float = Field(1.0, ge=0, le=1, description="How loud the clips' own sound is, 0 to 1")
    duck: float = Field(0.3, ge=0, le=1, description="What is left of the music while a clip's own sound is "
                                                     "in front: 0 silent, 1 unchanged. Under a clip that is "
                                                     "lower (`Shot.level`) the music goes down less, in proportion")


class Film(_Model):
    version: int = 2  # 2: titles are shots (before, a chapter's name showed over its first shot)
    id: str
    title: str = "Untitled"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    brief: Brief = Field(default_factory=Brief)
    sources: list[Source] = Field(default_factory=list)
    marks: dict[str, Mark] = Field(default_factory=dict, description="Asset id → decision")
    story: Story | None = Field(None, description="The film as an ordered list of shots, once there is a cut")
    titles: TitleStyle = Field(default_factory=TitleStyle)
    sound: Sound = Field(default_factory=Sound)


# ───────────────────────────── library.json (facts) ─────────────────────────────


class Media(_Model):
    """Small copies made by the `previews` step, relative to the project folder."""

    v: int = 1
    thumb: str
    preview: str
    proxy: str | None = None  # videos: a small H.264 copy that any browser plays
    sheet: str | None = None  # videos: frames in time order on one picture
    sheet_times: list[float] = Field(default_factory=list)


class Look(_Model):
    """Measurements from the `look` step. Nothing here is a judgement by a model."""

    v: int = 1
    brightness: float = Field(description="Mean luma, 0-255")
    night: bool = False
    # photos
    sharpness: float | None = Field(None, description="Variance of the Laplacian on a 512 px copy")
    dhash: str | None = Field(None, description="64-bit difference hash, hex: near-identical pictures are close")
    # videos: how far the whole picture shifts between frames 0.2 s apart, in % of its width
    move: float | None = Field(None, description="80th percentile of the shift")
    mean: float | None = None
    drift: float | None = Field(None, description="Net shift over the whole clip")
    steadiness: Literal["fixed", "steady", "moving"] | None = None


class Segment(_Model):
    start: float
    end: float
    text: str


class Speech(_Model):
    """What was heard in a clip. `segments` is what the speech model wrote down, which
    over music is often the song's words: whether somebody of the family *speaks*
    is decided in `library.speaks`, from the language and from `music`."""

    v: int = 1
    language: str = ""
    segments: list[Segment] = Field(default_factory=list)
    text: str = ""
    music: bool = Field(False, description="A steady beat runs through the clip: music is playing")
    beat: float = Field(0.0, description="How strongly, 0-1")
    tempo: float | None = Field(None, description="Beats a minute, when music is playing")


class Describe(_Model):
    """What the language model saw. Captions can be wrong: they guide, they do not decide."""

    v: int = 1
    model: str = ""
    caption: str = ""
    tags: list[str] = Field(default_factory=list)
    people: int = 0
    shot: str = ""
    setting: str = ""
    issues: list[str] = Field(default_factory=list)
    interest: int = Field(3, ge=1, le=5)
    reason: str = ""


class Asset(_Model):
    id: str
    label: str = Field(description="Short name to say and type: P014, V003")
    kind: AssetKind
    path: str
    name: str
    source: str = Field(description="Id of the source folder it was found in")
    size_bytes: int = 0
    mtime_ns: int = 0
    device: str = ""
    taken_at: str | None = Field(None, description="Local time it was shot, ISO without zone")
    time_from: TimeFrom = "file"
    time_precision: TimePrecision = "guess"
    day: str | None = Field(None, description="The day it belongs to; a night out stays with its evening")
    width: int = 0
    height: int = 0
    orientation: Orientation = "landscape"
    duration_s: float | None = None
    fps: float | None = None
    codec: str = ""
    hdr: bool = False
    has_audio: bool = False
    gps: tuple[float, float] | None = None
    pair: str | None = Field(None, description="Live Photo: the id of the other half")
    motion_photo: bool = Field(False, description="A photo with a short clip embedded in the file")
    edited: bool = False
    group: str | None = Field(None, description="Burst or near-duplicates this photo belongs to")
    group_size: int = 1
    group_best: bool = True
    media: Media | None = None
    look: Look | None = None
    speech: Speech | None = None
    describe: Describe | None = None
    errors: dict[str, str] = Field(default_factory=dict, description="Step → why it failed for this item")

    @property
    def is_video(self) -> bool:
        return self.kind in ("video", "live", "animation")


class Library(_Model):
    version: int = 1
    utc_offset_min: int = 0
    offset_from: str = ""
    counters: dict[str, int] = Field(default_factory=dict)
    scanned_at: float | None = None
    assets: dict[str, Asset] = Field(default_factory=dict)


# ───────────────────────────── sound/*.json (facts) ─────────────────────────────


class Track(_Model):
    """One take of music for the film, made here or brought in by the user (a song
    of their own): `sound/<id>.flac`, a small copy the browser plays, and what is
    known about it. Kept until the user removes it."""

    id: str = Field(default_factory=lambda: new_id("tk"))
    created_at: float = Field(default_factory=time.time)
    name: str = Field("", description="For music the user brought in: the file's name, without its ending")
    prompt: str = ""
    seed: int = 0
    asked_s: float = Field(0.0, description="The length that was asked for")
    duration_s: float = 0.0
    bpm: float | None = Field(None, description="Beats a minute, measured on the sound")
    key: str | None = None
    beats_per_bar: int = 4
    beats: list[float] = Field(default_factory=list, description="When each beat falls, in seconds")
    beats_from: Literal["sound", "plan", "none"] = Field(
        "none", description="sound: heard in the music. plan: no clear beat was heard, so an even grid at the "
        "tempo the model planned. none: no beat at all")
    engine: str = ""


class Peaks(_Model):
    """How loud a sound is over time, for the timeline to draw: a take of music, or a
    clip's own sound. Derived (`sound/<id>.peaks.json`, `cache/media/<asset>/peaks.json`)."""

    v: int = 1
    rate: float = Field(50.0, description="Readings a second")
    duration_s: float = 0.0
    peaks: list[float] = Field(default_factory=list, description="The loudest sample of each part, 0 to 1 of "
                                                                 "full scale")


class Export(_Model):
    """The film made into a file: `exports/<file>`, and what is known about it. Kept
    until the user removes it; a later one does not replace it."""

    id: str = Field(default_factory=lambda: new_id("ex"))
    created_at: float = Field(default_factory=time.time)
    file: str = Field(description="The file's name in the film's `exports` folder")
    width: int = 0
    height: int = 0
    fps: int = 30
    duration_s: float = 0.0
    size_bytes: int = 0
    film_at: float = Field(0.0, description="The film's `updated_at` when it was made: later than this, the film "
                                            "has changed since")


# ───────────────────────────── jobs ─────────────────────────────


class Job(_Model):
    id: str = Field(default_factory=lambda: new_id("job"))
    project_id: str
    kind: JobKind
    label: str = ""
    status: JobStatus = "queued"
    progress: float = 0.0
    message: str = ""
    eta_s: float | None = None
    error: str | None = None
    created_at: float = Field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    params: dict[str, Any] = Field(default_factory=dict)


# ───────────────────────────── views (API) ─────────────────────────────


class AssetView(Asset):
    """An asset as the UI and the assistant see it: facts plus the score and the mark."""

    score: int = 0
    score_parts: list[tuple[str, int]] = Field(default_factory=list)
    pick: Pick | None = None
    note: str = ""
    speaks: bool = Field(False, description="Somebody speaks in it (not a song playing)")
    todo: list[Step] = Field(default_factory=list, description="Steps that have not run for this item")


class StepStatus(_Model):
    step: Step
    total: int = 0
    done: int = 0
    failed: int = 0


class LibraryStats(_Model):
    total: int = 0
    photos: int = 0
    videos: int = 0
    video_s: float = 0.0
    days: list[str] = Field(default_factory=list)
    steps: list[StepStatus] = Field(default_factory=list)
    scanned_at: float | None = None
    utc_offset_min: int = 0
    offset_from: str = ""
    missing_sources: list[str] = Field(default_factory=list)


class ProjectView(_Model):
    film: Film
    stats: LibraryStats
    tracks: list[Track] = Field(default_factory=list, description="The takes of music made so far, oldest first")
    exports: list[Export] = Field(default_factory=list, description="The film as files made so far, oldest first")
    can_undo: bool = False
    can_redo: bool = False


class ProjectSummary(_Model):
    id: str
    title: str
    updated_at: float
    sources: list[str]
    total: int = 0
    photos: int = 0
    videos: int = 0
    cover: str | None = None


class BriefAdvice(_Model):
    """What the library suggests for the brief, with the reason for each answer."""

    duration_s: int
    material: Material
    sound: SoundPlan
    shape: Shape
    framing: Framing = "any"
    reasons: dict[str, str] = Field(default_factory=dict, description="One sentence per question")
    lengths: list[int] = Field(default_factory=list, description="Lengths worth offering, in seconds")
    strong_photos: int = 0
    strong_videos: int = 0
    days: int = 0
    undescribed: int = Field(0, description="Items not described yet: their scores are provisional")


class Mood(_Model):
    """A kind of music to start from: a description the music model follows well."""

    id: str
    label: str
    prompt: str
    bpm: int


class SoundAdvice(_Model):
    """What the film suggests for its sound, with the reasons."""

    mood: str = Field(description="Id of the suggested mood")
    prompt: str
    bpm: int
    reason: str = ""
    moods: list[Mood] = Field(default_factory=list)
    film_s: float = Field(0.0, description="Length of the cut")
    music_s: float = Field(0.0, description="Length of music that would be made for it")
    clips: int = Field(0, description="Clips in the cut that have sound")
    heard: int = Field(0, description="Of those, how many are heard now")
    front: int = Field(0, description="Of those heard, how many are in front of the music")
    heard_suggested: int = Field(0, description="How many would be heard under the brief's sound plan")
    front_suggested: int = Field(0, description="How many of them in front: those where somebody speaks")
    as_suggested: bool = Field(True, description="Whether every clip's sound is as the plan would have it")
    live_reason: str = ""
