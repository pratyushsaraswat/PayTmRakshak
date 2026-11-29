"""Checks our request shapes and response parsing against the google-genai SDK types, using a
stub client (the SDK has no easy MockTransport like httpx-based SDKs, so we fake `models.generate_content`
directly and assert on the `config`/`contents` it was called with).
This proves the plumbing; it does not prove model accuracy, which needs a real key."""
from google.genai import types

from app.adapters.claude import ClaudeMessageAnalyzer, ClaudeNarrator, ClaudeVisionExtractor
from app.adapters.gemini_llm import GeminiLLM, GeminiTranscriber


class FakeModels:
    def __init__(self, response, seen):
        self.response, self.seen = response, seen

    def generate_content(self, *, model, contents, config):
        self.seen.append({"model": model, "contents": contents, "config": config})
        return self.response


class FakeClient:
    def __init__(self, response, seen):
        self.models = FakeModels(response, seen)


def make(parts, seen):
    response = types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts))])
    return GeminiLLM("test", "gemini-2.5-flash", client=FakeClient(response, seen))


def test_vision_extractor_sends_image_and_forced_tool_and_parses_result():
    seen = []
    llm = make([types.Part(function_call=types.FunctionCall(name="record_payment_evidence", args={
        "is_payment_screenshot": True, "amount_inr": 1200, "utr": "412345678901", "payee_vpa": "a@ybl",
        "timestamp_iso": "2026-11-26T10:00:00", "status": "failed", "confidence": {"utr": 0.9}}))], seen)
    out = ClaudeVisionExtractor(llm).extract(b"\x89PNG", "image/png")
    assert out["is_payment_screenshot"] and out["values"]["status"] == "failed" and out["values"]["utr"] == "412345678901" and out["confidence"] == {"utr": 0.9}
    req = seen[0]
    assert req["model"] == "gemini-2.5-flash"
    assert req["config"].tool_config.function_calling_config.mode == "ANY"
    assert req["config"].tool_config.function_calling_config.allowed_function_names == ["record_payment_evidence"]
    assert req["contents"][0].parts[0].inline_data.mime_type == "image/png"
    assert "never guess" in req["config"].system_instruction.lower()
    # the Anthropic-shaped schema has type: ["number", "null"] for amount_inr; Gemini needs a single type + nullable
    sent_schema = req["config"].tools[0].function_declarations[0].parameters
    assert sent_schema.properties["amount_inr"].type == "NUMBER" and sent_schema.properties["amount_inr"].nullable is True


def test_complete_returns_normalised_blocks():
    llm = make([types.Part(text="hello"), types.Part(function_call=types.FunctionCall(name="get_case_status", args={}))], [])
    turn = llm.complete("sys", [{"role": "user", "content": "hi"}], [{"name": "get_case_status", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
    assert turn.content[0] == {"type": "text", "text": "hello"}
    assert turn.content[1]["type"] == "tool_use" and turn.content[1]["name"] == "get_case_status" and turn.content[1]["input"] == {}


def test_narrator_and_message_analyzer():
    assert ClaudeNarrator(make([types.Part(text="I paid 4900.")], [])).narrate({"amount_inr": 4900}) == "I paid 4900."
    flags = {k: False for k in ("asks_to_approve_to_receive", "cashback_or_lottery", "urgency", "fake_kyc_or_authority", "remote_access_app", "collect_request")}
    flags["urgency"] = True
    out = ClaudeMessageAnalyzer(make([types.Part(function_call=types.FunctionCall(name="record_message_flags", args=flags))], [])).analyze("hurry")
    assert out["urgency"] is True and out["cashback_or_lottery"] is False


def test_history_with_tool_use_and_tool_result_round_trips():
    """The agent loop appends Anthropic-shaped assistant/tool_result blocks onto `messages`; the Gemini
    adapter must translate that history (including recovering the function name from the earlier tool_use
    block, since Gemini's function_response needs a name, unlike Anthropic's id-keyed tool_result)."""
    seen = []
    llm = make([types.Part(text="ok")], seen)
    messages = [
        {"role": "user", "content": "my payment failed"},
        {"role": "assistant", "content": [{"type": "text", "text": "checking"}, {"type": "tool_use", "id": "c1", "name": "get_case_status", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{\"state\": \"REPORTED\"}"}]},
    ]
    llm.complete("sys", messages, [])
    contents = seen[0]["contents"]
    assert contents[0].parts[0].text == "my payment failed"
    assert contents[1].parts[1].function_call.name == "get_case_status"
    assert contents[2].parts[0].function_response.name == "get_case_status"


def test_thought_signature_round_trips_through_history():
    """Gemini 3 requires the exact thought_signature from a function-call response to be sent back
    on the next turn, or the API rejects the request with INVALID_ARGUMENT. Regression for a real
    bug: the Anthropic-shaped tool_use block was dropping it on the second call in a multi-step loop."""
    seen = []
    llm = make([types.Part(function_call=types.FunctionCall(name="set_case_details", args={}), thought_signature=b"sig-123")], seen)
    turn = llm.complete("sys", [{"role": "user", "content": "hi"}], [{"name": "set_case_details", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
    tool_use_block = next(b for b in turn.content if b["type"] == "tool_use")
    assert tool_use_block["thought_signature"] == b"sig-123"

    seen.clear()
    llm2 = make([types.Part(text="ok")], seen)
    messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": [tool_use_block]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use_block["id"], "content": "{}"}]},
    ]
    llm2.complete("sys", messages, [])
    sent_part = seen[0]["contents"][1].parts[0]
    assert sent_part.thought_signature == b"sig-123"


def test_transcriber_sends_inline_audio_and_parses_text():
    seen = []
    llm = make([types.Part(text="mera paisa chala gaya")], seen)
    out = GeminiTranscriber(llm.client, "gemini-2.5-flash").transcribe(b"\x1aE\xdf\xa3fake", "audio/webm", "hi")
    assert out == "mera paisa chala gaya"
    req = seen[0]
    assert req["model"] == "gemini-2.5-flash"
    assert req["contents"][0].parts[0].inline_data.mime_type == "audio/webm"
    assert req["contents"][0].parts[0].inline_data.data == b"\x1aE\xdf\xa3fake"
    assert "transcribe" in req["config"].system_instruction.lower()
