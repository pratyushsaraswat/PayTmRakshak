from app.ports import LLMTurn
from app.core import case_service, evidence_service


class ScriptedLLM:
    """Returns pre-written turns in order. Used only to test the agent loop and guard, never in the app."""

    def __init__(self, turns):
        self.turns, self.calls = list(turns), []

    def complete(self, system, messages, tools, max_tokens=1024):
        self.calls.append({"system": system, "messages": [dict(m) for m in messages]})
        return LLMTurn(content=self.turns.pop(0), stop_reason="end_turn")


class FakeExtractor:
    def __init__(self, result):
        self.result = result

    def extract(self, image_bytes, media_type):
        return self.result


class FakeNarrator:
    def __init__(self, text):
        self.text = text

    def narrate(self, facts):
        return self.text


class FakeTranscriber:
    def __init__(self, text="ok"):
        self.text, self.calls = text, []

    def transcribe(self, audio_bytes, mime_type, language_hint=None):
        self.calls.append({"bytes": len(audio_bytes), "mime_type": mime_type, "language_hint": language_hint})
        return self.text


GOOD = {"amount_inr": 4900, "utr": "412345678901", "payee_vpa": "scammer@ybl", "timestamp_iso": "2026-11-26T10:12:00", "status": "success"}


def details(**over):
    d = {"victim_name": "Asha Verma", "victim_mobile": "9876543210", "victim_bank": "State Bank of India",
         "scam_type": "collect_request_approved", "authorised_by_victim": False,
         "story_summary": "A caller asked me to approve a request to receive a refund and Rs 4900 left my account."}
    d.update(over)
    return d


def fraud_case(db, *, evidence=GOOD, reporter="rep-1", **det):
    case = case_service.create_case(db, reporter_id=reporter, case_type="FRAUD")
    case_service.set_details(db, case, details(**det), "agent")
    evidence_service.create_manual(db, case, evidence)
    return case


def payment_case(db, *, stamps=("2026-11-26T10:00:00", "2026-11-26T10:01:00"), amount=1200, language="en"):
    case = case_service.create_case(db, case_type="PAYMENT_ISSUE", language=language)
    case_service.set_details(db, case, details(scam_type=None, authorised_by_victim=None,
                                               story_summary="I paid a shop; the app froze; I paid again and was debited twice."), "agent")
    statuses = ["success", "failed"]
    for i, ts in enumerate(stamps):
        evidence_service.create_manual(db, case, {"amount_inr": amount, "utr": f"{i + 1:012d}".replace("0", "5", 1), "payee_vpa": "medico@okaxis",
                                                  "timestamp_iso": ts, "status": statuses[i % 2]})
    return case
