"""How the film sounds: what music to ask for, where its beats are, which clips are
heard, and the takes of music kept on disk.

Nothing here calls a model. The suggestion is counting (which kind of place the
shots show), the beats are measured on the music, and moving cuts onto them is
arithmetic: each can be explained to the user in a sentence.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from .media import ffmpeg
from .models import LIVE_FRONT, LIVE_UNDER, AssetView, Film, Mood, Peaks, SoundAdvice, Story, TitleOn, Track
from .music import LONGEST_S, SHORTEST_S
from .ops import OpError
from .speech import onset_flux
from .store import atomic_write
from .story import heard, live_level, live_sound

MIDWAY = (LIVE_UNDER + LIVE_FRONT) / 2  # above it a clip counts as in front, below as under the music

RATE = 16000
SHORTEST_SHOT_S = 0.8  # no cut moved onto a beat leaves a shot shorter than this
CLEAR_BEAT = 0.12  # from this strength the beats heard in the music are trusted
TAIL_S = 2.0  # music past the last picture, to end on rather than be cut

# Each mood: a description the music model follows well (its guide asks for genre,
# instruments, mood and mix, in that order), a tempo, and the words in captions'
# tags and settings that point to it.
_MOODS: list[tuple[Mood, str, set[str]]] = [
    (Mood(id="club", label="Club night", bpm=122, prompt=(
        "Melodic house, instrumental. Four-on-the-floor kick, warm rolling bassline, bright plucked synth chords, "
        "airy pads, crisp hi-hats. Euphoric and sun-soaked, builds to a hands-in-the-air drop, then a gentle "
        "outro. Clean modern club mix.")),
     "a party, a concert or a club",
     {"club", "nightclub", "dj", "lasers", "nightlife", "festival", "concert", "party", "rave", "dance", "dancing",
      "stage", "crowd", "performance"}),
    (Mood(id="sunny", label="Sunny holiday", bpm=108, prompt=(
        "Tropical house, instrumental. Marimba and steel-drum melody, soft kick, shaker, warm bass, sunny guitar "
        "plucks. Relaxed and happy, a holiday by the sea. Wide, clean mix.")),
     "the sea, a pool or the sun",
     {"beach", "pool", "poolside", "sea", "ocean", "summer", "resort", "boat", "boats", "palm", "harbor", "sunset",
      "swimming", "island", "coast", "coastal", "vacation", "holiday", "sunbathing"}),
    (Mood(id="playful", label="Playful", bpm=116, prompt=(
        "Playful acoustic pop, instrumental. Ukulele, handclaps, glockenspiel, whistled melody, light upright "
        "bass. Cheerful and bouncy, a sunny afternoon with children. Bright, close mix.")),
     "children, play or animals",
     {"child", "children", "kid", "kids", "baby", "toddler", "playground", "birthday", "toys", "toy", "dog", "cat",
      "pet", "zoo", "playing", "game", "cake", "balloons"}),
    (Mood(id="warm", label="Warm and close", bpm=92, prompt=(
        "Warm acoustic folk, instrumental. Fingerpicked acoustic guitar, soft piano, brushed drums, gentle strings. "
        "Tender and nostalgic, a little fuller toward the end. Intimate, natural mix.")),
     "family, a table or a home",
     {"family", "dinner", "lunch", "christmas", "home", "wedding", "grandparents", "grandmother", "grandfather",
      "table", "restaurant", "meal", "couple", "hug", "kitchen", "garden", "portrait", "toast"}),
    (Mood(id="cinematic", label="Wide open", bpm=100, prompt=(
        "Cinematic orchestral, instrumental. A piano motif, swelling strings, soft percussion that builds, french "
        "horns at the climax. Wide open and uplifting, a journey through big landscapes. Spacious mix.")),
     "mountains, nature or the road",
     {"mountain", "mountains", "hike", "hiking", "landscape", "nature", "forest", "snow", "ski", "skiing", "lake",
      "trail", "scenery", "desert", "road", "trek", "ruins", "temple", "valley", "river", "waterfall", "summit"}),
    (Mood(id="city", label="Out in the city", bpm=112, prompt=(
        "Upbeat indie pop, instrumental. Clean electric guitar riff, driving bass, tight drums, handclaps, a bright "
        "synth line. Curious and forward-moving, a day exploring a city. Punchy modern mix.")),
     "streets, buildings or a town",
     {"city", "street", "streets", "town", "architecture", "museum", "market", "buildings", "building", "walking",
      "cafe", "square", "church", "cathedral", "monument", "shopping", "bridge"}),
]
MOODS: list[Mood] = [m for m, _, _ in _MOODS]
DEFAULT_MOOD = "warm"


def music_length(film_s: float) -> float:
    """The length of music to ask for: the film and a tail to end on, within what the model makes."""
    return round(max(SHORTEST_S, min(film_s + TAIL_S, LONGEST_S)), 1)


def _words(v: AssetView) -> set[str]:
    d = v.describe
    if d is None:
        return set()
    return set(re.findall(r"[a-zà-ÿ]+", " ".join([*d.tags, d.setting]).lower()))


def advice(film: Film, views: list[AssetView]) -> SoundAdvice:
    by = {v.id: v for v in views}
    shots = film.story.shots() if film.story else []
    shown = [by[s.asset] for s in shots if s.asset in by]
    basis = shown or [v for v in views if v.score >= 70 and v.kind in ("photo", "video")]
    counts = {m.id: sum(1 for v in basis if _words(v) & words) for m, _, words in _MOODS}
    best = max(_MOODS, key=lambda item: counts[item[0].id])
    if basis and counts[best[0].id] >= max(2, 0.2 * len(basis)):
        mood, what = best[0], best[1]
        of = "shots" if shown else "of the best items"
        reason = f"{counts[mood.id]} of {len(basis)} {of} show {what}: {mood.label.lower()} music fits them."
    else:
        mood = next(m for m in MOODS if m.id == DEFAULT_MOOD)
        reason = ("Nothing is described yet, so this is only a starting point." if not any(v.describe for v in basis)
                  else "The shots show a bit of everything: something warm goes with all of it.")
    film_s = film.story.duration(film.titles.on) if film.story else float(film.brief.duration_s)
    clips = [(s, by[s.asset]) for s in shots if s.asset in by and by[s.asset].kind == "video" and by[s.asset].has_audio]
    plan = film.brief.sound
    suggested = sum(1 for _, v in clips if heard(v, plan))
    with_music = sum(1 for _, v in clips if v.speech is not None and v.speech.music and not v.speaks)
    front = sum(1 for _, v in clips if live_level(v, plan) >= LIVE_FRONT)
    if plan == "music_live":
        parts = []
        if front:
            parts.append(f"Somebody speaks in {front} of the {len(clips)} clips: they come in front, and the music goes "
                         "down under them.")
        if suggested - front:
            parts.append(f"{suggested - front} have the sound of the place: it stays under the music.")
        if with_music:
            parts.append(f"Music is playing in {with_music}: under a track of its own they are better silent.")
        live_reason = " ".join(parts) or "No clip in the cut has sound of its own."
    elif plan == "live":
        live_reason = "The brief asks for the clips' own sound only: all are heard."
    else:
        live_reason = "The brief asks for music only: every clip is silent."
    return SoundAdvice(
        mood=mood.id, prompt=mood.prompt, bpm=mood.bpm, reason=reason, moods=MOODS, film_s=round(film_s, 2),
        music_s=music_length(film_s), clips=len(clips), heard=sum(1 for s, _ in clips if s.sound),
        front=sum(1 for s, _ in clips if s.sound and s.level > MIDWAY), heard_suggested=suggested,
        front_suggested=front, as_suggested=not live_changes(film, views), live_reason=live_reason)


def live_changes(film: Film, views: list[AssetView]) -> list[dict]:
    """The shots whose sound is not as the brief's plan would have it, with what it would be."""
    by = {v.id: v for v in views}
    out = []
    for s in film.story.shots() if film.story else []:
        v = by.get(s.asset)
        if v is None or v.kind != "video":
            continue
        want = live_sound(v, film.brief.sound)
        if s.sound != want["sound"] or (s.sound and abs(s.level - want["level"]) > 0.01):
            out.append({"id": s.id, **want} if want["sound"] else {"id": s.id, "sound": False})
    return out


