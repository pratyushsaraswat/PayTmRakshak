"""Rakshak Check: a pre-payment risk check on a UPI ID, a message and/or a shop name.

Rules first. The model only reads messages into fixed boolean flags. Hard-block rules always force red.
"No red flags found" is never claimed as "safe", and any check that could not run is listed as not checked.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..ports import Services
from . import policy, registry, validators

REASONS = {
    "registry_confirmed": ("A Paytm reviewer has confirmed this UPI ID as fraud.", "Paytm की समीक्षा में यह UPI ID धोखाधड़ी वाली पुष्ट हुई है।"),
    "registry_reported": ("{n} people reported this UPI ID with verified payment evidence.", "{n} लोगों ने सत्यापित सबूत के साथ इस UPI ID की शिकायत की है।"),
    "malformed_vpa": ("This is not a valid UPI ID format (name@bank).", "यह सही UPI ID फ़ॉर्मेट (name@bank) नहीं है।"),
    "unknown_handle": ("The bank/app part after @ is not in our list of known UPI handles.", "@ के बाद वाला बैंक/ऐप हमारी जानी-पहचानी UPI सूची में नहीं है।"),
    "asks_to_approve_to_receive": ("The message asks you to approve a request, scan, or enter your UPI PIN to RECEIVE money. You never need to do that to receive money.", "मैसेज पैसे पाने के लिए अप्रूव/स्कैन/UPI PIN डालने को कहता है। पैसे पाने के लिए इसकी ज़रूरत नहीं होती।"),
    "cashback_or_lottery": ("The message promises cashback, a prize or a lottery win.", "मैसेज कैशबैक, इनाम या लॉटरी का वादा करता है।"),
    "urgency": ("The message pushes you to act urgently.", "मैसेज जल्दबाज़ी करने का दबाव डालता है।"),
    "fake_kyc_or_authority": ("The message looks like a fake KYC, bank or authority notice.", "मैसेज नकली KYC, बैंक या सरकारी नोटिस जैसा लगता है।"),
    "remote_access_app": ("The message asks you to install or use a screen-sharing app.", "मैसेज स्क्रीन-शेयरिंग ऐप इंस्टॉल करने को कहता है।"),
    "collect_request": ("This looks like a payment request that takes money from you.", "यह पैसे आपसे लेने वाली पेमेंट रिक्वेस्ट जैसा लगता है।"),
    "link_flagged_unsafe": ("A link in the message is flagged as unsafe by Google Safe Browsing.", "मैसेज का एक लिंक Google Safe Browsing ने असुरक्षित बताया है।"),
    "shop_no_listing": ("We found no online listing for this shop. That is common for small shops, so confirm it another way.", "इस दुकान की ऑनलाइन लिस्टिंग नहीं मिली। छोटी दुकानों में यह आम है, इसलिए किसी और तरीके से पक्का करें।"),
    "shop_listing_found": ("This shop has an online listing{extra}.", "इस दुकान की ऑनलाइन लिस्टिंग मिली{extra}।"),
    "web_scam_mentions": ("Web pages mention this UPI ID together with scam or fraud wording.", "वेब पेजों में इस UPI ID के साथ स्कैम/फ्रॉड का ज़िक्र मिला।"),
}

URL_RE = re.compile(r"https?://[^\s]+|\b(?:[a-z0-9\-]+\.)+(?:com|in|co|xyz|top|click|link|online|site|info|org|net|app)\b/?[^\s]*", re.I)

_ACTION = re.compile(r"\b(approve|accept|authori[sz]e|enter\s+(?:your\s+)?(?:upi\s+)?pin|upi\s*pin|pin\s+daal|scan)\b|एप्रूव|अप्रूव|स्वीकार|पिन", re.I)
_RECEIVE = re.compile(r"\b(receive|credited?|refund|cashback|prize|reward|bonus|paisa\s+milega|paise\s+milenge|milega|milenge)\b|मिलेगा|मिलेंगे|प्राप्त|रिफंड|इनाम|कैशबैक", re.I)
_PATTERNS = {
    "cashback_or_lottery": re.compile(r"cash\s*back|lottery|lucky\s*draw|jackpot|\bprize\b|you\s+(?:have\s+)?won|reward\s+points|इनाम|लॉटरी|कैशबैक|जीत", re.I),
    "urgency": re.compile(r"urgent|immediately|right\s+now|last\s+chance|within\s+\d+\s*(?:hours?|hrs|minutes?)|today\s+only|expires?\s+today|abhi|turant|तुरंत|अभी|आज\s+ही", re.I),
    "fake_kyc_or_authority": re.compile(r"\bkyc\b|account\s+(?:will\s+be\s+)?(?:blocked|suspended|closed)|electricity\s+(?:bill|connection)|customs|\btrai\b|\bpolice\b|\bcbi\b|bijli|केवाईसी|बिजली|खाता\s+बंद", re.I),
    "remote_access_app": re.compile(r"any\s*desk|team\s*viewer|quick\s*support|rust\s*desk|screen\s*shar", re.I),
    "collect_request": re.compile(r"collect\s+request|payment\s+request|money\s+request|request\s+(?:of|for)\s+(?:rs\.?|₹)", re.I),
}


def rule_based_flags(text: str) -> dict[str, bool]:
    flags = {k: bool(p.search(text)) for k, p in _PATTERNS.items()}
    flags["asks_to_approve_to_receive"] = bool(_ACTION.search(text) and _RECEIVE.search(text))
    return flags


def extract_urls(text: str) -> list[str]:
    seen, out = set(), []
    for m in URL_RE.findall(text or ""):
        u = m.rstrip(".,;)")
        if u.lower() not in seen:
            seen.add(u.lower())
            out.append(u if u.lower().startswith("http") else "http://" + u)
    return out


@dataclass
class Signal:
    key: str
    weight: int = 0
    hard_block: bool = False
    detail: dict = field(default_factory=dict)


def _reason(sig: Signal) -> dict:
    en, hi = REASONS[sig.key]
    fmt = {"n": sig.detail.get("n", ""), "extra": sig.detail.get("extra", "")}
    return {"key": sig.key, "weight": sig.weight, "hard_block": sig.hard_block, "en": en.format(**fmt), "hi": hi.format(**fmt)}


def run_check(db: Session, services: Services, *, upi_id: str | None = None, message: str | None = None,
              shop_name: str | None = None, location_hint: str | None = None) -> dict:
    cfg = policy.get_policy(db, "trust_scoring")
    sigs_cfg = cfg["signals"]
    signals: list[Signal] = []
    not_checked: list[str] = []
    checked: list[str] = []

    def add(key: str, **detail) -> None:
        c = sigs_cfg[key]
        signals.append(Signal(key, int(c.get("weight", 0)), bool(c.get("hard_block")), detail))

    registry_view = None
    vpa = validators.normalise_vpa(upi_id) if upi_id else None
    if vpa:
        checked.append("UPI ID format and bank handle")
        if not validators.VPA_RE.match(vpa):
            add("malformed_vpa")
        else:
            if validators.lookup_handle(db, vpa) is None:
                add("unknown_handle")
            registry_view = registry.public_view(db, vpa)
            checked.append("Rakshak warning registry")
            if registry_view["status"] == "confirmed":
                add("registry_confirmed")
            elif registry_view["status"] in ("reported", "under_review"):
                add("registry_reported", n=registry_view["reporters"])
            if services.web is not None:
                hits = services.web.scam_mentions(vpa)
                if hits is None:
                    not_checked.append("Web search for scam mentions of this UPI ID (provider failed)")
                else:
                    checked.append("Web search for scam mentions")
                    if hits > 0:
                        add("web_scam_mentions", hits=hits)
            else:
                not_checked.append("Web search for scam mentions (SERPAPI_KEY not set)")

    if message and message.strip():
        flags = rule_based_flags(message)
        checked.append("Message wording (rules)")
        if services.message_analyzer is not None:
            try:
                for k, v in services.message_analyzer.analyze(message).items():
                    flags[k] = flags.get(k, False) or bool(v)
                checked.append("Message wording (AI)")
            except Exception:  # noqa: BLE001
                not_checked.append("AI reading of the message (call failed; rules were still applied)")
        else:
            not_checked.append("AI reading of the message (no LLM key set; rules were still applied)")
        for k, v in flags.items():
            if v and k in sigs_cfg:
                add(k)
        urls = extract_urls(message)
        if urls:
            if services.link_checker is None:
                not_checked.append("Link safety (GOOGLE_SAFE_BROWSING_KEY not set)")
            else:
                bad = services.link_checker.unsafe_urls(urls)
                if bad is None:
                    not_checked.append("Link safety (provider failed)")
                else:
                    checked.append("Link safety (Google Safe Browsing)")
                    if bad:
                        add("link_flagged_unsafe", urls=bad)

    if shop_name and shop_name.strip():
        if services.web is None:
            not_checked.append("Shop listing (SERPAPI_KEY not set)")
        else:
            listing = services.web.shop_listing(shop_name, location_hint)
            if listing is None:
                not_checked.append("Shop listing (provider failed)")
            else:
                checked.append("Shop listing")
                if listing.get("found"):
                    bits = [f"rating {listing['rating']}"] if listing.get("rating") else []
                    if listing.get("reviews"):
                        bits.append(f"{listing['reviews']} reviews")
                    add("shop_listing_found", extra=(" (" + ", ".join(bits) + ")") if bits else "")
                else:
                    add("shop_no_listing")
        not_checked.append("Name on the UPI ID vs shop name (needs Paytm / bank verification access)")

    risk = max(0, min(100, sum(s.weight for s in signals)))
    hard = any(s.hard_block for s in signals)
    bands = cfg["bands"]
    band = "red" if hard or risk >= bands["red_at"] else "yellow" if risk >= bands["yellow_at"] else "green"
    reasons = [_reason(s) for s in signals if s.weight >= 0 or s.hard_block]
    positives = [_reason(s) for s in signals if s.weight < 0 and not s.hard_block]
    headline = {
        "red": ("Don't pay.", "पेमेंट न करें।"),
        "yellow": ("Be careful. Verify before paying.", "सावधान रहें। पेमेंट से पहले जाँच करें।"),
        "green": ("No red flags found in the checks we could run. This is not a guarantee.", "हमारी जाँच में कोई खतरे का संकेत नहीं मिला। यह गारंटी नहीं है।"),
    }[band]
    return {
        "band": band, "trust_score": 100 - (100 if hard else risk), "risk_points": risk, "hard_blocked": hard,
        "headline_en": headline[0], "headline_hi": headline[1], "reasons": reasons, "positives": positives,
        "checked": checked, "not_checked": not_checked, "registry": registry_view,
    }
