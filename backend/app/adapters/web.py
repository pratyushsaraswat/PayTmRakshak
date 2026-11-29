"""Live web signal adapters. Each returns None when it cannot run, so the UI can say 'not checked' honestly."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger("rakshak.web")
TIMEOUT = 6.0


class SafeBrowsingChecker:
    URL = "https://safebrowsing.googleapis.com/v4/threatMatches:find"

    def __init__(self, api_key: str):
        self.key = api_key

    def unsafe_urls(self, urls: list[str]) -> list[str] | None:
        if not urls:
            return []
        body = {
            "client": {"clientId": "paytm-rakshak", "clientVersion": "1.0"},
            "threatInfo": {
                "threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
                "platformTypes": ["ANY_PLATFORM"],
                "threatEntryTypes": ["URL"],
                "threatEntries": [{"url": u} for u in urls[:20]],
            },
        }
        try:
            r = httpx.post(self.URL, params={"key": self.key}, json=body, timeout=TIMEOUT)
            r.raise_for_status()
            return sorted({m["threat"]["url"] for m in r.json().get("matches", [])})
        except Exception as exc:  # noqa: BLE001
            log.warning("safe browsing failed: %s", exc)
            return None


class SerpApiWebPresence:
    URL = "https://serpapi.com/search.json"

    def __init__(self, api_key: str):
        self.key = api_key

    def _get(self, params: dict) -> dict | None:
        try:
            r = httpx.get(self.URL, params={**params, "api_key": self.key}, timeout=TIMEOUT)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            log.warning("serpapi failed: %s", exc)
            return None

    def shop_listing(self, shop_name: str, location_hint: str | None) -> dict | None:
        q = f"{shop_name} {location_hint}".strip() if location_hint else shop_name
        data = self._get({"engine": "google_maps", "type": "search", "q": q})
        if data is None:
            return None
        places = data.get("local_results") or ([data["place_results"]] if data.get("place_results") else [])
        if not places:
            return {"found": False}
        p = places[0]
        return {"found": True, "title": p.get("title"), "rating": p.get("rating"), "reviews": p.get("reviews"), "address": p.get("address")}

    def scam_mentions(self, term: str) -> int | None:
        data = self._get({"engine": "google", "q": f'"{term}" (scam OR fraud OR cheating)', "num": 10})
        if data is None:
            return None
        term_l = term.lower()
        hits = 0
        for r in data.get("organic_results", []):
            blob = f"{r.get('title', '')} {r.get('snippet', '')}".lower()
            if term_l in blob:
                hits += 1
        return hits