# ───────────────────────────── beats ─────────────────────────────


async def decode(path: Path) -> np.ndarray:
    """The sound of a file as mono samples at 16 kHz, -1 to 1."""
    raw = await ffmpeg(["-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], capture=True,
                       what=f"reading {path.name}")
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


PEAKS_V = 1  # raise it when the method changes: what was kept is then measured again
PEAKS_PER_S = 50  # readings a second: one a pixel at the timeline's deepest zoom would be more than is seen
PEAKS_MOST = 30000  # a longer sound gets fewer readings a second


def peaks_of(samples: np.ndarray, rate: int = RATE, per_s: int = PEAKS_PER_S) -> Peaks:
    """How loud a sound is over time, for drawing it: the loudest sample of each part,
    0 to 1 (of full scale, not stretched to the loudest: a quiet clip is drawn quiet)."""
    duration = len(samples) / rate
    while per_s > 5 and duration * per_s > PEAKS_MOST:
        per_s //= 2
    step = max(1, rate // per_s)
    whole = len(samples) // step * step
    loud = np.abs(samples[:whole]).reshape(-1, step).max(axis=1) if whole else np.zeros(0, dtype=np.float32)
    if whole < len(samples):  # what is left of the last part
        loud = np.append(loud, np.abs(samples[whole:]).max())
    return Peaks(v=PEAKS_V, rate=rate / step, duration_s=round(duration, 3),
                 peaks=[round(float(p), 3) for p in np.minimum(loud, 1.0)])


async def peaks(source: Path, kept: Path) -> Peaks:
    """The loudness over time of a file's sound (`peaks_of`), measured once and kept
    in `kept` (in the film's folder; the file itself is only read)."""
    try:
        if kept.stat().st_mtime >= source.stat().st_mtime:
            known = Peaks.model_validate_json(kept.read_text())
            if known.v == PEAKS_V:
                return known
    except (OSError, ValueError):
        pass
    found = peaks_of(await decode(source))
    atomic_write(kept, found.model_dump_json())
    return found


def find_beats(samples: np.ndarray, hint: float | None = None, rate: int = RATE) -> tuple[list[float], float, float]:
    """(when each beat falls, beats a minute, how clear the beat is 0-1).

    The tempo is the interval at which the onsets best repeat (near `hint`, the
    tempo the music model planned, when there is one). The beats are then placed by
    dynamic programming (Ellis 2007): each beat sits on a strong onset about one
    interval after the one before, so the grid follows the music where it drifts
    instead of running straight through it."""
    flux = onset_flux(samples, rate)
    if flux is None or flux.std() < 1e-6:
        return [], 0.0, 0.0
    n = len(flux)
    g = flux - flux.mean()
    size = 1 << (2 * n - 1).bit_length()
    ac = np.fft.irfft(np.abs(np.fft.rfft(g, size)) ** 2)[:n]
    ac = ac / (ac[0] + 1e-9)
    if hint:
        lo, hi = max(20, round(6000 / hint * 0.94)), min(n - 2, round(6000 / hint * 1.06) + 1)
        weight = np.ones(hi - lo)
    else:  # 60 to 180 beats a minute, with a leaning toward 120
        lo, hi = 33, min(n - 2, 101)
        weight = np.exp(-0.5 * (np.log2(np.arange(lo, hi) / 50.0) / 0.9) ** 2)
    if hi <= lo:
        return [], 0.0, 0.0
    lag = lo + int(np.argmax(ac[lo:hi] * weight))
    strength = float(max(0.0, ac[lag]))
    # The same peak eight beats later says the interval eight times more finely.
    period = float(lag)
    far = 8 * lag
    if far + 8 < n:
        period = (far - 8 + int(np.argmax(ac[far - 8 : far + 9]))) / 8.0

    f = flux / flux.std()
    score = f.copy()
    back = np.full(n, -1, dtype=np.int64)
    near, wide, tight = max(1, round(period / 2)), round(period * 2), 100.0
    for t in range(near, n):
        first = max(0, t - wide)
        prev = np.arange(first, t - near + 1)
        if prev.size == 0:
            continue
        cost = score[prev] - tight * np.log((t - prev) / period) ** 2
        j = int(np.argmax(cost))
        score[t] = f[t] + cost[j]
        back[t] = prev[j]
    t = int(n - round(period) + np.argmax(score[n - round(period):])) if n > period else int(np.argmax(score))
    frames = []
    while t >= 0:
        frames.append(t)
        t = int(back[t])
    frames.reverse()
    hop, win = rate // 100, 512
    times = [(fr + 1) * hop / rate + win / (2 * rate) for fr in frames]  # the middle of the window where energy rose
    # A quiet start has no onsets to follow: carry the grid back to the top evenly.
    step = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 2 else period / 100
    while times and times[0] - step > 0.02:
        times.insert(0, times[0] - step)
    bpm = 60.0 / step if step > 0 else 0.0
    return [round(x, 3) for x in times], round(bpm, 2), round(strength, 3)


def grid(bpm: float, duration_s: float) -> list[float]:
    """Even beats from the top: what is left when no beat is heard clearly."""
    if not bpm or bpm <= 0:
        return []
    step = 60.0 / bpm
    return [round(i * step, 3) for i in range(int(duration_s / step) + 1)]


def measure(samples: np.ndarray, planned_bpm: float | None, duration_s: float) -> tuple[list[float], float | None, str]:
    """(beats, beats a minute, where they come from) for a piece of music."""
    beats, bpm, strength = find_beats(samples, planned_bpm)
    if beats and strength >= CLEAR_BEAT:
        return beats, bpm, "sound"
    if planned_bpm:
        return grid(planned_bpm, duration_s), float(planned_bpm), "plan"
    return [], None, "none"


def on_the_beat(story: Story, beats: list[float], assets: dict, on: TitleOn) -> list[dict]:
    """New lengths that put every cut on a beat: `[{id, duration}]` for the shots that change.

    Each cut goes to the beat nearest to where it was in the film, so no cut moves
    by more than half a beat and the film keeps its length. A clip never runs past
    its own end (the next cut then makes up for it); a shot is left alone where the
    music has no beat for it (after the music ends, for instance). A title that
    lies over a shot (`on`, the film's `titles.on`) makes no cut and is left alone."""
    if not beats:
        return []
    marks = np.asarray(beats, dtype=np.float64)
    changes: list[dict] = []
    at = was = 0.0  # where the shot starts now, and where it started before anything moved
    shots = [s for s, takes in story.run(on) if takes]
    for i, shot in enumerate(shots):
        asset = assets.get(shot.asset)
        longest = 120.0
        if asset is not None and asset.kind != "photo" and asset.duration_s:
            longest = max(0.5, asset.duration_s - shot.start)
        ok = marks[(marks >= at + SHORTEST_SHOT_S - 1e-6) & (marks <= at + longest + 1e-6)]
        duration = shot.duration
        if ok.size and i < len(shots) - 1:  # the last shot ends the film: nothing is cut there
            end = float(ok[np.argmin(np.abs(ok - (was + shot.duration)))])
            duration = round(end - at, 2)
            if abs(duration - shot.duration) >= 0.01:
                changes.append({"id": shot.id, "duration": duration})
        at += duration
        was += shot.duration
    return changes


def cuts_on_beat(story: Story, beats: list[float], on: TitleOn, tolerance_s: float = 0.06) -> tuple[int, int]:
    """(cuts that fall on a beat, cuts in all), for telling the user where things stand."""
    shots = [s for s, takes in story.run(on) if takes]
    if not beats:
        return 0, max(0, len(shots) - 1)
    marks = np.asarray(beats)
    at, hits = 0.0, 0
    for shot in shots[:-1]:
        at += shot.duration
        hits += int(np.min(np.abs(marks - at)) <= tolerance_s)
    return hits, max(0, len(shots) - 1)


# ───────────────────────────── the takes on disk ─────────────────────────────


def folder(project_dir: Path) -> Path:
    return project_dir / "sound"


def load_tracks(project_dir: Path) -> list[Track]:
    out = []
    for path in sorted(folder(project_dir).glob("tk_*.json")):
        try:
            track = Track.model_validate_json(path.read_text())
        except ValueError:
            continue
        if (folder(project_dir) / f"{track.id}.flac").is_file():
            out.append(track)
    return sorted(out, key=lambda t: t.created_at)


def save_track(project_dir: Path, track: Track) -> None:
    atomic_write(folder(project_dir) / f"{track.id}.json", json.dumps(track.model_dump(mode="json"), indent=1))


def track_file(project_dir: Path, track_id: str, kind: str) -> Path:
    if not re.fullmatch(r"tk_[0-9a-f]+", track_id) or kind not in ("flac", "m4a"):
        raise OpError("No such piece of music.")
    return folder(project_dir) / f"{track_id}.{kind}"


OWN_MUSIC = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".aif", ".aiff", ".ogg", ".opus")
OWN_MUSIC_MAX = 400 * 1024 * 1024  # bytes: an hour of uncompressed sound fits; a film does not


async def bring_in(source: Path, flac: Path) -> None:
    """A piece of music of the user's own, kept the way the takes are: FLAC, 48 kHz,
    stereo, nothing but the sound (no cover picture, no tags)."""
    await ffmpeg(["-i", str(source), "-map", "0:a:0", "-vn", "-map_metadata", "-1", "-ar", "48000", "-ac", "2",
                  "-c:a", "flac", str(flac)], what="reading the music")


async def small_copy(flac: Path) -> Path:
    """An AAC copy the browser plays and seeks in quickly; the FLAC stays for the export."""
    out = flac.with_suffix(".m4a")
    await ffmpeg(["-i", str(flac), "-vn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)],
                 what="making the small copy of the music")
    return out
