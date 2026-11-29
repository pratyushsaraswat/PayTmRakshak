"""Checks our request shapes and response parsing against the Anthropic SDK using a local fake HTTP transport.
(This proves the plumbing; it does not prove model accuracy, which needs a real key.)"""
import json

import anthropic

try:  # newer SDKs use the httpx2 package, older ones use httpx
    import httpx2 as hx
except ImportError:  # pragma: no cover
    import httpx as hx

from app.adapters.claude import ClaudeLLM, ClaudeMessageAnalyzer, ClaudeNarrator, ClaudeVisionExtractor


def make(content, seen):
    def handler(request: hx.Request) -> hx.Response:
        seen.append(json.loads(request.content))
        return hx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "content": content,
            "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
    client = anthropic.Anthropic(api_key="test", http_client=hx.Client(transport=hx.MockTransport(handler)), max_retries=0)
    return ClaudeLLM("test", "claude-sonnet-5-5", client=client)


def test_vision_extractor_sends_image_and_forced_tool_and_parses_result():
    seen = []
    llm = make([{"type": "tool_use", "id": "t1", "name": "record_payment_evidence", "input": {
        "is_payment_screenshot": True, "amount_inr": 1200, "utr": "412345678901", "payee_vpa": "a@ybl", "timestamp_iso": "2026-11-26T10:00:00",
        "status": "failed", "confidence": {"utr": 0.9}}}], seen)
    out = ClaudeVisionExtractor(llm).extract(b"\x89PNG", "image/png")
    assert out["is_payment_screenshot"] and out["values"]["status"] == "failed" and out["values"]["utr"] == "412345678901" and out["confidence"] == {"utr": 0.9}
    req = seen[0]
    assert req["tool_choice"] == {"type": "tool", "name": "record_payment_evidence"} and req["model"] == "claude-sonnet-5-5"
    assert req["messages"][0]["content"][0]["type"] == "image" and req["messages"][0]["content"][0]["source"]["media_type"] == "image/png"
    assert "never guess" in req["system"].lower()


def test_complete_returns_normalised_blocks():
    llm = make([{"type": "text", "text": "hello"}, {"type": "tool_use", "id": "t9", "name": "get_case_status", "input": {}}], [])
    turn = llm.complete("sys", [{"role": "user", "content": "hi"}], [{"name": "get_case_status", "description": "d", "input_schema": {"type": "object", "properties": {}}}])
    assert turn.content == [{"type": "text", "text": "hello"}, {"type": "tool_use", "id": "t9", "name": "get_case_status", "input": {}}]


def test_narrator_and_message_analyzer():
    assert ClaudeNarrator(make([{"type": "text", "text": "I paid 4900."}], [])).narrate({"amount_inr": 4900}) == "I paid 4900."
    flags = {k: False for k in ("asks_to_approve_to_receive", "cashback_or_lottery", "urgency", "fake_kyc_or_authority", "remote_access_app", "collect_request")}
    flags["urgency"] = True
    out = ClaudeMessageAnalyzer(make([{"type": "tool_use", "id": "t2", "name": "record_message_flags", "input": flags}], [])).analyze("hurry")
    assert out["urgency"] is True and out["cashback_or_lottery"] is False
