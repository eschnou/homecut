"""From a library to a first cut.

Two things live here. `advice` reads the library and suggests answers to the
brief's four questions, each with its reason, so the user confirms rather than
guesses. `first_cut` turns the brief and the scores into a story: which items,
in which order, for how long.

The first cut is plain arithmetic on purpose. It has to be explainable ("the
best of each day, within the time you asked for"), repeatable, and instant; the
taste comes afterwards, from the user and the assistant changing it.
"""

from __future__ import annotations

import math
from datetime import date, datetime

from .analysis import hamming
from .models import LIVE_FRONT, LIVE_UNDER, TITLE_S, AssetView, Brief, BriefAdvice, Film, Section, Shot, Story

STRONG = 70  # a score from which an item clearly belongs in a film
USABLE = 45  # below this an item is only used when the user kept it
LENGTHS = (60, 90, 180, 300, 480)

PHOTO_S = 2.6  # how long a photo is held
PHOTO_LONG_S = 3.4  # a very good one
CLIP_S = (4.0, 5.0, 6.5)  # a clip: ordinary, good (75+), very good (85+)
VIDEO_SHARE = {"mix_videos": 0.6, "mix_photos": 0.3, "photos": 0.0, "videos": 1.0}

PHOTO_GAP_S = 20  # two photos closer in time than this show the same moment
CLIP_GAP_S = 45
SAME_PICTURE_BITS = 14  # of 64: photos this alike are not shown twice


def candidates(views: list[AssetView], framing: str = "any") -> list[AssetView]:
    """What a film can be made of: photos and clips that have a small copy, are the
    best take of their picture, and were not dropped. With a framing, only items
    shot that way (a square one fits both); what the user kept is always in."""
    return [
        v for v in views
        if v.kind in ("photo", "video") and v.media is not None and v.pick != "drop"
        and (v.group_best or v.pick == "keep") and (v.kind == "photo" or (v.duration_s or 0) >= 1.5)
        and (framing == "any" or v.orientation in (framing, "square") or v.pick == "keep")
    ]


def _seconds(v: AssetView) -> float | None:
    if not v.taken_at:
        return None
    try:
        return datetime.fromisoformat(v.taken_at).timestamp()
    except ValueError:
        return None


def shot_length(v: AssetView) -> float:
    if v.kind == "photo":
        return PHOTO_LONG_S if v.score >= 88 else PHOTO_S
    want = CLIP_S[2] if v.score >= 85 else CLIP_S[1] if v.score >= 75 else CLIP_S[0]
    return round(min(want, v.duration_s or want), 2)


def window(v: AssetView, want: float) -> tuple[float, float]:
    """(start, duration) of the part of a clip to use.

    When somebody speaks, the part where they do. Otherwise a part a third of the
    way in: the first second of a clip is the phone being raised, the last one is
    it being lowered."""
    length = v.duration_s or want
    duration = max(0.5, min(want, length))
    if v.speaks and v.speech and v.speech.segments:
        seg = v.speech.segments[0]
        start = max(0.0, seg.start - 0.4)
        duration = min(max(duration, seg.end - start + 0.4), 9.0, length - start)
    else:
        start = length * 0.3
    start = max(0.0, min(start, length - duration))
    return round(start, 2), round(duration, 2)


# ───────────────────────────── the brief ─────────────────────────────


