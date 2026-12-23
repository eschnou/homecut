"""What is said in a clip: whisper.cpp on the clip's sound.

Two things learned the hard way on earlier films:

- Whisper invents text over wind, music and silence ("Sous-titres par…", "Thank
  you."). A clip with no sound to speak of is not sent to it at all, and what
  comes back is filtered for the phrases it is known to make up.
- Faint speech (a phone at arm's length, outdoors) is missed unless the sound is
  brought up first.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shutil
import wave
from pathlib import Path

import numpy as np

from .config import Settings
from .media import ToolError, ffmpeg, remove_quietly
from .models import Asset, Segment, Speech

SPEECH_V = 2
MIN_CLIP_S = 1.5
SILENT_BELOW_DB = -48.0  # loudest half second, voice band: below this nobody is talking
TARGET_DB = -20.0
MAX_GAIN_DB = 30.0

MUSIC_BEAT = 0.2  # beat strength from which music is said to be playing (see `beat_strength`)

# Phrases whisper produces when there is no speech (they come from the subtitle files
# it was trained on: sign-offs, credits, descriptions of the sound).
JUNK = (
    "sous-titr", "merci d'avoir regard", "amara.org", "thanks for watching", "thank you for watching",
    "subtitles by", "subscribe", "abonnez-vous", "ondertitel", "untertitel", "subtítulos", "gracias por ver",
    "www.", ".com", "©", "see you next time", "see you in the next", "we'll be right back", "welcome to the show",
    "grazie a tutti", "générique", "한글자막", "teşekkür", "субтитр", "корректор", "字幕", "the end of the day",
)
JUNK_ALONE = {
    "thank you", "merci", "you", "bye", "okay", "ok", "gracias", "grazie", "oh", "i", "the", "a", "so", "yeah",
    "the end", "silence",
}
_NOISE = re.compile(r"^[\s\W]*$|^\s*[\[\(\*♪].*[\]\)\*♪]\s*$")
_MUSIC = re.compile(r"\b(music|música|musique|musik|musica|muziek|applause|singing)\b", re.IGNORECASE)
_MUSIC_ALONE = re.compile(r"^\W*(the\s+)?(intro\s+|outro\s+|upbeat\s+|dramatic\s+)?(music|música|musique|musik|musica|muziek)"
                          r"(\s+is)?(\s+playing)?\W*$", re.IGNORECASE)


def wanted(asset: Asset) -> bool:
    return asset.kind == "video" and asset.has_audio and (asset.duration_s or 0) >= MIN_CLIP_S


def says_music(text: str) -> bool:
    """The speech model described the sound instead of writing words: "[Music]", "Music playing."."""
    t = text.strip()
    return bool(_MUSIC_ALONE.match(t)) or bool(_NOISE.match(t) and _MUSIC.search(t))


def is_loop(text: str) -> bool:
    """The same few words over and over ("I'm sorry, I'm sorry, I'm sorry"): a stuck
    decoder or a chorus, never something to quote."""
    words = re.findall(r"[\w']+", text.lower())
    if len(words) < 6:
        return False
    for size in (1, 2, 3, 4, 5, 6, 7):
        phrases = [" ".join(words[i : i + size]) for i in range(0, len(words) - size + 1, size)]
        if len(phrases) >= 3 and max(phrases.count(p) for p in set(phrases)) >= 0.6 * len(phrases):
            return True
    return False


def is_junk(text: str) -> bool:
    t = text.strip().lower()
    bare = t.strip(" .!?…,")
    return (bool(_NOISE.match(t)) or bare in JUNK_ALONE or any(j in t for j in JUNK)
            or bool(_MUSIC_ALONE.match(t)) or is_loop(t))


def clean_segments(raw: list[tuple[float, float, str]]) -> list[Segment]:
    out: list[Segment] = []
    for start, end, text in raw:
        text = re.sub(r"\s+", " ", text).strip()
        if is_junk(text) or any(s.text == text for s in out):  # a repeated line is a stuck decoder
            continue
        out.append(Segment(start=round(start, 2), end=round(end, 2), text=text))
    return out


def onset_flux(samples: np.ndarray, rate: int = 16000) -> np.ndarray | None:
    """How much new energy arrives, 100 times a second: high where a note or a drum
    starts. None when the sound is under three seconds."""
    hop, win = rate // 100, 512
    n = (len(samples) - win) // hop
    if n < 300:
        return None
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    spec = np.abs(np.fft.rfft(samples[idx] * np.hanning(win).astype(np.float32), axis=1))
    flux = np.maximum(0, np.diff(np.log1p(30 * spec), axis=0)).sum(axis=1)
    return np.maximum(0, flux - np.convolve(flux, np.ones(100) / 100, mode="same"))


def beat_strength(samples: np.ndarray, rate: int = 16000) -> tuple[float, float]:
    """(strength 0-1, beats a minute) of the steadiest pulse in the sound.

    Onsets (sudden rises of energy) are found 100 times a second; if they come at a
    regular interval between a third of a second and a second, the sound correlates
    with itself shifted by that interval. Dance music scores 0.3 to 0.8, talk and
    wind under 0.1. Music with no drums is not found this way."""
    flux = onset_flux(samples, rate)
    if flux is None or flux.std() < 1e-6:
        return 0.0, 0.0
    f = flux - flux.mean()
    ac = np.correlate(f, f, mode="full")[len(f) - 1 :]
    ac = ac / (ac[0] + 1e-9)
    lo, hi = 33, 100
    lag = lo + int(np.argmax(ac[lo:hi]))
    strength = float(ac[lag])
    twice = float(ac[2 * lag]) if 2 * lag < len(ac) else 0.0
    if twice < strength:  # a real beat is also there two beats later
        strength = min(strength, twice + 0.15)
    return round(max(0.0, strength), 3), round(6000 / lag, 1)


def prepare_sound(path: Path) -> tuple[float, float, float]:
    """Bring the sound of a 16 kHz mono wav to a steady level, in place. Returns
    (level of its loudest half second in dBFS before that, beat strength, tempo)."""
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    if samples.size == 0:
        return -120.0, 0.0, 0.0
    beat, tempo = beat_strength(samples, rate)
    win = max(1, rate // 2)
    n = max(1, samples.size // win)
    rms = np.sqrt(np.mean(samples[: n * win].reshape(n, win) ** 2, axis=1) + 1e-12) if samples.size >= win else np.array(
        [float(np.sqrt(np.mean(samples**2) + 1e-12))]
    )
    loudest = float(20 * np.log10(rms.max()))
    gain = min(MAX_GAIN_DB, max(0.0, TARGET_DB - float(20 * np.log10(np.percentile(rms, 90)))))
    if gain > 1.0:
        boosted = np.clip(samples * 10 ** (gain / 20), -1.0, 1.0)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((boosted * 32767).astype(np.int16).tobytes())
    return loudest, beat, tempo


async def transcribe(asset: Asset, work_dir: Path, settings: Settings) -> Speech:
    """What is heard in one clip: words, and whether music is playing."""
    exe = shutil.which(settings.speech.command)
    if exe is None:
        raise ToolError(f"`{settings.speech.command}` was not found. Install it with `brew install whisper-cpp`.")
    if not settings.speech.model.is_file():
        raise ToolError(f"The speech model is missing: {settings.speech.model}")
    work_dir.mkdir(parents=True, exist_ok=True)
    wav, out = work_dir / "speech.wav", work_dir / "speech"
    try:
        # the voice band only: wind rumble and hiss are what whisper turns into words
        await ffmpeg(["-i", asset.path, "-vn", "-ac", "1", "-ar", "16000", "-af", "highpass=f=120,lowpass=f=6000",
                      "-c:a", "pcm_s16le", str(wav)], what=f"reading the sound of {asset.name}")
        loudest, beat, tempo = await asyncio.to_thread(prepare_sound, wav)
        music = beat >= MUSIC_BEAT
        heard = Speech(v=SPEECH_V, music=music, beat=beat, tempo=tempo if music else None)
        if loudest < SILENT_BELOW_DB:
            return heard
        # The language is always detected, never forced: a song in another language
        # must stay recognisable as such (see `library.speaks`).
        cmd = [exe, "-m", str(settings.speech.model), "-l", "auto", "-f", str(wav),
               "-oj", "-of", str(out), "-np", "-ml", "80", "-sow"]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        try:
            _, err = await proc.communicate()
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), 5)
            raise
        result = out.with_suffix(".json")
        if proc.returncode != 0 or not result.exists():
            tail = "\n".join(err.decode(errors="replace").strip().splitlines()[-3:])
            raise ToolError(f"The speech model failed on {asset.name}: {tail or 'no output'}")
        said = parse_whisper(json.loads(result.read_text(errors="replace")))
        said.beat, said.tempo = beat, heard.tempo
        said.music = music or said.music
        return said
    finally:
        remove_quietly(wav, out.with_suffix(".json"))


def parse_whisper(data: dict) -> Speech:
    raw = [
        (item["offsets"]["from"] / 1000, item["offsets"]["to"] / 1000, item.get("text", ""))
        for item in data.get("transcription", [])
        if "offsets" in item
    ]
    segments = clean_segments(raw)
    language = (data.get("result") or {}).get("language", "") if segments else ""
    return Speech(v=SPEECH_V, language=language, segments=segments, text=" ".join(s.text for s in segments),
                  music=any(says_music(text) for _, _, text in raw))
