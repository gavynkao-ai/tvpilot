"""Pick a model: from settings made in the web UI, the environment, or the saved config file.

Precedence:

1. Settings passed in (the web UI's Model settings, for the running server).
2. ``TVPILOT_LLM_API_KEY`` with ``TVPILOT_LLM_BASE_URL`` (default: Gemini) and the model
   names — any OpenAI-compatible endpoint; or ``GEMINI_API_KEY`` for Gemini. A ``.env`` file
   counts as the environment.
3. The settings saved from the web UI with "Remember on this computer", in
   ``~/.config/tvpilot/config.json`` (``%APPDATA%\\tvpilot`` on Windows; ``TVPILOT_CONFIG_DIR``
   overrides). The file is outside any project, so it cannot be committed by accident.

There are two models. The vision model does everything that sends a screenshot (goals, screen
checks, chat with a screen, specs written from recordings); the text model does text-only work
(``tvpilot edit``, chat without a screen). ``TVPILOT_LLM_VISION_MODEL`` and
``TVPILOT_LLM_TEXT_MODEL`` name them; ``TVPILOT_LLM_MODEL`` fills whichever is not set, and a
missing text model is the vision model.
"""

import contextlib
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal

from tvpilot.llm.openai_compat import OpenAICompatModel

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.5-flash"
CONFIG_FILE = "config.json"

SETUP_HINT = (
    "set GEMINI_API_KEY (or TVPILOT_LLM_API_KEY + TVPILOT_LLM_BASE_URL for another provider) "
    "in the environment or in a .env file, or enter a key in the web UI's Model settings"
)

Source = Literal["web", "environment", "saved"]


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    base_url: str
    vision_model: str = ""  # suggested models; empty when the user should choose
    text_model: str = ""
    needs_key: bool = True


PROVIDERS: tuple[Provider, ...] = (
    Provider("gemini", "Google Gemini", GEMINI_BASE_URL, DEFAULT_MODEL, DEFAULT_MODEL),
    Provider("openai", "OpenAI", "https://api.openai.com/v1"),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1"),
    Provider("ollama", "Ollama (local)", "http://localhost:11434/v1", needs_key=False),
    Provider("custom", "Other (OpenAI-compatible)", ""),
)
LOCAL_KEY = "local"  # sent to providers that need no key, such as Ollama


@dataclass(frozen=True)
class ModelSettings:
    """Where to send requests, the two model names, and the key.

    ``model`` is the one a client built from these settings talks to: the vision model unless
    replaced (``load_text_model`` swaps in the text model). Empty model names are filled in
    from each other, so settings from before the split keep working. Never shown or logged
    with the key.
    """

    base_url: str
    model: str
    api_key: str
    provider: str = "custom"
    text_model: str = ""
    vision_model: str = ""

    def __post_init__(self) -> None:
        vision = self.vision_model or self.model
        object.__setattr__(self, "vision_model", vision)
        object.__setattr__(self, "text_model", self.text_model or vision)
        object.__setattr__(self, "model", self.model or vision)

    @property
    def key_hint(self) -> str:
        """The key's last characters, enough to recognize it."""
        if not self.api_key or self.api_key == LOCAL_KEY:
            return ""
        return "…" + self.api_key[-4:] if len(self.api_key) > 8 else "…"  # noqa: PLR2004

    def __repr__(self) -> str:  # keep the key out of tracebacks and logs
        return (
            f"ModelSettings(provider={self.provider!r}, base_url={self.base_url!r}, "
            f"text_model={self.text_model!r}, vision_model={self.vision_model!r}, "
            f"api_key={'<set>' if self.api_key else '<empty>'})"
        )


def config_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get("TVPILOT_CONFIG_DIR"):
        return Path(env["TVPILOT_CONFIG_DIR"])
    if sys.platform == "win32" and env.get("APPDATA"):
        return Path(env["APPDATA"]) / "tvpilot"
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "tvpilot"


def config_path() -> Path:
    return config_dir() / CONFIG_FILE


