"""Pick a model from environment variables.

Precedence:

1. ``TVPILOT_LLM_API_KEY`` with ``TVPILOT_LLM_BASE_URL`` (default: Gemini) and
   ``TVPILOT_LLM_MODEL`` — any OpenAI-compatible endpoint.
2. ``GEMINI_API_KEY`` — Gemini with the default model.
"""

import os
from collections.abc import Mapping

from tvpilot.llm.openai_compat import OpenAICompatModel

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.5-flash"

SETUP_HINT = (
    "set GEMINI_API_KEY (or TVPILOT_LLM_API_KEY + TVPILOT_LLM_BASE_URL for another provider) "
    "in the environment or in a .env file"
)


def load_model(
    env: Mapping[str, str] | None = None, *, model: str | None = None
) -> OpenAICompatModel | None:
    """Build the configured model, or return ``None`` if no API key is set."""
    env = os.environ if env is None else env
    api_key = env.get("TVPILOT_LLM_API_KEY") or env.get("GEMINI_API_KEY")
    if not api_key:
        return None
    return OpenAICompatModel(
        base_url=env.get("TVPILOT_LLM_BASE_URL") or GEMINI_BASE_URL,
        model=model or env.get("TVPILOT_LLM_MODEL") or DEFAULT_MODEL,
        api_key=api_key,
    )
