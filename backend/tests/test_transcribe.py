from app import clock
from app.adapters.sandbox import SandboxFraudNet
from app.api import create_app
from app.db import create_all, make_engine, make_session_factory
from app.ports import Services
from fastapi.testclient import TestClient

from .fakes import FakeTranscriber

WEBM = b"\x1aE\xdf\xa3" + b"0" * 64  # not a real webm file; the transcriber is faked, so content doesn't matter


def build(services):
    engine = make_engine("sqlite://")
    create_all(engine)
    clock.reset()
    return TestClient(create_app(make_session_factory(engine), services, start_scheduler=False))


def test_transcribe_sends_bytes_and_language_hint_to_the_transcriber():
    fake = FakeTranscriber("hello there")
    with build(Services(fraudnet=SandboxFraudNet(), transcriber=fake)) as c:
        r = c.post("/transcribe", files={"file": ("clip.webm", WEBM, "audio/webm")}, data={"language": "hi"})
        assert r.status_code == 200 and r.json() == {"text": "hello there"}
        assert fake.calls == [{"bytes": len(WEBM), "mime_type": "audio/webm", "language_hint": "hi"}]


def test_transcribe_without_a_transcriber_says_so():
    with build(Services(fraudnet=SandboxFraudNet())) as c:
        r = c.post("/transcribe", files={"file": ("clip.webm", WEBM, "audio/webm")})
        assert r.status_code == 503 and "audio support" in r.json()["detail"]


def test_transcribe_rejects_bad_content_type():
    with build(Services(fraudnet=SandboxFraudNet(), transcriber=FakeTranscriber())) as c:
        assert c.post("/transcribe", files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 415


def test_transcribe_accepts_browser_codec_params_and_strips_them():
    """Real browsers send e.g. "audio/webm;codecs=opus", not the bare "audio/webm"."""
    fake = FakeTranscriber("hi")
    with build(Services(fraudnet=SandboxFraudNet(), transcriber=fake)) as c:
        r = c.post("/transcribe", files={"file": ("clip.webm", WEBM, "audio/webm;codecs=opus")})
        assert r.status_code == 200
        assert fake.calls[0]["mime_type"] == "audio/webm"
