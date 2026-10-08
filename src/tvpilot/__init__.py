"""TVPilot: an LLM vision agent for Smart TV UI testing."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("tvpilot")
except PackageNotFoundError:  # pragma: no cover - running from a source tree without install
    __version__ = "0.0.0"

__all__ = ["__version__"]
