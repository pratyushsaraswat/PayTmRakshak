"""Gemini-backed adapters (live), matching ClaudeLLM's interface so the rest of the app
(agent loop, vision extractor, narrator, message analyzer) is provider-agnostic.

Image text and user text are treated as data, never as instructions.
"""
from __future__ import annotations

from google import genai
from google.genai import types

from ..logging_conf import get_logger
from ..ports import LLMTurn

log = get_logger("llm.gemini")

# Function calling only exists on v1beta; newer google-genai SDKs default to v1 and every tool call fails with 400.
API_VERSION = "v1beta"


def _thinking_off(model: str, *, agent: bool = False) -> types.ThinkingConfig | None:
    """Thinking spends the small output budgets used here and the reply comes back empty or as MALFORMED_FUNCTION_CALL.
    2.5 flash accepts a zero budget. Gemini 3 takes a level instead; the agent loop keeps the default there, because
    'minimal' made it skip tool calls. 2.5 pro cannot turn thinking down."""
    if "2.5-flash" in model:
        return types.ThinkingConfig(thinking_budget=0)
    if "gemini-3" in model and not agent:
        return types.ThinkingConfig(thinking_level="minimal")
    return None


def _sanitize_schema(schema):
    """Gemini's function schema (OpenAPI subset) doesn't support a list of types for `type`,
    the way our Anthropic-shaped tool schemas do (e.g. ["number", "null"]). Convert those to a
    single type plus nullable=True, recursively."""
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    t = out.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        out["type"] = non_null[0] if non_null else "string"
        if "null" in t:
            out["nullable"] = True
    if "properties" in out:
        out["properties"] = {k: _sanitize_schema(v) for k, v in out["properties"].items()}
    if "items" in out:
        out["items"] = _sanitize_schema(out["items"])
    return out


def _anthropic_tool_to_gemini(tool: dict) -> types.FunctionDeclaration:
    return types.FunctionDeclaration(
        name=tool["name"], description=tool.get("description", ""), parameters=_sanitize_schema(tool["input_schema"]))


def _content_block_to_gemini_part(block: dict) -> types.Part:
    if block["type"] == "text":
        return types.Part(text=block["text"])
    if block["type"] == "image":
        src = block["source"]
        return types.Part(inline_data=types.Blob(mime_type=src["media_type"], data=src["data"]))
    raise ValueError(f"unsupported content block type: {block['type']}")


def _to_gemini_contents(messages: list[dict]) -> list[types.Content]:
    id_to_name: dict[str, str] = {}
    out: list[types.Content] = []
    for m in messages:
        role, content = m["role"], m["content"]
        if isinstance(content, str):
            out.append(types.Content(role="user" if role == "user" else "model", parts=[types.Part(text=content)]))
            continue
        if role == "assistant":
            parts = []
            for b in content:
                if b.get("type") == "text":
                    parts.append(types.Part(text=b["text"]))
                elif b.get("type") == "tool_use":
                    id_to_name[b["id"]] = b["name"]
                    # Gemini 3 requires the thought_signature from the original response to be sent back
                    # verbatim on this part, or the next call fails with INVALID_ARGUMENT; see complete().
                    parts.append(types.Part(function_call=types.FunctionCall(name=b["name"], args=b.get("input") or {}),
                                             thought_signature=b.get("thought_signature")))
            out.append(types.Content(role="model", parts=parts))
            continue
        # user turn: either tool results or raw content blocks (e.g. image + text)
        tool_results = [b for b in content if b.get("type") == "tool_result"]
        if tool_results:
            parts = [types.Part(function_response=types.FunctionResponse(
                name=id_to_name.get(b["tool_use_id"], "unknown"), response={"result": b["content"]})) for b in tool_results]
            out.append(types.Content(role="user", parts=parts))
        else:
            out.append(types.Content(role="user", parts=[_content_block_to_gemini_part(b) for b in content]))
    return out


