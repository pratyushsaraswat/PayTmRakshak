from __future__ import annotations

from .adapters.claude import ClaudeLLM, ClaudeMessageAnalyzer, ClaudeNarrator, ClaudeVisionExtractor
from .adapters.gemini_llm import GeminiLLM
from .adapters.openai_llm import OpenAILLM
from .adapters.sandbox import SandboxFraudNet
from .adapters.web import SafeBrowsingChecker, SerpApiWebPresence
from .config import Settings
from .logging_conf import get_logger
from .ports import Services

log = get_logger("services")


def _pick_llm(st: Settings):
    """Returns (llm, provider_name) or (None, None). LLM_PROVIDER picks a provider explicitly
    (anthropic|openai|gemini); "auto" (default) uses whichever key is set, preferring
    Anthropic, then OpenAI, then Gemini if more than one is set."""
    want = st.llm_provider
    use_anthropic = st.anthropic_api_key and want in ("auto", "anthropic", "claude")
    use_openai = st.openai_api_key and (want == "openai" or (want == "auto" and not use_anthropic))
    use_gemini = st.gemini_api_key and (want in ("gemini", "google") or (want == "auto" and not use_anthropic and not use_openai))
    if use_anthropic:
        return ClaudeLLM(st.anthropic_api_key, st.anthropic_model), "anthropic"
    if use_openai:
        return OpenAILLM(st.openai_api_key, st.openai_model), "openai"
    if use_gemini:
        return GeminiLLM(st.gemini_api_key, st.gemini_model), "gemini"
    return None, None


def build_services(st: Settings) -> Services:
    svc = Services(fraudnet=SandboxFraudNet())
    svc.live = {"anthropic": False, "openai": False, "gemini": False, "safe_browsing": False, "serpapi": False, "paytm_hold": False, "authority_filing": False}
    llm, provider = _pick_llm(st)
    if llm is not None:
        model = {"anthropic": st.anthropic_model, "openai": st.openai_model, "gemini": st.gemini_model}[provider]
        log.info("LLM provider: %s (model=%s, LLM_PROVIDER=%s)", provider, model, st.llm_provider)
        # ClaudeVisionExtractor/ClaudeNarrator/ClaudeMessageAnalyzer only call llm.complete / llm.forced_tool,
        # so they work unchanged with either provider's LLM adapter.
        svc.llm, svc.extractor = llm, ClaudeVisionExtractor(llm)
        svc.narrator, svc.message_analyzer = ClaudeNarrator(llm), ClaudeMessageAnalyzer(llm)
        svc.live[provider] = True
    else:
        log.warning("No LLM key set (checked ANTHROPIC_API_KEY, OPENAI_API_KEY, GEMINI_API_KEY; LLM_PROVIDER=%s) — AI features disabled.", st.llm_provider)
    if st.safe_browsing_key:
        svc.link_checker, svc.live["safe_browsing"] = SafeBrowsingChecker(st.safe_browsing_key), True
    if st.serpapi_key:
        svc.web, svc.live["serpapi"] = SerpApiWebPresence(st.serpapi_key), True
    log.info("live signals: %s", {k: v for k, v in svc.live.items() if k in ("safe_browsing", "serpapi")})
    return svc
