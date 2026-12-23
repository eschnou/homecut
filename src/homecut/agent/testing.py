"""A scripted stand-in for the language model, for tests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from .llm import Chunk, RequestOptions, ToolCallDelta


def tool_call(name: str, args: dict | str, call_id: str | None = None) -> dict:
    return {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args), "id": call_id}


class ScriptedLLM:
    """Each `stream` call pops the next response: a dict with optional `thinking`,
    `text`, `tool_calls` (list of `tool_call(...)`), `finish_reason`, or an
    Exception to raise. Text and arguments are streamed in small pieces."""

    base_url = "scripted://"

    def __init__(self, responses: list[dict | Exception], piece: int = 7):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.piece = piece

    async def stream(self, messages: list[dict], tools: list[dict] | None,
                     options: RequestOptions) -> AsyncIterator[Chunk]:
        self.requests.append({"messages": json.loads(json.dumps(messages)), "tools": tools, "options": options})
        if not self.responses:
            raise AssertionError("ScriptedLLM ran out of responses")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        p = self.piece
        for key, field in (("thinking", "reasoning"), ("text", "content")):
            s = r.get(key, "")
            for i in range(0, len(s), p):
                yield Chunk(**{field: s[i:i + p]})
        for idx, call in enumerate(r.get("tool_calls", [])):
            yield Chunk(tool_calls=[ToolCallDelta(index=idx, id=call.get("id") or f"call_{idx}", name=call["name"])])
            args = call["arguments"]
            for i in range(0, len(args), p):
                yield Chunk(tool_calls=[ToolCallDelta(index=idx, arguments=args[i:i + p])])
        yield Chunk(finish_reason=r.get("finish_reason") or ("tool_calls" if r.get("tool_calls") else "stop"))
        yield Chunk(usage={"prompt_tokens": 100, "completion_tokens": 10})
