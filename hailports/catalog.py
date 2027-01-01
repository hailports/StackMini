"""Default hosted models and their public prices.

Prices are US dollars per million tokens, read from each provider's own price
page on the CHECKED date. They are used to stop paid calls at the monthly limit.
A model that is not listed here has no price, so setup asks for one.
"""

from __future__ import annotations

import re

CHECKED = "2026-12-31"

# provider: (base url, default model, input price, output price, price page)
_ROWS = {
    "openai": ("https://api.openai.com/v1", "gpt-6-luna", 0.10, 0.50, "https://developers.openai.com/api/docs/pricing"),
    "anthropic": ("https://api.anthropic.com", "claude-haiku-5-5", 0.10, 0.50, "https://platform.claude.com/docs/en/about-claude/pricing"),
    "google": ("https://generativelanguage.googleapis.com/v1beta", "gemini-3.5-flash-lite", 0.30, 2.50, "https://aistudio.google.com/docs/pricing"),
    "xai": ("https://api.x.ai/v1", "grok-4.3", 1.25, 2.50, "https://docs.grok.com/docs/models"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-6-luna", 0.10, 0.50, "https://openrouter.ai/models"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-20b", 0.17, 0.36, "https://console.groq.com/docs/models"),
    "together": ("https://api.together.xyz/v1", "Qwen/Qwen3.5-9B", 0.17, 0.25, "https://docs.together.ai/docs/serverless-models"),
}

DEFAULTS = {name: (row[0], row[1]) for name, row in _ROWS.items()}
DEFAULTS["compatible"] = ("http://127.0.0.1:18080/v1", "local")

# Price tiers for very long prompts start at about 100,000 tokens. Callers that
# keep a running conversation stay under this many bytes, so the prices above hold.
LONG_PROMPT_BYTES = 90_000


def default_model(provider: str) -> str:
    return DEFAULTS.get(provider, DEFAULTS["compatible"])[1]


def price_page(provider: str) -> str:
    row = _ROWS.get(provider)
    return row[4] if row else ""


def price_row(provider: str, model: str, base_url: str = "") -> dict:
    """The known price, or an empty dict when it is not known."""
    row = _ROWS.get(provider)
    if row is None or model != row[1]:
        return {}
    if base_url and base_url.rstrip("/") != row[0]:
        return {}
    return {"input_per_million": row[2], "output_per_million": row[3]}


def request_options(provider: str, model: str) -> dict:
    """Fields a model needs so a short answer does not fail or come back empty.

    "temperature": False means the model refuses that field.
    """
    name = model.rsplit("/", 1)[-1]
    if provider == "openai":
        if re.match(r"gpt-6", name):
            return {"temperature": False, "extra": {"reasoning_effort": "none"}}
        if not re.match(r"(gpt-3|gpt-4|chatgpt-4)", name):
            return {"temperature": False, "extra": {}}
    if provider == "openrouter" and re.match(r"openai/(gpt-[5-9]|o\d)", model):
        extra = {"reasoning": {"effort": "none"}} if name.startswith("gpt-6") else {}
        return {"temperature": False, "extra": extra}
    if provider == "groq" and "gpt-oss" in name:
        return {"temperature": True, "extra": {"reasoning_effort": "low"}}
    if provider == "anthropic":
        extra = {}
        if re.match(r"claude-(opus|sonnet|haiku|fable)-5(-\d+)?$", name):
            extra = {"output_config": {"effort": "low"}}
        return {"temperature": False, "extra": extra}
    return {"temperature": True, "extra": {}}
