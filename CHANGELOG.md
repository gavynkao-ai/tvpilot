# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Vision agent: screenshot → model → validated structured action → remote keys, with screen
  settling, unchanged-screen detection, turn and token budgets, and one retry on invalid replies.
- `goal` and `assert_screen` spec steps, and the `tvpilot goal` command.
- LLM layer for OpenAI-compatible APIs with Gemini as the default; honors provider retry delays
  and explains quota errors.
- Simulated TV renders its screen (also served at `/sim/screenshot.png`); frame sources for the
  simulator, screenshot URLs, and HDMI capture cards (`tvpilot[capture]`).
- Self-contained HTML reports with per-step screenshots and full agent traces (`--report`).
- `tvpilot screenshot`.
- Roku driver over the External Control Protocol: keys, text input, apps, launch, device info.
- SSDP discovery of Roku devices on the local network (`tvpilot discover`).
- Simulated TV (home grid, nested settings menu, apps) served over ECP, for demos and CI
  (`--device sim`, `tvpilot sim`).
- YAML test specs with `press`, `wait`, `launch`, `type`, and `assert_app` steps, validated with
  step-numbered error messages.
- Deterministic runner and `tvpilot run`, plus `press`, `apps`, and `info` commands.
- Example specs, run end to end against the simulator in the test suite.
- Project scaffold: packaging, CLI entry point (`tvpilot --version`, `tvpilot doctor`), lint, type
  checking, tests, and CI.