def advice(views: list[AssetView]) -> BriefAdvice:
    pool = candidates(views)
    strong = [v for v in pool if v.score >= STRONG]
    photos = [v for v in strong if v.kind == "photo"]
    clips = [v for v in strong if v.kind == "video"]
    days = sorted({v.day for v in pool if v.day})
    undescribed = sum(1 for v in views if "describe" in v.todo)

    # Length: a film is better for leaving things out. The usual length that about
    # the better half of the strong material fills.
    fills = sum(shot_length(v) for v in strong)
    duration = ([n for n in LENGTHS if n <= fills * 0.6] or [LENGTHS[0]])[-1]
    count = f"{len(strong)} strong {'item' if len(strong) == 1 else 'items'}"
    reasons = {
        "length": (
            f"{count} over {len(days)} {'day' if len(days) == 1 else 'days'}: they fill about "
            f"{_spoken(fills)}. {_spoken(duration).capitalize()} keeps the better half."
            if strong else "Nothing scores high yet, so a short film is the safe choice."
        )
    }

    clip_s = sum(shot_length(v) for v in clips)
    if not clips or clip_s < 0.15 * duration:
        material = "photos" if len(clips) < 3 else "mix_photos"
        reasons["material"] = (
            f"Only {len(clips)} strong {'clip' if len(clips) == 1 else 'clips'} against {len(photos)} strong photos: "
            "the photos have to carry the film."
        )
    elif clip_s >= 0.6 * duration and len(photos) < len(clips):
        material = "mix_videos"
        reasons["material"] = f"{len(clips)} strong clips can carry the film; {len(photos)} photos go between them."
    else:
        material = "mix_photos"
        reasons["material"] = (
            f"{len(photos)} strong photos and {len(clips)} strong clips: photos lead, clips bring movement and sound."
        )

    all_clips = [v for v in views if v.kind == "video" and v.speech is not None]
    with_music = sum(1 for v in all_clips if v.speech and v.speech.music)
    talking = sum(1 for v in all_clips if v.speaks)
    if material == "photos":
        sound = "music"
        reasons["sound"] = "A film of photos needs a music track to move to."
    elif all_clips and with_music >= 0.5 * len(all_clips):
        sound = "music_live"
        reasons["sound"] = (
            f"{with_music} of {len(all_clips)} clips have music playing where they were shot. One track of its own "
            "holds the film together; the live sound comes up on the best clips."
        )
    else:
        sound = "music_live"
        reasons["sound"] = (
            f"Someone speaks in {talking} of {len(all_clips)} clips: music underneath, lowered when they do."
            if talking else "Music underneath, with the clips' own sound over it."
        )

    wide = sum(1 for v in strong if v.orientation == "landscape")
    tall = sum(1 for v in strong if v.orientation == "portrait")
    few = 0.15 * max(1, wide + tall)  # so few of one kind that leaving them out costs little
    if wide and tall <= few:
        framing = "landscape"
        reasons["framing"] = (
            f"{wide} strong items are landscape and only {tall} upright: without those, every shot fills the screen."
            if tall else "Everything strong was shot in landscape.")
    elif tall and wide <= few:
        framing = "portrait"
        reasons["framing"] = (
            f"{tall} strong items are upright and only {wide} landscape: an upright film, made for phones."
            if wide else "Everything strong was shot upright: an upright film, made for phones.")
    else:
        framing = "any"
        reasons["framing"] = (
            f"{wide} strong items are landscape and {tall} upright: too many of each to leave one out. "
            "Upright ones get blurred sides in a landscape film."
            if strong else "Nothing to go on yet: both are used.")

    if len(days) >= 2 and duration > 90:
        shape = "days"
        reasons["shape"] = f"{len(days)} days of footage: one chapter a day keeps the trip's own order."
    else:
        shape = "best"
        reasons["shape"] = "Too short for chapters: the best moments in the order they happened."
    return BriefAdvice(
        duration_s=duration, material=material, sound=sound, shape=shape, framing=framing, reasons=reasons,  # type: ignore[arg-type]
        lengths=sorted({n for n in LENGTHS if n <= max(fills * 1.3, 90)} | {duration}),
        strong_photos=len(photos), strong_videos=len(clips), days=len(days), undescribed=undescribed,
    )


