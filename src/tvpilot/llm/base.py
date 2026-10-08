"""The interface every LLM provider implements."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol


class LLMError(Exception):
    """The model could not be reached or returned an unusable response."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage


class VisionModel(Protocol):
    """A chat model that accepts images and can be asked for JSON output."""

    @property
    def name(self) -> str: ...

    def complete(
        self,
        system: str,
        prompt: str,
        images: Sequence[bytes] = (),
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 2048,
    ) -> Completion:
        """Send one user turn (text plus JPEG images) and return the reply."""
        ...


RetryCallback = Callable[[float, str], None]
"""Called with (seconds to wait, reason) before the client retries a request."""


class ManagedModel(VisionModel, Protocol):
    """A model owned by the app: it reports retries and must be closed after use."""

    on_retry: RetryCallback | None

    def close(self) -> None: ...
