"""A model that replays canned replies: for tests and offline demos."""

import json
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from tvpilot.llm.base import Completion, LLMError, RetryCallback, Usage


@dataclass(frozen=True)
class ModelCall:
    system: str
    prompt: str
    images: tuple[bytes, ...]
    json_schema: dict[str, Any] | None


class ScriptedModel:
    """Returns the given replies in order; dicts are serialized as JSON."""

    def __init__(
        self, replies: Iterable[str | dict[str, Any]], *, usage: Usage = Usage(100, 20)
    ) -> None:
        self._replies = deque(replies)
        self._usage = usage
        self.calls: list[ModelCall] = []
        self.on_retry: RetryCallback | None = None
        self.closed = False

    @property
    def name(self) -> str:
        return "scripted"

    def close(self) -> None:
        self.closed = True

    def complete(
        self,
        system: str,
        prompt: str,
        images: Sequence[bytes] = (),
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = 2048,
    ) -> Completion:
        self.calls.append(ModelCall(system, prompt, tuple(images), json_schema))
        if not self._replies:
            raise LLMError("scripted model has no replies left")
        reply = self._replies.popleft()
        return Completion(reply if isinstance(reply, str) else json.dumps(reply), self._usage)
