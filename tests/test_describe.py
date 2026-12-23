"""Talking to the language model: what is sent, how answers are read, what happens
when it has no room. A fake server stands in for the model."""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import picture
from openai import AsyncOpenAI

from homecut import describe
from homecut.media import ModelUnavailable, ToolError
from homecut.models import Asset, Media

ANSWER = {"caption": "Four friends on a beach.", "tags": ["beach", "friends"], "people": 4, "shot": "wide",
          "setting": "beach", "issues": [], "interest": 4, "reason": "happy faces"}


def chat(content: str) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
    })


def describer(settings, replies: list[httpx.Response], seen: list[dict]) -> describe.LLMDescriber:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return replies.pop(0)

    d = describe.LLMDescriber(settings)
    d._client = AsyncOpenAI(base_url="http://model.test/v1", api_key="local", max_retries=0,
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    d._model = "m"
    return d


@pytest.fixture
def photo(tmp_path) -> Asset:
    (tmp_path / "p.jpg").parent.mkdir(exist_ok=True)
    picture(1).save(tmp_path / "p.jpg")
    return Asset(id="a1", label="P001", kind="photo", path="/x/p.jpg", name="p.jpg", source="s",
                 taken_at="2026-06-13T18:09:00", time_precision="second", media=Media(thumb="p.jpg", preview="p.jpg"))


async def test_one_request_carries_the_picture_and_the_facts(settings, photo, tmp_path):
    seen: list[dict] = []
    d = await describer(settings, [chat("```json\n" + json.dumps(ANSWER) + "\n```")], seen).describe(photo, tmp_path)
    assert (d.caption, d.people, d.interest, d.model) == ("Four friends on a beach.", 4, 4, "m")
    sent = seen[0]
    assert sent["reasoning_effort"] == "none", "thinking would triple the time for no better captions"
    text, image = sent["messages"][1]["content"]
    assert "18:09" in text["text"] and image["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "/x/p.jpg" not in json.dumps(sent) and "p.jpg" not in text["text"], "file paths say nothing useful"


async def test_a_model_short_of_memory_is_asked_again(settings, photo, tmp_path, monkeypatch):
    monkeypatch.setattr(describe, "BUSY_WAITS_S", (0, 0))
    busy = lambda: httpx.Response(507, json={"error": {"message": "insufficient memory"}})
    seen: list[dict] = []
    d = await describer(settings, [busy(), busy(), chat(json.dumps(ANSWER))], seen).describe(photo, tmp_path)
    assert d.caption and len(seen) == 3

    seen.clear()
    with pytest.raises(ModelUnavailable, match="no memory left"):
        await describer(settings, [busy(), busy(), busy()], seen).describe(photo, tmp_path)
    assert len(seen) == 3, "it gives up after the waits, and blames the model, not the picture"


async def test_bad_answers_are_the_items_problem(settings, photo, tmp_path):
    with pytest.raises((ToolError, ValueError)):
        await describer(settings, [chat("I cannot see any image.")], []).describe(photo, tmp_path)
    with pytest.raises(ModelUnavailable):
        await describer(settings, [chat("")], []).describe(photo, tmp_path)
    with pytest.raises(ToolError, match="returned an error"):
        await describer(settings, [httpx.Response(400, json={"error": {"message": "bad image"}})], []).describe(
            photo, tmp_path)


def test_answers_are_read_leniently():
    d = describe.parse('Here you go: {"caption": "A cat.", "interest": 9, "people": "2", "issues": ["Blurry", "odd"],'
                       ' "tags": ["Cat", "cat", ""], "shot": "extreme"}', "m")
    assert d.caption == "A cat." and 1 <= d.interest <= 5
    assert d.shot in describe.SHOTS
