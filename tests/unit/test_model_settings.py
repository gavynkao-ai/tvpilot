"""Model settings: where the model comes from, saving them, and the web UI's settings API."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tvpilot.devices import RokuDevice
from tvpilot.llm import LLMError, ScriptedModel
from tvpilot.llm.config import (
    DEFAULT_MODEL,
    GEMINI_BASE_URL,
    ModelSettings,
    config_dir,
    config_path,
    forget_saved,
    from_environment,
    load_model,
    load_saved,
    load_text_model,
    resolve_settings,
    save_settings,
)
from tvpilot.web import WebState, create_app

KEY = "sk-test-0123456789abcdef"
OLLAMA = "http://localhost:11434/v1"


def settings(**changes: str) -> ModelSettings:
    values = {"base_url": "https://api.example.com/v1", "model": "vision-1", "api_key": KEY}
    values.update(changes)
    return ModelSettings(**values)


# --- config ------------------------------------------------------------------------------------


def test_nothing_configured() -> None:
    assert resolve_settings({}) is None
    assert load_model({}) is None
    assert load_text_model({}) is None
    assert load_saved() is None


def test_precedence() -> None:
    save_settings(settings(model="saved-model"))
    assert resolve_settings({}) == (settings(model="saved-model"), "saved")
    env = {"GEMINI_API_KEY": "g"}
    found, source = resolve_settings(env) or (None, None)
    assert source == "environment"
    assert found == ModelSettings(GEMINI_BASE_URL, DEFAULT_MODEL, "g", "gemini")
    web = settings(model="web-model")
    assert resolve_settings(env, override=web) == (web, "web")


def test_load_model_uses_saved_settings_and_model_option() -> None:
    save_settings(settings())
    model = load_model({})
    assert model is not None
    assert model.name == "vision-1"
    assert str(model._client.base_url) == "https://api.example.com/v1/"
    assert model._client.headers["authorization"] == f"Bearer {KEY}"
    renamed = load_model({}, model="vision-2")
    assert renamed is not None
    assert renamed.name == "vision-2"


def test_keyless_provider_gets_a_placeholder_key() -> None:
    model = load_model({}, settings=settings(base_url=OLLAMA, api_key="", provider="ollama"))
    assert model is not None
    assert model._client.headers["authorization"] == "Bearer local"


def test_environment_provider_detection() -> None:
    found = from_environment(
        {"TVPILOT_LLM_API_KEY": "k", "TVPILOT_LLM_BASE_URL": "https://api.openai.com/v1"}
    )
    assert found is not None
    assert found.provider == "openai"
    assert found.text_model == found.vision_model == DEFAULT_MODEL  # OpenAI suggests none
    other = from_environment({"TVPILOT_LLM_API_KEY": "k", "TVPILOT_LLM_BASE_URL": "http://x/v1"})
    assert other is not None
    assert other.provider == "custom"
    assert other.text_model == DEFAULT_MODEL
    assert other.vision_model == DEFAULT_MODEL


def test_environment_text_and_vision_models_are_separate() -> None:
    env = {
        "TVPILOT_LLM_API_KEY": "k",
        "TVPILOT_LLM_BASE_URL": "http://x/v1",
        "TVPILOT_LLM_MODEL": "legacy",
        "TVPILOT_LLM_TEXT_MODEL": "text-1",
        "TVPILOT_LLM_VISION_MODEL": "vision-1",
    }
    found = from_environment(env)
    assert found is not None
    assert (found.model, found.text_model, found.vision_model) == ("vision-1", "text-1", "vision-1")
    text, vision = load_text_model(env), load_model(env)
    assert text is not None
    assert vision is not None
    assert (text.name, vision.name) == ("text-1", "vision-1")
    override = load_text_model(env, model="forced")
    assert override is not None
    assert override.name == "forced"


def test_legacy_environment_model_fills_both_and_explicit_values_win() -> None:
    found = from_environment({"TVPILOT_LLM_API_KEY": "k", "TVPILOT_LLM_MODEL": "legacy"})
    assert found is not None
    assert (found.text_model, found.vision_model) == ("legacy", "legacy")
    one = from_environment(
        {
            "TVPILOT_LLM_API_KEY": "k",
            "TVPILOT_LLM_MODEL": "legacy",
            "TVPILOT_LLM_TEXT_MODEL": "text-only",
        }
    )
    assert one is not None
    assert (one.text_model, one.vision_model) == ("text-only", "legacy")


def test_save_load_forget() -> None:
    path = save_settings(settings(provider="openai"))
    assert path == config_path()
    assert json.loads(path.read_text())["llm"]["api_key"] == KEY
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert load_saved() == settings(provider="openai")
    assert forget_saved()
    assert not forget_saved()
    assert load_saved() is None


@pytest.mark.parametrize(
    "content",
    ["not json", "{}", '{"llm": {"model": "m"}}', '{"llm": {"base_url": "", "model": ""}}'],
)
def test_broken_config_counts_as_none(content: str) -> None:
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(content)
    assert load_saved() is None


def test_config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert config_dir({"TVPILOT_CONFIG_DIR": "/x"}) == Path("/x")
    assert config_dir({"XDG_CONFIG_HOME": "/xdg"}) == Path("/xdg/tvpilot")
    assert config_dir({}) == Path.home() / ".config" / "tvpilot"
    monkeypatch.setattr(sys, "platform", "win32")
    assert config_dir({"APPDATA": str(tmp_path)}) == tmp_path / "tvpilot"


def test_the_key_is_never_shown() -> None:
    value = settings()
    assert KEY not in repr(value)
    assert value.key_hint == "…cdef"
    assert settings(api_key="short").key_hint == "…"
    assert settings(api_key="").key_hint == ""


# --- web ---------------------------------------------------------------------------------------


class FakeModel(ScriptedModel):
    def __init__(self, replies: list[Any]) -> None:
        super().__init__(replies)
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FailingModel(FakeModel):
    def complete(self, *args: Any, **kwargs: Any) -> Any:
        raise LLMError("401 Unauthorized: bad key")


@pytest.fixture
def state(tmp_path: Path, roku: RokuDevice) -> WebState:
    built: list[ModelSettings] = []

    def build(value: ModelSettings) -> FakeModel:
        built.append(value)
        return FakeModel(["Red."])

    state = WebState(
        device=roku,
        device_label="sim",
        screen=None,
        specs_dir=tmp_path,
        model_factory=lambda: None,
        build_model=build,
    )
    state.built = built  # type: ignore[attr-defined]
    return state


@pytest.fixture
def client(state: WebState) -> TestClient:
    return TestClient(create_app(state))


def body(**changes: Any) -> dict[str, Any]:
    values = {
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "vision-1",
        "api_key": KEY,
    }
    values.update(changes)
    return values


def test_settings_start_empty(client: TestClient) -> None:
    info = client.get("/api/settings/model").json()
    assert info["configured"] is False
    assert info["source"] is None
    assert info["saved"] is False
    assert [p["id"] for p in info["providers"]][:2] == ["gemini", "openai"]
    assert client.get("/api/status").json()["model_configured"] is False


def test_save_settings_for_this_server(client: TestClient, state: WebState) -> None:
    response = client.put("/api/settings/model", json=body())
    assert response.status_code == 200
    assert KEY not in response.text
    info = response.json()
    assert info["configured"] is True
    assert (info["source"], info["provider"], info["model"]) == ("web", "openai", "vision-1")
    assert info["key_hint"] == "…cdef"
    assert info["saved"] is False
    assert KEY not in client.get("/api/settings/model").text
    assert state.model_settings is not None
    assert state.model_settings.api_key == KEY
    assert (state.model_settings.text_model, state.model_settings.vision_model) == (
        "vision-1",
        "vision-1",
    )
    assert client.get("/api/status").json()["model_configured"] is True
    model = state.make_model()
    assert isinstance(model, FakeModel)


def test_save_split_models_and_make_the_right_model(client: TestClient, state: WebState) -> None:
    response = client.put(
        "/api/settings/model",
        json=body(model=None, text_model="text-1", vision_model="vision-1"),
    )
    assert response.status_code == 200
    info = response.json()
    assert (info["text_model"], info["vision_model"]) == ("text-1", "vision-1")
    assert info["model"] == "vision-1"
    assert state.model_settings is not None
    state.make_text_model()
    state.make_model()
    made = state.built  # type: ignore[attr-defined]
    assert [value.model for value in made[-2:]] == ["text-1", "vision-1"]


def test_test_button_can_name_only_the_model_being_tested(
    client: TestClient, state: WebState
) -> None:
    client.put(
        "/api/settings/model",
        json=body(model=None, text_model="text-1", vision_model="vision-1"),
    )
    response = client.post(
        "/api/settings/model/test",
        json={
            "provider": "openai",
            "base_url": "https://api.openai.com/v1",
            "vision_model": "vision-2",
            "api_key": None,
            "kind": "vision",
        },
    )
    assert response.status_code == 200
    assert response.json()["model"] == "vision-2"
    tested = state.built[-1]  # type: ignore[attr-defined]
    assert (tested.text_model, tested.vision_model, tested.model) == (
        "text-1",
        "vision-2",
        "vision-2",
    )


def test_empty_key_keeps_the_current_one(client: TestClient, state: WebState) -> None:
    client.put("/api/settings/model", json=body())
    renamed = client.put("/api/settings/model", json=body(model="vision-2", api_key=""))
    assert renamed.status_code == 200
    assert state.model_settings is not None
    assert (state.model_settings.model, state.model_settings.api_key) == ("vision-2", KEY)
    moved = client.put("/api/settings/model", json=body(base_url="https://other/v1", api_key=None))
    assert moved.status_code == 400
    assert "enter the API key" in moved.json()["detail"]


def test_keyless_provider_and_validation(client: TestClient) -> None:
    ollama = client.put(
        "/api/settings/model",
        json=body(provider="ollama", base_url=OLLAMA, model="qwen2.5vl", api_key=None),
    )
    assert ollama.status_code == 200
    assert ollama.json()["key_hint"] == ""
    bad = client.put("/api/settings/model", json=body(base_url="ftp://x"))
    assert bad.status_code == 400
    assert "http" in bad.json()["detail"]
    unknown = client.put("/api/settings/model", json=body(provider="mystery"))
    assert unknown.json()["provider"] == "custom"


def test_remember_and_forget(client: TestClient, state: WebState) -> None:
    info = client.put("/api/settings/model", json=body(remember=True)).json()
    assert info["saved"] is True
    assert info["saved_path"] == str(config_path())
    assert load_saved() == ModelSettings("https://api.openai.com/v1", "vision-1", KEY, "openai")
    forgotten = client.delete("/api/settings/model").json()
    assert forgotten["configured"] is False
    assert state.model_settings is None
    assert forgotten["saved"] is False
    assert load_saved() is None


def test_saved_settings_show_up_after_a_restart(client: TestClient) -> None:
    save_settings(settings())
    info = client.get("/api/settings/model").json()
    assert (info["source"], info["model"], info["saved"]) == ("saved", "vision-1", True)


def test_save_failure(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_: ModelSettings) -> Path:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("tvpilot.web.settings.save_settings", fail)
    response = client.put("/api/settings/model", json=body(remember=True))
    assert response.status_code == 500
    assert "Permission denied" in response.json()["detail"]


def test_model_test_sends_an_image(client: TestClient, state: WebState) -> None:
    result = client.post("/api/settings/model/test", json=body()).json()
    assert result == {
        "ok": True,
        "sees_images": True,
        "reply": "Red.",
        "model": "vision-1",
        "kind": "vision",
    }
    assert state.model_settings is None  # testing does not apply the settings


def test_text_model_test_does_not_send_an_image(client: TestClient, state: WebState) -> None:
    built: list[ModelSettings] = []

    def build(value: ModelSettings) -> FakeModel:
        built.append(value)
        return FakeModel(["READY."])

    state.build_model = build
    payload = body(model=None, text_model="text-1", vision_model="vision-1", kind="text")
    result = client.post("/api/settings/model/test", json=payload).json()
    assert result == {
        "ok": True,
        "sees_images": False,
        "reply": "READY.",
        "model": "text-1",
        "kind": "text",
    }
    assert built[-1].model == "text-1"


def test_model_test_reports_blind_models_and_errors(client: TestClient, state: WebState) -> None:
    models = iter([FakeModel(["Blue"]), FailingModel([])])
    made: list[FakeModel] = []

    def build(_: ModelSettings) -> FakeModel:
        made.append(next(models))
        return made[-1]

    state.build_model = build
    blind = client.post("/api/settings/model/test", json=body()).json()
    assert (blind["ok"], blind["sees_images"]) == (True, False)
    failed = client.post("/api/settings/model/test", json=body()).json()
    assert failed == {"ok": False, "message": "401 Unauthorized: bad key", "kind": "vision"}
    assert all(model.closed for model in made)
    assert made[0].calls[0].images  # the test image was sent


def test_chat_uses_the_settings_from_the_page(client: TestClient, state: WebState) -> None:
    no_model = client.post("/api/chat", json={"message": "hi"})
    assert no_model.status_code == 400
    assert "Model settings" in no_model.json()["detail"]
    client.put("/api/settings/model", json=body())
    state.build_model = lambda _: FakeModel([{"reply": "Hello!", "action": {"type": "none"}}])
    reply = client.post("/api/chat", json={"message": "hi"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["reply"] == "Hello!"


# --- model list --------------------------------------------------------------------------------


def test_screen_models_drops_models_that_cannot_read_screens() -> None:
    from tvpilot.llm.config import screen_models  # noqa: PLC0415

    ids = [
        "gemini-3.10-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.9-flash",
        "gemini-2.5-flash-preview-tts",
        "gemini-2.5-flash-native-audio-latest",
        "gemini-3.1-flash-image",
        "gemini-3.1-flash-live-preview",
        "text-embedding-004",
        "imagen-4.0-generate-001",
        "gpt-4o",
        "gpt-4o-realtime-preview",
        "whisper-1",
        "lyria-3.5",
        "nano-banana-pro-preview",
        "gemini-3.5-flash-lite",
        "",
    ]
    assert screen_models(ids) == [
        "gemini-3.5-flash-lite",
        "gemini-3.9-flash",
        "gemini-3.10-flash",
        "gpt-4o",
    ]


def test_model_list_uses_the_key_in_use(client: TestClient, state: WebState) -> None:
    seen: list[ModelSettings] = []

    def listing(value: ModelSettings) -> list[str]:
        seen.append(value)
        return ["vision-1", "vision-2"]

    state.list_models = listing
    assert client.post("/api/settings/model/list", json=body()).json() == {
        "models": ["vision-1", "vision-2"],
        "current": None,
    }
    assert seen[0].api_key == KEY
    client.put("/api/settings/model", json=body(model="vision-2"))
    again = client.post("/api/settings/model/list", json=body(api_key=None)).json()
    assert again["current"] == "vision-2"
    assert seen[1].api_key == KEY  # the key in use, never sent back
    other = client.post("/api/settings/model/list", json=body(base_url="https://x/v1", api_key=""))
    assert other.status_code == 400


def test_model_list_marks_the_model_in_use_for_each_kind(
    client: TestClient, state: WebState
) -> None:
    client.put("/api/settings/model", json=body(model=None, text_model="b", vision_model="a"))
    state.list_models = lambda _: ["a", "b"]
    listing = {"provider": "openai", "base_url": "https://api.openai.com/v1"}
    text = client.post("/api/settings/model/list", json={**listing, "kind": "text"}).json()
    vision = client.post("/api/settings/model/list", json=listing).json()
    assert (text, vision) == (
        {"models": ["a", "b"], "current": "b"},
        {"models": ["a", "b"], "current": "a"},
    )


def test_model_list_errors(client: TestClient, state: WebState) -> None:
    def failing(_: ModelSettings) -> list[str]:
        raise LLMError("the model API rejected the API key (HTTP 401)")

    state.list_models = failing
    response = client.post("/api/settings/model/list", json=body())
    assert response.status_code == 502
    assert "rejected" in response.json()["detail"]
    assert KEY not in response.text


def test_fetch_models_closes_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    from tvpilot.llm import config  # noqa: PLC0415

    closed: list[bool] = []

    class Fake:
        def list_models(self) -> list[str]:
            return ["b-model", "a-model", "some-tts"]

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(config, "build_model", lambda _: Fake())
    assert config.fetch_models(settings()) == ["a-model", "b-model"]
    assert closed == [True]
