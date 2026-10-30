import base64
import json
from typing import Any

import httpx
import pytest

from tvpilot.llm import LLMError, OpenAICompatModel, ScriptedModel, Usage, load_model
from tvpilot.llm.config import DEFAULT_MODEL, GEMINI_BASE_URL

OK_BODY = {
    "choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1200, "completion_tokens": 30},
}


def make_model(*responses: httpx.Response | Exception) -> tuple[OpenAICompatModel, list[Any]]:
    queue = list(responses)
    requests: list[Any] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client = httpx.Client(base_url="https://llm.test/v1/", transport=httpx.MockTransport(handler))
    model = OpenAICompatModel(
        base_url="unused", model="test-model", api_key="k", client=client, sleep=sleeps.append
    )
    model.sleeps = sleeps  # type: ignore[attr-defined]
    return model, requests


def test_sends_text_images_and_schema() -> None:
    model, requests = make_model(httpx.Response(200, json=OK_BODY))
    completion = model.complete(
        "sys", "describe", [b"\xff\xd8jpeg"], json_schema={"type": "object"}, max_tokens=99
    )
    assert completion.text == '{"a": 1}'
    assert completion.usage == Usage(1200, 30)
    body = requests[0]
    assert body["model"] == "test-model"
    assert body["max_tokens"] == 99
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    text, image = body["messages"][1]["content"]
    assert text == {"type": "text", "text": "describe"}
    encoded = base64.b64encode(b"\xff\xd8jpeg").decode()
    assert image["image_url"]["url"] == f"data:image/jpeg;base64,{encoded}"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}


def test_no_schema_means_no_response_format() -> None:
    model, requests = make_model(httpx.Response(200, json=OK_BODY))
    model.complete("sys", "hi")
    assert "response_format" not in requests[0]
    assert len(requests[0]["messages"][1]["content"]) == 1


def test_retries_using_gemini_retry_delay() -> None:
    gemini_429 = [
        {
            "error": {
                "code": 429,
                "message": "Quota exceeded\nmore",
                "details": [
                    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"}
                ],
            }
        }
    ]
    model, requests = make_model(
        httpx.Response(429, json=gemini_429), httpx.Response(200, json=OK_BODY)
    )
    notices: list[tuple[float, str]] = []
    model.on_retry = lambda delay, reason: notices.append((delay, reason))
    model.complete("s", "p")
    assert len(requests) == 2
    assert model.sleeps == [13.0]  # type: ignore[attr-defined]
    assert notices == [(13.0, "HTTP 429: Quota exceeded")]


def test_retry_after_header_wins() -> None:
    model, _ = make_model(
        httpx.Response(503, headers={"Retry-After": "7"}), httpx.Response(200, json=OK_BODY)
    )
    model.complete("s", "p")
    assert model.sleeps == [7.0]  # type: ignore[attr-defined]


def test_exponential_backoff_then_gives_up() -> None:
    model, requests = make_model(*[httpx.Response(500, text="boom")] * 4)
    with pytest.raises(LLMError, match="HTTP 500: boom"):
        model.complete("s", "p")
    assert len(requests) == 4
    assert model.sleeps == [1.0, 2.0, 4.0]  # type: ignore[attr-defined]


def test_long_quota_wait_fails_fast_with_explanation() -> None:
    daily = {"error": {"message": "Daily quota", "details": [{"retryDelay": "68951s"}]}}
    model, requests = make_model(httpx.Response(429, json=daily))
    with pytest.raises(LLMError, match=r"Daily quota \(the provider asks to wait 19.2 hours\)"):
        model.complete("s", "p")
    assert len(requests) == 1


@pytest.mark.parametrize(("seconds", "text"), [(95, "2 minutes"), (40_000, "11.1 hours")])
def test_wait_durations_are_readable(seconds: int, text: str) -> None:
    body = {"error": {"message": "slow down", "details": [{"retryDelay": f"{seconds - 1}s"}]}}
    model, _ = make_model(httpx.Response(429, json=body))
    with pytest.raises(LLMError, match=text):
        model.complete("s", "p")


