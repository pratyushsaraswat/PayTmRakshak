"""Ports: the only things the core knows about the outside world. Live and sandbox adapters implement these."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class LLMTurn:
    content: list[dict]  # Anthropic-style blocks: {"type":"text","text":..} / {"type":"tool_use","id","name","input"}
    stop_reason: str | None = None


class LLMPort(Protocol):
    def complete(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int = 1024) -> LLMTurn: ...


class EvidenceExtractor(Protocol):
    def extract(self, image_bytes: bytes, media_type: str) -> dict:
        """Returns {"is_payment_screenshot": bool, "values": {...}, "confidence": {field: 0..1}}."""


class Narrator(Protocol):
    def narrate(self, facts: dict) -> str: ...


class MessageAnalyzer(Protocol):
    def analyze(self, text: str) -> dict[str, bool]: ...


class Transcriber(Protocol):
    def transcribe(self, audio_bytes: bytes, mime_type: str, language_hint: str | None = None) -> str:
        """Returns the transcript text (can be empty if no speech was detected)."""


@dataclass
class HoldReceipt:
    reference: str
    simulated: bool
    message: str


class FraudNetPort(Protocol):
    def request_hold(self, *, case_id: str, utr: str, payee_vpa: str, amount_inr: float) -> HoldReceipt: ...


class LinkChecker(Protocol):
    def unsafe_urls(self, urls: list[str]) -> list[str] | None:
        """Unsafe URLs, or None if the check could not run."""


class WebPresence(Protocol):
    def shop_listing(self, shop_name: str, location_hint: str | None) -> dict | None:
        """{'found': bool, 'rating':..., 'reviews':...} or None if not checked."""

    def scam_mentions(self, term: str) -> int | None:
        """Number of web results that pair the term with scam/fraud wording, or None if not checked."""


@dataclass
class Services:
    llm: LLMPort | None = None
    extractor: EvidenceExtractor | None = None
    narrator: Narrator | None = None
    message_analyzer: MessageAnalyzer | None = None
    transcriber: Transcriber | None = None
    fraudnet: FraudNetPort | None = None
    link_checker: LinkChecker | None = None
    web: WebPresence | None = None
    live: dict = field(default_factory=dict)  # name -> bool, shown in the UI
