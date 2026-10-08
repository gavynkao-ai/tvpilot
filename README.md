# TVPilot

[![CI](https://github.com/gavynkao/tvpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/gavynkao/tvpilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**An LLM vision agent that turns screen recordings into replayable, self-healing Smart TV UI tests.**

> Status: pre-alpha, under active development.

TV apps are hard to automate: there is no DOM and no selectors, only a remote control and the
picture on the screen. TVPilot drives the TV the way a person does: it looks at the screen, presses
remote keys, and checks the result.

## Planned features

- **Record → test**: record a session on the TV, and an LLM turns it into a readable YAML test spec.
- **Vision agent**: describe a goal ("open Settings > Display") and the agent navigates to it,
  adapting when the UI changes.
- **Mixed specs**: deterministic steps (`press`, `wait`, `launch`) and AI steps (`goal`,
  `assert_screen`) in one file.
- **Trace reports**: every step's screenshot, reasoning, and action in a single HTML file.
- **Built-in TV simulator**: try it without hardware; run end-to-end tests in CI.
- **Bring your own LLM**: any OpenAI-compatible endpoint (OpenAI, Gemini, Ollama, ...) or Anthropic.

The first supported platform is Roku, through the public
[External Control Protocol (ECP)](https://developer.roku.com/docs/developer-program/dev-tools/external-control-api.md).

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
uv run ruff check . && uv run mypy
uv run tvpilot --version
```

## License

[MIT](LICENSE)
