"""One place to turn on logging for the whole app. Never logs API keys.

Set LOG_LEVEL=DEBUG in .env to also see full LLM prompts/responses; INFO (the default) shows
which provider/model is used, each agent step, each tool call (allowed or blocked), and a
one-line summary of what each LLM call returned.
"""
from __future__ import annotations

import logging
import os

_CONFIGURED = False


def configure_logging() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("rakshak").setLevel(level)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"rakshak.{name}")
