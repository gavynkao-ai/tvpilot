# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- Spec generation places the measured waits itself, right after the keys that caused loading,
  and keyframes exclude loading animations, so checkpoints describe settled screens.
- Screen-change detection counts changed pixels instead of averaging the difference, so small
  changes such as a play/pause icon are detected.

### Added

- Issue detection: upload a video or image of a known problem (or use the live screen) as a
  pattern; while watching, every screen is compared with the patterns using OpenCV, and a match
  becomes an issue with the screenshot, the matched sample, and the debug log around it, shown
  in a new Issues tab with a browser notification. `tvpilot watch` and `tvpilot patterns` do the
  same from the terminal. Needs `tvpilot[capture]`. The simulator gained a crash screen
  (`crash` in its console) to try it.
- Model settings in the web UI: choose a provider (Gemini, OpenAI, OpenRouter, Ollama, or any
  OpenAI-compatible endpoint), enter the model and API key, and test it with an image. The key
  is never sent back to the page; "Remember on this computer" saves it in the user's config
  folder (outside the project), where the CLI finds it too. Environment variables still win.
- English and Traditional Chinese in the web UI, switched from the top bar; the choice is
  remembered, and the browser's language is used the first time.
- Debug logs from UART (serial), Telnet, and SSH consoles: a Logs tab in the web UI (several
  sessions at once, live view, filter, commands, download), `tvpilot logs`, and `--log` for
  `run`, `goal`, and `serve`. Each step keeps the log lines received while it ran, shown in the
  HTML report and given to the chat assistant; `fail_on_log` patterns in a spec fail the step
  on a match. Sessions reconnect after a reboot or an unplugged cable. Optional extras:
  `tvpilot[serial]`, `tvpilot[ssh]`. The simulator has a console (`--log sim`) for trying it.
- Chat in the web UI: questions about the screen, TV control via proposed goals or keys, failure
  analysis with the screens leading up to the failure, and new or edited specs shown as diffs.
  Every action waits for the user's confirmation.
- Web UI (`tvpilot serve`): live MJPEG view, on-screen and keyboard remote, spec editor and runs,
  agent goals, and recording, with live progress over Server-Sent Events, Stop, and HTML reports.
  Localhost only by default; other hosts require a generated token.
- Runs and agent goals can be stopped between steps and turns.
- A shared frame reader so the live view, recorder, and agent can use one capture device; it
  returns frames captured after each request, so screenshots never predate a key press.
- `tvpilot record`: drive the TV from the keyboard while the screen changes and keys are
  recorded on one timeline, then turned into a spec.
- `tvpilot generate`: write a spec from a recording or a video file (`exact` or `goals` style).
  In `exact` style the model's keys are verified against the recording, with a key-exact
  fallback; waits are kept only where the screen was loading.
- `tvpilot edit`: change a spec from a natural-language instruction, with a diff to confirm.
- Simulated apps can take time to load (1.5s in the CLI), with a loading screen.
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