def _spoken(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 90:
        return f"{seconds} seconds"
    minutes = seconds / 60
    return f"{minutes:.0f} minutes" if abs(minutes - round(minutes)) < 0.2 else f"{minutes:.1f} minutes"


# ───────────────────────────── the first cut ─────────────────────────────


def _pick(pool: list[AssetView], budget: float, gap_s: float, taken: list[AssetView]) -> tuple[list[AssetView], float]:
    """The best of `pool` that fit in `budget` seconds, leaving out repeats of a moment."""
    chosen: list[AssetView] = []
    used = 0.0
    for v in sorted(pool, key=lambda v: (-v.score, v.label)):
        if used >= budget:
            break
        if v.score < USABLE and v.pick != "keep":
            break
        if v.pick != "keep" and _repeats(v, chosen + taken, gap_s):
            continue
        length = shot_length(v)
        if used + length > budget + length / 2 and chosen:
            continue  # this one does not fit; a shorter one further down may
        chosen.append(v)
        used += length
    return chosen, used


def _repeats(v: AssetView, chosen: list[AssetView], gap_s: float) -> bool:
    at = _seconds(v)
    for other in chosen:
        if other.kind != v.kind:
            continue
        then = _seconds(other)
        if at is not None and then is not None and abs(at - then) < gap_s and v.score < 90:
            return True
        if (v.kind == "photo" and v.look and other.look and v.look.dhash and other.look.dhash
                and hamming(v.look.dhash, other.look.dhash) <= SAME_PICTURE_BITS):
            return True
    return False


def _fill(pool: list[AssetView], seconds: float, material: str) -> list[AssetView]:
    """Choose from one chapter's pool for `seconds` of film, split between clips and photos."""
    share = VIDEO_SHARE[material]
    clips = [v for v in pool if v.kind == "video"] if share > 0 else []
    photos = [v for v in pool if v.kind == "photo"] if share < 1 else []
    got_clips, used_clips = _pick(clips, seconds * share, CLIP_GAP_S, [])
    # What the clips could not fill goes to the photos, and the other way round.
    got_photos, used_photos = _pick(photos, seconds - used_clips, PHOTO_GAP_S, [])
    if share > 0 and used_clips + used_photos < seconds * 0.9:
        more, _ = _pick([v for v in clips if v not in got_clips], seconds - used_clips - used_photos, CLIP_GAP_S,
                        got_clips)
        got_clips += more
    return got_clips + got_photos


def _in_order(items: list[AssetView]) -> list[AssetView]:
    return sorted(items, key=lambda v: (v.taken_at or "9999", v.label))


def live_level(v: AssetView, plan: str) -> float:
    """How loud a clip's own sound belongs in the film under the brief's sound plan:
    0 silent, `LIVE_UNDER` under the music, `LIVE_FRONT` in front of it.

    With music and live moments, somebody speaking comes in front and the music goes
    down for them; a clip with only the sound of the place (the sea, a street, a
    crowd) stays under the music, which gives the film air without pumping the music
    up and down at every cut; a clip with music playing where it was shot is silent:
    two musics at once are never pleasant."""
    if v.kind != "video" or not v.has_audio or plan in ("music", "song"):
        return 0.0
    if plan == "live" or v.speaks:
        return LIVE_FRONT
    if v.speech is not None and v.speech.music:
        return 0.0
    return LIVE_UNDER


def heard(v: AssetView, plan: str) -> bool:
    """Whether a clip's own sound belongs in the film at all, under the brief's sound plan."""
    return live_level(v, plan) > 0


def live_sound(v: AssetView, plan: str) -> dict:
    """A shot's sound as the plan would have it: `{sound, level}`."""
    level = live_level(v, plan)
    return {"sound": level > 0, "level": level or LIVE_FRONT}


def _shot(v: AssetView, plan: str = "live") -> Shot:
    if v.kind == "photo":
        return Shot(asset=v.id, duration=shot_length(v), sound=False)
    start, duration = window(v, shot_length(v))
    return Shot(asset=v.id, start=start, duration=duration, **live_sound(v, plan))


def day_title(day: str) -> str:
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B')}"


def first_cut(film: Film, views: list[AssetView]) -> Story:
    """A story for the film's brief: the best of what there is, within the time asked for."""
    brief: Brief = film.brief
    pool = candidates(views, brief.framing)
    total = float(brief.duration_s)
    if brief.shape == "best" or not any(v.day for v in pool):
        chosen = _fill(pool, total, brief.material)
        return Story(sections=[Section(title="", shots=[_shot(v, brief.sound) for v in _in_order(chosen)])] if chosen else [])

    by_day: dict[str, list[AssetView]] = {}
    for v in pool:
        if v.day:
            by_day.setdefault(v.day, []).append(v)
    # Time per day follows how much good material it has, but gently (a square root):
    # a quiet day keeps its place, a full one does not take the whole film.
    weight = {day: math.sqrt(sum(1 for v in items if v.score >= STRONG) + 1) for day, items in by_day.items()}
    # Each day opens with a title. On a card of its own, its time comes out of what was asked for.
    cards_s = TITLE_S * len(by_day) if film.titles.on == "black" else 0.0
    scale = max(total * 0.5, total - cards_s) / sum(weight.values())
    sections = []
    for day in sorted(by_day):
        chosen = _fill(by_day[day], weight[day] * scale, brief.material)
        if chosen:
            # Each day opens with its name as a title: a shot like the others, to change, move or remove.
            opening = Shot(title=day_title(day), duration=TITLE_S, sound=False)
            sections.append(Section(title=day_title(day),
                                    shots=[opening, *(_shot(v, brief.sound) for v in _in_order(chosen))]))
    # Items with no date that the user kept still belong in the film: at the end.
    undated = [v for v in pool if not v.day and v.pick == "keep"]
    if undated and sections:
        sections[-1].shots += [_shot(v, brief.sound) for v in undated]
    return Story(sections=sections)


def fit(story: Story, assets: dict) -> list[str]:
    """Make every shot hold on its item: a clip's shot cannot run past the clip's end.
    Returns the asset ids the story names that the library does not have."""
    unknown: list[str] = []
    for shot in story.shots():
        if shot.title is not None:  # a title: words and a length, nothing to hold on
            shot.asset, shot.start, shot.sound = "", 0.0, False
            continue
        asset = assets.get(shot.asset)
        if asset is None:
            unknown.append(shot.asset)
            continue
        if asset.kind == "photo":
            shot.start = 0.0
            continue
        length = asset.duration_s or shot.duration
        shot.duration = round(max(0.5, min(shot.duration, length)), 2)
        shot.start = round(max(0.0, min(shot.start, length - shot.duration)), 2)
    return unknown


def place_in_time(story: Story, shot_id: str, assets: dict) -> None:
    """Move a shot to where its item belongs in time: after the last shot taken before it."""
    shot = next((s for s in story.shots() if s.id == shot_id), None)
    when = getattr(assets.get(shot.asset), "taken_at", None) if shot else None
    if shot is None or not when:
        return  # no date: it stays where it was put, at the end
    for section in story.sections:
        if shot in section.shots:
            section.shots.remove(shot)
    target, at = None, 0
    for section in story.sections:
        for i, other in enumerate(section.shots):
            taken = getattr(assets.get(other.asset), "taken_at", None)
            if taken and taken <= when:
                target, at = section, i + 1
    day = getattr(assets.get(shot.asset), "day", None)
    sections = [s for s in story.sections if s.shots]
    following = None
    if target is None:
        following = sections[0] if sections else story.sections[0]
    elif at == len(target.shots) and target in sections and sections.index(target) + 1 < len(sections):
        # The first of its day: it opens that day's chapter instead of closing the one before.
        after = sections[sections.index(target) + 1]
        first = next((s for s in after.shots if s.asset), None)
        if day and first and getattr(assets.get(first.asset), "day", None) == day:
            following = after
    if following is not None:  # at the head of a chapter, after the title that opens it
        target = following
        at = next((i for i, s in enumerate(target.shots) if s.title is None), len(target.shots))
    target.shots.insert(at, shot)
    story.sections = [s for s in story.sections if s.shots]


# ───────────────────────────── a cut from a plan ─────────────────────────────

LENGTH_SLACK = 0.12  # a cut this close to the length asked for is the length asked for
CLIPS_LEAD = 0.45  # "clips leading": at least this share of the film's length
ONE_PART_H = 10  # a chapter that spans more hours than this is likely two parts of the story


def compose(film: Film, views: list[AssetView], chapters: list[dict]) -> tuple[Story, list[str], list[str]]:
    """A cut from an editor's plan: `[{name, title, items: [label, …]}, …]`.

    The plan says what is shown, in which order, in which chapters and under which
    titles. How long each shot is, which part of a clip, and whether it is heard
    are worked out here, the same way as in the first cut. Returns the story, the
    problems that make the plan unusable (it names things that are not there, it
    is far from the length asked for, …) and the remarks that do not."""
    brief = film.brief
    by_label = {v.label.upper(): v for v in views}
    usable = {v.id for v in candidates(views, brief.framing)}
    problems: list[str] = []
    remarks: list[str] = []
    used: dict[str, str] = {}
    sections: list[Section] = []
    for n, chapter in enumerate(chapters, 1):
        name = str(chapter.get("name") or "").strip()[:80]
        where = f"Chapter {n}" + (f" ({name})" if name else "")
        shots: list[Shot] = []
        words = str(chapter.get("title") or "").strip()[:300]
        if words:
            shots.append(Shot(title=words, duration=TITLE_S, sound=False))
        for raw in chapter.get("items") or []:
            label = str(raw).strip().upper()
            v = by_label.get(label)
            if v is None:
                problems.append(f"{where}: there is no item {label}.")
            elif label in used:
                problems.append(f"{where}: {label} is already in {used[label]}.")
            elif v.id not in usable:
                why = ("the user dropped it" if v.pick == "drop"
                       else "it is a Live Photo's clip" if v.kind == "live"
                       else f"it is {v.orientation} and the film is {brief.framing} only"
                       if brief.framing != "any" and v.orientation not in (brief.framing, "square")
                       else "a better take of the same picture exists" if not v.group_best
                       else "it cannot be shown")
                problems.append(f"{where}: {label} cannot be used: {why}.")
            else:
                used[label] = where
                shots.append(_shot(v, brief.sound))
        if not any(s.asset for s in shots):
            problems.append(f"{where} has no items.")
            continue
        sections.append(Section(title=name, note=str(chapter.get("why") or "").strip()[:300], shots=shots))
    made = Story(sections=sections)

    chosen = [by_label[label] for label in used]
    for v in views:
        if v.pick == "keep" and v.id in usable and v.label.upper() not in used:
            problems.append(f"The user kept {v.label}: it has to be in the film.")
    for i, v in enumerate(chosen):
        twin = next((o for o in chosen[:i] if o.kind == "photo" and v.kind == "photo" and v.look and o.look
                     and v.look.dhash and o.look.dhash and hamming(v.look.dhash, o.look.dhash) <= SAME_PICTURE_BITS),
                    None)
        if twin:
            remarks.append(f"{twin.label} and {v.label} are nearly the same picture.")
    for section in sections:
        times = sorted(v.taken_at for s in section.shots if s.asset and (v := by_id(views, s.asset)).taken_at)
        if len(times) > 3 and _hours(times[0], times[-1]) > ONE_PART_H:
            ends = [next(v for v in chosen if v.taken_at == at) for at in (times[0], times[-1])]
            remarks.append(
                f'Chapter "{section.title}" runs over {_hours(times[0], times[-1]):.0f} hours ({_when(ends[0])} to '
                f"{_when(ends[1])}): a day and its night are usually two parts of the story. Split it where the "
                "story turns, unless it is one part.")
    late = _out_of_order(chosen)
    if late:
        remarks.append(
            "Not where they happened in time: " + ", ".join(f"{v.label} ({_when(v)})" for v in late[:8])
            + (f" and {len(late) - 8} more" if len(late) > 8 else "")
            + ". Put them in the order of the day, unless you mean it.")
    total, want = made.duration(film.titles.on), float(brief.duration_s)
    if chosen and abs(total - want) > want * LENGTH_SLACK:
        usual = total / max(1, len(made.shots()))
        count = max(1, round(abs(total - want) / usual))
        problems.append(
            f"The cut is {_clock(total)} long and {_clock(want)} was asked for: "
            + (f"take out about {count} shots." if total > want else f"add about {count} shots."))
    clips = sum(s.duration for s in made.shots() if s.asset and by_id(views, s.asset).kind == "video")
    share = clips / total if total else 0.0
    if brief.material == "photos" and clips:
        problems.append("The brief asks for photos only: take the clips out.")
    elif brief.material == "videos" and share < 0.999 and chosen:
        problems.append("The brief asks for clips only: take the photos out.")
    elif brief.material == "mix_videos" and share < CLIPS_LEAD and chosen:
        remarks.append(f"Clips are {share:.0%} of the film's length and the brief wants them to lead (about half or "
                       "more): put clips in the place of some photos.")
    elif brief.material == "mix_photos" and share > 0.6:
        remarks.append(f"Clips are {share:.0%} of the film and the brief wants photos to lead: use fewer clips.")
    return made, problems, remarks


def _out_of_order(shown: list[AssetView]) -> list[AssetView]:
    """The items that break the order of time: the fewest that would have to move
    for the rest to be in order. The first picture is free: a film may open on a
    strong picture from later."""
    dated = [v for v in shown[1:] if v.taken_at]
    if len(dated) < 2:
        return []
    # Longest run that is in order, by the classic table: best[i] ends at item i.
    best, before = [1] * len(dated), [-1] * len(dated)
    for i, v in enumerate(dated):
        for j in range(i):
            if dated[j].taken_at <= v.taken_at and best[j] + 1 > best[i]:
                best[i], before[i] = best[j] + 1, j
    i = max(range(len(dated)), key=lambda k: best[k])
    kept = set()
    while i >= 0:
        kept.add(i)
        i = before[i]
    return [v for k, v in enumerate(dated) if k not in kept]


def _hours(start: str, end: str) -> float:
    try:
        return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 3600
    except ValueError:
        return 0.0


def _when(v: AssetView) -> str:
    """`Sat 01:07`: the day the outing began on (as everywhere else) and the clock."""
    at = v.taken_at or ""
    try:
        day = date.fromisoformat(v.day or at[:10]).strftime("%a")
    except ValueError:
        day = "?"
    return f"{day} {at[11:16]}" if len(at) >= 16 else day


def by_id(views: list[AssetView], asset_id: str) -> AssetView:
    return next(v for v in views if v.id == asset_id)


def _clock(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"
