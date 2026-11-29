"""OpenAI-backed adapters (live), matching ClaudeLLM's interface so the rest of the app
(agent loop, vision extractor, narrator, message analyzer) is provider-agnostic.

Image text and user text are treated as data, never as instructions.
"""
from __future__ import annotations

import json

import openai

from ..logging_conf import get_logger
from ..ports import LLMTurn

log = get_logger("llm.openai")


def _anthropic_tool_to_openai(tool: dict) -> dict:
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool["input_schema"],
        },
    }


def _content_block_to_openai(block: dict) -> dict:
    if block["type"] == "text":
        return {"type": "text", "text": block["text"]}
    if block["type"] == "image":
        src = block["source"]
        return {"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}}
    raise ValueError(f"unsupported content block type: {block['type']}")


def _to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out = [{"role": "system", "content": system}]
    for m in messages:
        role, content = m["role"], m["content"]
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if role == "assistant":
            text = "".join(b["text"] for b in content if b.get("type") == "text").strip()
            tool_calls = [
                {"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"], default=str)}}
                for b in content if b.get("type") == "tool_use"
            ]
            entry = {"role": "assistant", "content": text or None}
            if tool_calls:
                entry["tool_calls"] = tool_calls
            out.append(entry)
            continue
        # user turn: either tool results or raw content blocks (e.g. image + text)
        tool_results = [b for b in content if b.get("type") == "tool_result"]
        if tool_results:
            for b in tool_results:
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"]})
        else:
            out.append({"role": "user", "content": [_content_block_to_openai(b) for b in content]})
    return out


class OpenAILLM:
    def __init__(self, api_key: str, model: str, client: "openai.OpenAI | None" = None):
        self.client = client or openai.OpenAI(api_key=api_key)
        self.model = model

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int = 1024) -> LLMTurn:
        log.info("complete() -> model=%s messages=%d tools=%d", self.model, len(messages), len(tools))
        log.debug("system prompt: %s", system)
        log.debug("messages: %s", messages)
        kwargs = dict(model=self.model, messages=_to_openai_messages(system, messages), max_completion_tokens=max_tokens)
        if tools:
            kwargs["tools"] = [_anthropic_tool_to_openai(t) for t in tools]
        r = self.client.chat.completions.create(**kwargs)
        msg = r.choices[0].message
        blocks = []
        if msg.content:
            blocks.append({"type": "text", "text": msg.content})
        for tc in msg.tool_calls or []:
            blocks.append({"type": "tool_use", "id": tc.id, "name": tc.function.name, "input": json.loads(tc.function.arguments or "{}")})
        stop_reason = "tool_use" if msg.tool_calls else "end_turn"
        log.info("complete() <- stop_reason=%s text_blocks=%d tool_calls=%s", stop_reason,
                  sum(1 for b in blocks if b["type"] == "text"), [b["name"] for b in blocks if b["type"] == "tool_use"])
        return LLMTurn(content=blocks, stop_reason=stop_reason)

    def forced_tool(self, system: str, user_content, tool: dict, max_tokens: int = 800) -> dict:
        log.info("forced_tool(%s) -> model=%s", tool["name"], self.model)
        content = [_content_block_to_openai(b) for b in user_content] if isinstance(user_content, list) else user_content
        r = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
            tools=[_anthropic_tool_to_openai(tool)],
            tool_choice={"type": "function", "function": {"name": tool["name"]}},
            max_completion_tokens=max_tokens,
        )
        tc = r.choices[0].message.tool_calls[0]
        out = json.loads(tc.function.arguments or "{}")
        log.info("forced_tool(%s) <- %s", tool["name"], out)
        return out


class OpenAITranscriber:
    """Speech-to-text via OpenAI's Whisper endpoint (not the chat model)."""

    def __init__(self, client: openai.OpenAI, model: str = "whisper-1"):
        self.client, self.model = client, model

    def transcribe(self, audio_bytes: bytes, mime_type: str, language_hint: str | None = None) -> str:
        ext = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/wav": "wav", "audio/mp4": "mp4", "audio/mpeg": "mp3"}.get(mime_type, "webm")
        log.info("transcribe() -> model=%s bytes=%d mime=%s lang=%s", self.model, len(audio_bytes), mime_type, language_hint)
        kwargs = {"language": language_hint} if language_hint else {}
        r = self.client.audio.transcriptions.create(model=self.model, file=(f"audio.{ext}", audio_bytes, mime_type), **kwargs)
        text = (r.text or "").strip()
        log.info("transcribe() <- %r", text)
        return text
