"""Pull a JSON object out of a model reply."""

import re

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def extract_json_object(text: str) -> str:
    """Return the outermost ``{...}`` in a reply, ignoring Markdown fences and surrounding prose.

    Raises:
        ValueError: if the reply contains no JSON object.
    """
    cleaned = _FENCE.sub("", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end < start:
        raise ValueError("reply contains no JSON object")
    return cleaned[start : end + 1]
