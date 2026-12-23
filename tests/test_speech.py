"""What counts as speech: the filters that keep songs and whisper's inventions out."""

from __future__ import annotations

import numpy as np

from homecut import speech
from homecut.library import speaks
from homecut.models import Asset, Segment, Speech


def test_descriptions_of_the_sound_are_not_words():
    for text in ["Music playing.", "[Music]", "The music is playing.", "Outro Music.", "Música", "(upbeat music)", "♪♪"]:
        assert speech.is_junk(text), text
    for text in ["Music playing.", "[Music]", "(upbeat music)"]:
        assert speech.says_music(text), text
    assert not speech.says_music("We listened to music on the beach all day.")


def test_sign_offs_and_loops_are_dropped():
    for text in [
        "We'll be right back.", "I'll see you next time.", "Thanks for watching!", "Thank you.", "I", "Oh",
        "I'm sorry, I'm sorry, I'm sorry, I'm sorry, I'm sorry.", "Hey, hey, hey, hey, hey, hey, hey, hey.",
        "Sous-titres réalisés par la communauté d'Amara.org", "Редактор субтитров А.Семкин Корректор А.Егорова",
    ]:
        assert speech.is_junk(text), text


def test_real_sentences_are_kept():
    for text in [
        "Vous prenez les photos de Zelle.", "On a dit qu'il parle de moches !", "Look at the size of that wave.",
        "I don't know what you're saying, I don't know what you're saying.", "Un, deux, trois, souriez.",
    ]:
        assert not speech.is_junk(text), text


def test_parse_whisper_keeps_times_and_drops_junk():
    data = {"result": {"language": "fr"}, "transcription": [
        {"offsets": {"from": 500, "to": 2100}, "text": " Regarde la mer."},
        {"offsets": {"from": 2100, "to": 4000}, "text": " [Musique]"},
        {"offsets": {"from": 4000, "to": 5000}, "text": " Regarde la mer."},
        {"offsets": {"from": 6000, "to": 7000}, "text": " Merci."},
    ]}
    s = speech.parse_whisper(data)
    assert [(x.start, x.end, x.text) for x in s.segments] == [(0.5, 2.1, "Regarde la mer.")]
    assert s.language == "fr" and s.text == "Regarde la mer."
    assert speech.parse_whisper({"result": {"language": "en"}, "transcription": []}).language == ""


def click_track(bpm: float, seconds: float = 12.0, rate: int = 16000) -> np.ndarray:
    rng = np.random.default_rng(0)
    x = rng.normal(0, 0.002, int(seconds * rate)).astype(np.float32)
    step = int(rate * 60 / bpm)
    burst = (rng.normal(0, 0.5, 400) * np.exp(-np.arange(400) / 80)).astype(np.float32)
    for start in range(0, len(x) - 400, step):
        x[start : start + 400] += burst
    return x


def test_a_beat_is_found_and_noise_is_not():
    strength, tempo = speech.beat_strength(click_track(124))
    assert strength >= speech.MUSIC_BEAT
    assert min(abs(tempo - 124), abs(tempo - 62)) < 4  # the beat or every second one
    noise = np.random.default_rng(1).normal(0, 0.1, 16000 * 12).astype(np.float32)
    assert speech.beat_strength(noise)[0] < speech.MUSIC_BEAT
    assert speech.beat_strength(noise[:16000]) == (0.0, 0.0)  # too short to tell


def clip(text: str, language: str = "en", music: bool = False) -> Asset:
    seg = [Segment(start=0, end=2, text=text)] if text else []
    return Asset(id="a1", label="V001", kind="video", path="/x.mp4", name="x.mp4", source="s1",
                 speech=Speech(language=language if text else "", segments=seg, text=text, music=music))


def test_who_speaks():
    assert speaks(clip("Look at the size of that wave."))
    assert not speaks(clip("Tonight's gonna be a good night", music=True)), "words over a beat are a song"
    assert not speaks(clip("Yes!")), "too little to call speech"
    assert not speaks(clip(""))
    # Once the film says which language the family speaks, the language decides.
    assert speaks(clip("On a dit qu'ils sont moches", "fr", music=True), "fr")
    assert not speaks(clip("Tonight's gonna be a good night", "en"), "fr")
