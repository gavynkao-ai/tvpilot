"""Writing test specs from recordings."""

from tvpilot.generate.from_keys import key_sequence, spec_from_events
from tvpilot.generate.llm import Generated, GenerationError, Style, edit_spec, generate_spec

__all__ = [
    "Generated",
    "GenerationError",
    "Style",
    "edit_spec",
    "generate_spec",
    "key_sequence",
    "spec_from_events",
]
