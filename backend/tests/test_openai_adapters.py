"""Checks our request shapes and response parsing against the OpenAI SDK using a local fake HTTP transport.
(This proves the plumbing; it does not prove model accuracy, which needs a real key.)"""
import json

import openai

try:  # newer SDKs use the httpx2 package, older ones use httpx
    import httpx2 as hx
except ImportError:  # pragma: no cover
    import httpx as hx

from app.adapters.claude import ClaudeMessageAnalyzer, ClaudeNarrator, ClaudeVisionExtractor
from app.adapters.openai_llm import OpenAILLM, OpenAITranscriber


def make(message, seen):
    def handler(request: hx.Request) -> hx.Response:
        seen.append(json.loads(request.content))
        return hx.Response(200, json={
            "id": "chatcmpl_1", "object": "chat.completion", "created": 1, "model": "gpt-5",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if message.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
    client = openai.OpenAI(api_key="test", http_client=hx.Client(transport=hx.MockTransport(handler)), max_retries=0)
    return OpenAILLM("test", "gpt-5", client=client)


def test_vision_extractor_sends_image_and_forced_tool_and_parses_result():
    seen = []
    llm = make({"role": "assistant", "content": None, "tool_calls": [{
        "id": "t1", "type": "function", "function": {"name": "record_payment_evidence", "arguments": json.dumps({
            "is_payment_screenshot": True, "amount_inr": 1200, "utr": "412345678901", "payee_vpa": "a@ybl",
            "timestamp_iso": "2026-11-26T10:00:00", "status": "failed", "confidence": {"utr": 0.9}})}}]}, seen)
    out = ClaudeVisionExtractor(llm).extract(b"\x89PNG", "image/png")
    assert out["is_payment_screenshot"] and out["values"]["status"] == "failed" and out["values"]["utr"] == "412345678901" and out["confidence"] == {"utr": 0.9}
    req = seen[0]
    assert req["tool_choice"] == {"type": "function", "function": {"name": "record_payment_evidence"}} and req["model"] == "gpt-5"
    assert req["messages"][1]["content"][0]["type"] == "image_url" and req["messages"][1]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "never guess" in req["messages"][0]["content"].lower()


def test_complete_returns_normalised_blocks():
    llm = make({"role": "assistant", "content": "hello", "tool_calls": [
        {"id": "t9", "type": "function", "function": {"name": "get_case_status", "arguments": "{}"}}]}, [])
    turn = llm.complete("sys", [{"role": "user", "content": "hi"}], [{"name": "get_case_status", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
    assert turn.content == [{"type": "text", "text": "hello"}, {"type": "tool_use", "id": "t9", "name": "get_case_status", "input": {}}]


def test_narrator_and_message_analyzer():
    assert ClaudeNarrator(make({"role": "assistant", "content": "I paid 4900."}, [])).narrate({"amount_inr": 4900}) == "I paid 4900."
    flags = {k: False for k in ("asks_to_approve_to_receive", "cashback_or_lottery", "urgency", "fake_kyc_or_authority", "remote_access_app", "collect_request")}
    flags["urgency"] = True
    msg = {"role": "assistant", "content": None, "tool_calls": [
        {"id": "t2", "type": "function", "function": {"name": "record_message_flags", "arguments": json.dumps(flags)}}]}
    out = ClaudeMessageAnalyzer(make(msg, [])).analyze("hurry")
    assert out["urgency"] is True and out["cashback_or_lottery"] is False


def test_history_with_tool_use_and_tool_result_round_trips():
    """The agent loop appends Anthropic-shaped assistant/tool_result blocks onto `messages`;
    the OpenAI adapter must translate that history correctly on the next turn."""
    seen = []
    llm = make({"role": "assistant", "content": "ok"}, seen)
    messages = [
        {"role": "user", "content": "my payment failed"},
        {"role": "assistant", "content": [{"type": "text", "text": "checking"}, {"type": "tool_use", "id": "c1", "name": "get_case_status", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{\"state\": \"REPORTED\"}"}]},
    ]
    llm.complete("sys", messages, [])
    sent = seen[0]["messages"]
    assert sent[1] == {"role": "user", "content": "my payment failed"}
    assert sent[2]["tool_calls"][0]["function"]["name"] == "get_case_status"
    assert sent[3] == {"role": "tool", "tool_call_id": "c1", "content": "{\"state\": \"REPORTED\"}"}


def test_transcriber_sends_multipart_audio_and_parses_text():
    seen = []

    def handler(request: hx.Request) -> hx.Response:
        seen.append({"content_type": request.headers.get("content-type", ""), "body": request.content})
        return hx.Response(200, json={"text": "mera paisa chala gaya"})

    client = openai.OpenAI(api_key="test", http_client=hx.Client(transport=hx.MockTransport(handler)), max_retries=0)
    out = OpenAITranscriber(client, model="whisper-1").transcribe(b"\x1aE\xdf\xa3fake", "audio/webm", "hi")
    assert out == "mera paisa chala gaya"
    req = seen[0]
    assert "multipart/form-data" in req["content_type"]
    assert b'name="model"' in req["body"] and b"whisper-1" in req["body"]
    assert b'name="language"' in req["body"] and b"hi" in req["body"]
    assert b'filename="audio.webm"' in req["body"]
