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

## Quick start

No TV needed: TVPilot ships with a simulated TV that speaks the same protocol as a real Roku.

```bash
uv sync
uv run tvpilot run examples/specs/picture_mode.yaml --device sim
```

```
Set picture mode to Vivid
PASS   1. press Home  (0.00s)
PASS   2. Move focus to the Settings tile  (0.00s)
...
10/10 steps passed in 0.02s
```

With a real Roku on your network (enable *Settings > System > Advanced system settings >
Control by mobile apps*):

```bash
uv run tvpilot discover                       # find devices
uv run tvpilot apps --device 192.168.1.20     # list installed apps
uv run tvpilot run my_test.yaml --device 192.168.1.20
```

Set `TVPILOT_DEVICE` to skip `--device`.

## Test specs

A spec is a YAML file with a name and a list of steps. Each step has one action:

```yaml
name: Launch an app and return home
steps:
  - launch: tubeview          # app ID or name; partial names work if unique
  - wait: 0.5                 # seconds
  - assert_app: TubeView      # fails if another app (or the home screen) is in front
  - press: Down
    repeat: 3                 # optional: repeat with `interval` seconds between presses
    name: Scroll the list     # optional: label shown in output
  - type: hello world         # on-screen keyboard text
  - press: Back
```

Invalid specs fail fast with step-numbered errors:

```
error: my_test.yaml: invalid spec
  - step 1 (press): Value error, unknown remote key 'Hom'; did you mean 'Home'?
  - step 4 (repeat): Input should be greater than or equal to 1
```

## Commands

| Command | Description |
|---|---|
| `tvpilot run SPEC -d DEVICE` | Run a test spec; exit code 1 if a step fails, 2 if the spec is invalid |
| `tvpilot press KEY... -d DEVICE` | Press remote keys |
| `tvpilot apps -d DEVICE` | List installed apps |
| `tvpilot info -d DEVICE` | Show device information |
| `tvpilot discover` | Find Roku devices with SSDP |
| `tvpilot sim [--port 8060]` | Run the simulated TV as a standalone server |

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