def load_saved() -> ModelSettings | None:
    """The settings saved from the web UI, if any (a broken file counts as none)."""
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))["llm"]
        settings = ModelSettings(
            base_url=str(data["base_url"]),
            model=str(data.get("vision_model") or data.get("model") or ""),
            api_key=str(data.get("api_key", "")),
            provider=str(data.get("provider", "custom")),
            text_model=str(data.get("text_model") or ""),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return settings if settings.base_url and settings.vision_model else None


def save_settings(settings: ModelSettings) -> Path:
    """Write the settings to the user's config file, readable only by this user."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"llm": asdict(settings)}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
    with contextlib.suppress(OSError):  # not supported everywhere (e.g. some Windows setups)
        path.chmod(0o600)
    return path


def forget_saved() -> bool:
    """Delete the saved settings; True if there were any."""
    try:
        config_path().unlink()
    except FileNotFoundError:
        return False
    return True


def from_environment(env: Mapping[str, str] | None = None) -> ModelSettings | None:
    env = os.environ if env is None else env
    api_key = env.get("TVPILOT_LLM_API_KEY") or env.get("GEMINI_API_KEY")
    if not api_key:
        return None
    base_url = env.get("TVPILOT_LLM_BASE_URL") or GEMINI_BASE_URL
    provider = next((p for p in PROVIDERS if p.base_url == base_url), None)
    legacy = env.get("TVPILOT_LLM_MODEL")
    vision = env.get("TVPILOT_LLM_VISION_MODEL") or legacy
    vision = vision or (provider.vision_model if provider else "") or DEFAULT_MODEL
    text = env.get("TVPILOT_LLM_TEXT_MODEL") or legacy or (provider.text_model if provider else "")
    return ModelSettings(
        base_url=base_url,
        model=vision,
        api_key=api_key,
        provider=provider.id if provider else "custom",
        text_model=text,
    )


def resolve_settings(
    env: Mapping[str, str] | None = None, *, override: ModelSettings | None = None
) -> tuple[ModelSettings, Source] | None:
    """The settings to use and where they came from, or None if no model is configured."""
    if override is not None:
        return override, "web"
    found = from_environment(env)
    if found is not None:
        return found, "environment"
    saved = load_saved()
    return (saved, "saved") if saved is not None else None


# Words in model ids that mean the model cannot chat about a screenshot: speech, image or video
# generation, embeddings, real-time audio. Provider lists are long and mostly these.
_NOT_FOR_SCREENS = re.compile(
    r"tts|audio|speech|transcribe|whisper|embed|imagen|veo|dall-e|gpt-image|moderation|"
    r"realtime|live|-image\b|image-preview|nano-banana|lyria|aqa|search|computer-use|robotics",
    re.IGNORECASE,
)


def screen_models(ids: Iterable[str]) -> list[str]:
    """The ids that may be chat models able to read screenshots, sorted for a menu."""
    return sorted({i for i in ids if i and not _NOT_FOR_SCREENS.search(i)}, key=_natural)


def _natural(text: str) -> list[int | str]:
    """Sort key that orders numbers by value: gemini-3.10 after gemini-3.9."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text.lower())]


def fetch_models(settings: ModelSettings) -> list[str]:
    """The provider's models for these settings (the model name in them is not needed)."""
    model = build_model(settings)
    try:
        return screen_models(model.list_models())
    finally:
        model.close()


def build_model(settings: ModelSettings) -> OpenAICompatModel:
    return OpenAICompatModel(
        base_url=settings.base_url, model=settings.model, api_key=settings.api_key or LOCAL_KEY
    )


def load_model(
    env: Mapping[str, str] | None = None,
    *,
    model: str | None = None,
    settings: ModelSettings | None = None,
) -> OpenAICompatModel | None:
    """Build the configured vision model, or return ``None`` if none is configured.

    ``model`` replaces the model name of whichever settings are used.
    """
    resolved = resolve_settings(env, override=settings)
    if resolved is None:
        return None
    found = resolved[0]
    return build_model(replace(found, model=model or found.vision_model))


def load_text_model(
    env: Mapping[str, str] | None = None,
    *,
    model: str | None = None,
    settings: ModelSettings | None = None,
) -> OpenAICompatModel | None:
    """Build the configured text model, or return ``None`` if none is configured.

    ``model`` replaces the model name of whichever settings are used.
    """
    resolved = resolve_settings(env, override=settings)
    if resolved is None:
        return None
    found = resolved[0]
    return build_model(replace(found, model=model or found.text_model))
