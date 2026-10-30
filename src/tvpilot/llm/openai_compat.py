"""Any provider that speaks the OpenAI Chat Completions API: Gemini, OpenAI, Ollama, OpenRouter."""

import base64
import re
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx

from tvpilot.llm.base import Completion, LLMError, RetryCallback, Usage

RETRY_STATUSES = {429, 500, 502, 503, 504}
AUTH_STATUSES = {401, 403}
MAX_RETRY_DELAY = 90.0  # seconds; longer waits (e.g. a daily quota) fail instead
_RETRY_DELAY = re.compile(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"')


class OpenAICompatModel:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = 60.0,
        max_retries: int = 3,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        on_retry: RetryCallback | None = None,
    ) -> None:
        self.model = model
        self.max_retries = max_retries
        self.on_retry = on_retry
        self._sleep = sleep
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    @property
    def name(self) -> str:
        return self.model

    def close(self) -> None:
        self._client.close()

    def complete(
        self,
        system: str,
        prompt: str,
        images: Sequence[bytes] = (),
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 2048,
    ) -> Completion:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for image in images:
            url = "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": url}})
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "max_tokens": max_tokens,
        }
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "schema": json_schema},
            }

        data = self._post(body)
        try:
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
            usage = data.get("usage") or {}
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError(f"unexpected response shape from {self.model}") from e
        if not text.strip():
            reason = choice.get("finish_reason", "unknown")
            raise LLMError(f"{self.model} returned an empty reply (finish_reason: {reason})")
        return Completion(
            text,
            Usage(int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))),
        )

    def list_models(self) -> list[str]:
        """The model ids the provider offers (``GET /models``), without any ``models/`` prefix."""
        try:
            response = self._client.get("models")
        except httpx.HTTPError as e:
            raise LLMError(f"cannot reach the model API: {e}") from e
        if response.status_code in AUTH_STATUSES:
            raise LLMError(f"the model API rejected the API key (HTTP {response.status_code})")
        if response.is_error:
            raise LLMError(f"HTTP {response.status_code}: {_error_message(response)}")
        try:
            entries = response.json()["data"]
            return [str(entry["id"]).removeprefix("models/") for entry in entries]
        except (ValueError, KeyError, TypeError) as e:
            raise LLMError("the model API returned an unexpected model list") from e

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(self.max_retries + 1):
            last_attempt = attempt == self.max_retries
            try:
                response = self._client.post("chat/completions", json=body)
            except httpx.HTTPError as e:
                if last_attempt:
                    raise LLMError(f"cannot reach the model API: {e}") from e
                self._wait(2**attempt, f"network error: {e}")
                continue

            if response.status_code in RETRY_STATUSES:
                delay = _retry_delay(response, attempt)
                message = f"HTTP {response.status_code}: {_error_message(response)}"
                if delay > MAX_RETRY_DELAY:
                    raise LLMError(f"{message} (the provider asks to wait {_duration(delay)})")
                if not last_attempt:
                    self._wait(delay, message)
                    continue
            if response.status_code in AUTH_STATUSES:
                raise LLMError(f"the model API rejected the API key (HTTP {response.status_code})")
            if response.is_error:
                raise LLMError(f"HTTP {response.status_code}: {_error_message(response)}")
            try:
                result: dict[str, Any] = response.json()
            except ValueError as e:
                raise LLMError("model API returned invalid JSON") from e
            return result
        raise AssertionError("unreachable")  # pragma: no cover

    def _wait(self, delay: float, reason: str) -> None:
        if self.on_retry:
            self.on_retry(delay, reason)
        self._sleep(delay)


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retrying: Retry-After, then Google's RetryInfo, then backoff."""
    header = response.headers.get("retry-after", "")
    try:
        return float(header)
    except ValueError:
        pass
    match = _RETRY_DELAY.search(response.text)
    if match:
        return float(match.group(1)) + 1  # a little margin past the quota window
    return float(2**attempt)


MINUTE, HOUR = 60, 3600


def _duration(seconds: float) -> str:
    if seconds >= HOUR:
        return f"{seconds / HOUR:.1f} hours"
    if seconds >= MINUTE:
        return f"{seconds / MINUTE:.0f} minutes"
    return f"{seconds:.0f} seconds"


def _error_message(response: httpx.Response) -> str:
    """The provider's error message (first line), without the JSON wrapper."""
    try:
        data: Any = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(data, list) and data:  # Gemini wraps errors in a list
        data = data[0]
    error = data.get("error") if isinstance(data, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if isinstance(message, str):
        return message.strip().splitlines()[0][:300]
    return response.text[:200]