def test_network_errors_are_retried() -> None:
    model, _ = make_model(httpx.ConnectError("down"), httpx.Response(200, json=OK_BODY))
    assert model.complete("s", "p").text == '{"a": 1}'
    model, _ = make_model(*[httpx.ConnectError("down")] * 4)
    with pytest.raises(LLMError, match="cannot reach the model API"):
        model.complete("s", "p")


@pytest.mark.parametrize("status", [401, 403])
def test_bad_api_key(status: int) -> None:
    model, _ = make_model(httpx.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(LLMError, match="rejected the API key"):
        model.complete("s", "p")


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(400, text="plain failure"), "HTTP 400: plain failure"),
        (httpx.Response(200, text="not json"), "invalid JSON"),
        (httpx.Response(200, json={"nothing": True}), "unexpected response shape"),
        (
            httpx.Response(
                200, json={"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
            ),
            "empty reply \\(finish_reason: length\\)",
        ),
    ],
)
def test_bad_responses(response: httpx.Response, message: str) -> None:
    model, _ = make_model(response)
    with pytest.raises(LLMError, match=message):
        model.complete("s", "p")


def test_load_model_needs_a_key() -> None:
    assert load_model({}) is None


def test_load_model_gemini_defaults() -> None:
    model = load_model({"GEMINI_API_KEY": "g"})
    assert model is not None
    assert model.name == DEFAULT_MODEL
    assert str(model._client.base_url) == GEMINI_BASE_URL + "/"
    assert model._client.headers["Authorization"] == "Bearer g"


def test_load_model_generic_provider_and_override() -> None:
    env = {
        "TVPILOT_LLM_API_KEY": "x",
        "TVPILOT_LLM_BASE_URL": "http://localhost:11434/v1",
        "TVPILOT_LLM_MODEL": "llava",
        "GEMINI_API_KEY": "ignored",
    }
    model = load_model(env)
    assert model is not None
    assert model.name == "llava"
    assert model._client.headers["Authorization"] == "Bearer x"
    assert load_model(env, model="other").name == "other"  # type: ignore[union-attr]


def test_scripted_model_replays_and_records() -> None:
    model = ScriptedModel(["text", {"k": 1}])
    assert model.complete("s", "p1", [b"img"]).text == "text"
    assert json.loads(model.complete("s", "p2", json_schema={}).text) == {"k": 1}
    assert [call.prompt for call in model.calls] == ["p1", "p2"]
    assert model.calls[0].images == (b"img",)
    with pytest.raises(LLMError, match="no replies left"):
        model.complete("s", "p3")


def test_usage_arithmetic() -> None:
    assert (Usage(1, 2) + Usage(10, 20)).total == 33


def listing_model(response: httpx.Response | Exception) -> tuple[OpenAICompatModel, list[Any]]:
    seen: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    client = httpx.Client(base_url="https://llm.test/v1/", transport=httpx.MockTransport(handler))
    return OpenAICompatModel(base_url="unused", model="m", api_key="k", client=client), seen


def test_list_models() -> None:
    listing = {"data": [{"id": "models/gemini-3.5-flash"}, {"id": "gpt-4o"}]}
    model, requests = listing_model(httpx.Response(200, json=listing))
    assert model.list_models() == ["gemini-3.5-flash", "gpt-4o"]
    assert requests[0].method == "GET"
    assert requests[0].url.path == "/v1/models"


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(401, json={}), "rejected the API key"),
        (httpx.Response(500, json={"error": {"message": "down"}}), "HTTP 500: down"),
        (httpx.Response(200, json={"models": []}), "unexpected model list"),
        (httpx.ConnectError("no route"), "cannot reach"),
    ],
)
def test_list_models_errors(response: httpx.Response | Exception, message: str) -> None:
    model, _ = listing_model(response)
    with pytest.raises(LLMError, match=message):
        model.list_models()