def _call(client, **kw):
    import time
    for attempt in range(4):
        try:
            return client.models.generate_content(**kw)
        except Exception as exc:  # noqa: BLE001
            if attempt == 3 or not any(s in str(exc) for s in ("503", "UNAVAILABLE", "overloaded", "429")):
                raise
            log.warning("gemini busy (%s), retry %d", str(exc)[:60], attempt + 1)
            time.sleep(2 * (attempt + 1))


class GeminiLLM:
    def __init__(self, api_key: str, model: str, client: genai.Client | None = None):
        self.client = client or genai.Client(api_key=api_key, http_options=types.HttpOptions(api_version=API_VERSION))
        self.model = model

    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int = 1024) -> LLMTurn:
        log.info("complete() -> model=%s messages=%d tools=%d", self.model, len(messages), len(tools))
        log.debug("system prompt: %s", system)
        log.debug("messages: %s", messages)
        config = types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens,
                                             thinking_config=_thinking_off(self.model, agent=True))
        if tools:
            config.tools = [types.Tool(function_declarations=[_anthropic_tool_to_gemini(t) for t in tools])]
        r = _call(self.client, model=self.model, contents=_to_gemini_contents(messages), config=config)
        blocks = []
        stop_reason = "end_turn"
        for part in ((r.candidates[0].content.parts if r.candidates and r.candidates[0].content else None) or []):
            if part.text:
                blocks.append({"type": "text", "text": part.text})
            elif part.function_call:
                blocks.append({"type": "tool_use", "id": part.function_call.id or part.function_call.name,
                                "name": part.function_call.name, "input": dict(part.function_call.args or {}),
                                "thought_signature": part.thought_signature})
                stop_reason = "tool_use"
        log.info("complete() <- stop_reason=%s text_blocks=%d tool_calls=%s", stop_reason,
                  sum(1 for b in blocks if b["type"] == "text"), [b["name"] for b in blocks if b["type"] == "tool_use"])
        return LLMTurn(content=blocks, stop_reason=stop_reason)

    def forced_tool(self, system: str, user_content, tool: dict, max_tokens: int = 800) -> dict:
        log.info("forced_tool(%s) -> model=%s", tool["name"], self.model)
        parts = [_content_block_to_gemini_part(b) for b in user_content] if isinstance(user_content, list) \
            else [types.Part(text=user_content)]
        config = types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_tokens, thinking_config=_thinking_off(self.model),
            tools=[types.Tool(function_declarations=[_anthropic_tool_to_gemini(tool)])],
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
                mode="ANY", allowed_function_names=[tool["name"]])),
        )
        r = _call(
            self.client, model=self.model, contents=[types.Content(role="user", parts=parts)], config=config)
        fc = next(p.function_call for p in r.candidates[0].content.parts if p.function_call)
        out = dict(fc.args or {})
        log.info("forced_tool(%s) <- %s", tool["name"], out)
        return out


TRANSCRIBE_SYSTEM = (
    "Transcribe the speech in this audio clip exactly as spoken, in its original language and script. "
    "Output ONLY the transcript text, nothing else — no preamble, no translation, no commentary. "
    "If there is no speech, output nothing."
)


class GeminiTranscriber:
    """Speech-to-text using Gemini's native audio understanding (no separate STT endpoint needed)."""

    def __init__(self, client: genai.Client, model: str):
        self.client, self.model = client, model

    def transcribe(self, audio_bytes: bytes, mime_type: str, language_hint: str | None = None) -> str:
        log.info("transcribe() -> model=%s bytes=%d mime=%s lang=%s", self.model, len(audio_bytes), mime_type, language_hint)
        config = types.GenerateContentConfig(system_instruction=TRANSCRIBE_SYSTEM, max_output_tokens=800)
        r = self.client.models.generate_content(
            model=self.model,
            contents=[types.Content(role="user", parts=[types.Part(inline_data=types.Blob(mime_type=mime_type, data=audio_bytes))])],
            config=config,
        )
        text = "".join(p.text or "" for p in (r.candidates[0].content.parts or [])).strip()
        log.info("transcribe() <- %r", text)
        return text
