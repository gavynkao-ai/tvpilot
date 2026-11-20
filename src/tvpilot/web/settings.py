"""Model settings in the web UI: choose a provider, enter an API key, and test it.

The key stays on the server: no response ever contains it, only its last few characters.
"""

import io
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException
from PIL import Image
from pydantic import BaseModel, Field

from tvpilot.llm.base import LLMError
from tvpilot.llm.config import (
    PROVIDERS,
    ModelSettings,
    config_path,
    forget_saved,
    resolve_settings,
    save_settings,
)

if TYPE_CHECKING:
    from tvpilot.web.app import WebState

TEST_COLOR = "red"
TEST_PROMPT = "What color is the square in this image? Answer with one word."
TEST_TEXT_PROMPT = "Reply with the single word READY."


class ModelListRequest(BaseModel):
    provider: str = Field(default="custom", max_length=40)
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)  # empty: the current key
    kind: Literal["text", "vision"] = "vision"


class ModelSettingsRequest(BaseModel):
    provider: str = Field(default="custom", max_length=40)
    base_url: str = Field(min_length=1, max_length=500)
    model: str | None = Field(default=None, min_length=1, max_length=200)  # legacy alias
    text_model: str | None = Field(default=None, min_length=1, max_length=200)
    vision_model: str | None = Field(default=None, min_length=1, max_length=200)
    api_key: str | None = Field(default=None, max_length=1000)  # empty: keep the current key
    remember: bool = False
    kind: Literal["text", "vision"] = "vision"  # only used by Test


def add_settings_routes(app: FastAPI, state: "WebState") -> None:
    @app.get("/api/settings/model")
    def get_model_settings() -> dict[str, Any]:
        return describe(state)

    @app.put("/api/settings/model")
    def put_model_settings(body: ModelSettingsRequest) -> dict[str, Any]:
        settings = _settings_from(body, state)
        state.model_settings = settings
        if body.remember:
            try:
                save_settings(settings)
            except OSError as e:
                raise HTTPException(500, f"cannot save the settings: {e.strerror}") from e
        return describe(state)

    @app.delete("/api/settings/model")
    def delete_model_settings() -> dict[str, Any]:
        """Stop using the settings entered here, and forget the saved ones."""
        state.model_settings = None
        forget_saved()
        return describe(state)

    @app.post("/api/settings/model/list")
    def list_models(body: ModelListRequest) -> dict[str, Any]:
        """The provider's chat models, for the text and vision model menus."""
        base_url, api_key, provider = _endpoint(body.base_url, body.api_key, body.provider, state)
        settings = ModelSettings(base_url, "", api_key, provider)
        try:
            models = state.list_models(settings)
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        current = resolve_settings(override=state.model_settings)
        in_use = None
        if current and current[0].base_url == base_url:
            in_use = current[0].text_model if body.kind == "text" else current[0].vision_model
        return {"models": models, "current": in_use}

    @app.post("/api/settings/model/test")
    def test_model(body: ModelSettingsRequest) -> dict[str, Any]:
        """Send one small request: a text prompt to the text model, or an image to the vision
        model (to check the key, the model, and image support)."""
        settings = _settings_from(body, state)
        name = settings.text_model if body.kind == "text" else settings.vision_model
        model = state.build_model(replace(settings, model=name))
        try:
            if body.kind == "text":
                reply = model.complete("You are a helpful assistant.", TEST_TEXT_PROMPT)
            else:
                reply = model.complete("You are a helpful assistant.", TEST_PROMPT, [_test_image()])
        except LLMError as e:
            return {"ok": False, "message": str(e), "kind": body.kind}
        finally:
            model.close()
        text = reply.text.strip()
        if body.kind == "text" and "ready" not in text.lower():
            return {
                "ok": False,
                "message": f"{name} replied {text[:200]!r} instead of READY",
                "kind": body.kind,
            }
        return {
            "ok": True,
            "sees_images": body.kind == "vision" and TEST_COLOR in text.lower(),
            "reply": text[:200],
            "model": name,
            "kind": body.kind,
        }


def describe(state: "WebState") -> dict[str, Any]:
    """The active settings without the key, plus the providers to choose from."""
    resolved = resolve_settings(override=state.model_settings)
    info: dict[str, Any] = {
        "configured": resolved is not None,
        "source": None,
        "saved": config_path().is_file(),
        "saved_path": str(config_path()),
        "providers": [asdict(provider) for provider in PROVIDERS],
    }
    if resolved is not None:
        settings, source = resolved
        info.update(
            source=source,
            provider=settings.provider,
            base_url=settings.base_url,
            model=settings.model,
            text_model=settings.text_model,
            vision_model=settings.vision_model,
            key_hint=settings.key_hint,
            has_key=bool(settings.api_key),
        )
    return info


def _settings_from(body: ModelSettingsRequest, state: "WebState") -> ModelSettings:
    base_url, api_key, provider = _endpoint(body.base_url, body.api_key, body.provider, state)
    legacy = body.model.strip() if body.model else ""
    text_model = body.text_model.strip() if body.text_model else legacy
    vision_model = body.vision_model.strip() if body.vision_model else legacy
    # A name left out keeps the one in use for this endpoint, so each Test button works while
    # only its own model is chosen.
    current = resolve_settings(override=state.model_settings)
    if current is not None and current[0].base_url == base_url:
        text_model = text_model or current[0].text_model
        vision_model = vision_model or current[0].vision_model
    if not text_model or not vision_model:
        raise HTTPException(400, "choose both a text model and a vision model")
    return ModelSettings(base_url, vision_model, api_key, provider, text_model=text_model)


def _endpoint(
    base_url: str, api_key: str | None, provider_id: str, state: "WebState"
) -> tuple[str, str, str]:
    """The base URL, the key to use (the one in use if none was entered), and the provider."""
    base_url = base_url.strip()
    if not base_url.startswith(("http://", "https://")):
        raise HTTPException(400, "the base URL must start with http:// or https://")
    provider = next((p for p in PROVIDERS if p.id == provider_id), None)
    key = (api_key or "").strip()
    if not key:  # keep the key in use, as long as it is for the same endpoint
        current = resolve_settings(override=state.model_settings)
        if current is not None and current[0].base_url == base_url:
            key = current[0].api_key
    if not key and (provider is None or provider.needs_key):
        raise HTTPException(400, "enter the API key")
    return base_url, key, provider.id if provider else "custom"


def _test_image() -> bytes:
    image = Image.new("RGB", (64, 64), "white")
    image.paste(TEST_COLOR, (12, 12, 52, 52))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()
