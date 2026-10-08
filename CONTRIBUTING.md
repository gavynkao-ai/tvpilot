# Contributing

Thanks for your interest in TVPilot!

## Setup

```bash
git clone https://github.com/gavynkao-ai/tvpilot
cd tvpilot
uv sync
uv run pre-commit install
```

## Before you open a pull request

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
```

All three run in CI on Linux, macOS, and Windows.

## Guidelines

- **Tests need no hardware and no API key.** Use the simulator (`SimulatedTV`,
  `SimulatorServer`) for the TV and `ScriptedModel` for the LLM.
- **Model output is untrusted input.** Anything a model returns is validated before it reaches
  the TV or a file.
- **Keep the CLI and the web UI in step.** A capability usually belongs in the library first,
  then in both front ends.
- Add an entry to `CHANGELOG.md` under *Unreleased*.

## Reporting bugs

Please include the command you ran, the device (or `sim`), the model, and the HTML report
(`--report report.html`) if the bug happens during a run.
