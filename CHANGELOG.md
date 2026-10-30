# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed

- Capture cards on Windows: the `capture` extra installs the full `opencv-python` there (the
  headless build's Media Foundation backend cannot open cameras), Media Foundation's slow
  hardware transforms are turned off (opening went from ~27 s to ~1 s), and TVPilot tries Media
  Foundation first, then DirectShow, passing over a backend that shows only black.
- Smoother live view: about 28 frames a second with a capture card instead of 4. A steady reader
  no longer drops every other frame, each new frame is sent once (JPEG quality 60, encoded with
  OpenCV when it is loaded), and short waits that Windows stretches to a 15.6 ms timer tick are
  skipped. `/api/status` reports the screen's frame rate.
- Roku requests wait up to 10 s: some TVs answer a Home keypress only after about 5 s.
- Fixes from testing on a TCL Roku TV:
  - A Roku TV that briefly refuses connections (it does while reloading its home screen) is
    tried again for up to about 8 s. A keypress whose answer timed out is not sent again,
    since the TV may have acted on it.
  - The home screen counts as the home screen on newer Roku OS, which reports it as the
    "Roku Dynamic Menu" channel (`type="home"`).
  - After a keypress, screen checks wait up to 1.2 s for the TV to start redrawing. Two frames
    of the old screen no longer count as settled, which could show the agent the screen from
    before its keys and make it press them again.
  - A screen counts as settled only after it stops changing for a moment (0.6 s for the
    agent, 0.8 s for specs) and is not black, because a real TV draws a page in bursts. The
    agent waits at most 3 s instead of 5 s, which is what each turn costs while video plays.
  - When the model asks for more than 5 keys in one turn, the agent presses the first 5
    instead of failing the goal.
- Specs written by a model (chat, generation) are valid far more often: the JSON schema offers
  one form per step type, so schema-constrained models such as Gemini no longer fill in fields
  of other step types or put two actions in one step. When the chat drops an invalid proposal,
  it says why.
- Models are told that Play toggles between playing and paused; a chat-written playback test
  used to press Play right after starting a video and then expect it to be playing.
- When keys did not change the screen, the agent is told which keys they were and that pressing
  them again will not help. Flash-Lite used to press Up four times at the top of a menu.
- The chat writes checkpoints that hold on every run (the state, such as "a movie is paused",
  rather than a title or a playback time that changes between runs).

### Changed

- Steps that send keys (`press`, `launch`, `type`) end once the screen has reacted and settled
  (at most 4 s), when a screen is available. The next step no longer sends keys while a page
  is still loading, and report screenshots show the result instead of the screen before it.
- `assert_app` keeps checking for up to `timeout` seconds (default 5), since a TV reports the
  new app a moment after the key, and `assert_app: home` expects the home screen.
- Spec generation places the measured waits itself, right after the keys that caused loading,
  and keyframes exclude loading animations, so checkpoints describe settled screens.
- Screen-change detection counts changed pixels instead of averaging the difference, so small
  changes such as a play/pause icon are detected.

### Added

- `assert_playing: true|false` checks whether video is playing, paused, or frozen by watching
  the screen for motion for `seconds` (default 3). It needs a screen but no model, so it costs
  no tokens, and it catches what one screenshot cannot (a paused player looks like a playing
  one). On a TCL Roku TV it told playing, paused, and resumed video apart every time.
- The chat can open an app directly ("open YouTube" proposes a launch), instead of having the
  agent find the app's tile on screen.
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
  The model is chosen from a menu of the provider's models (`GET /models`), leaving out models
  that cannot read screenshots (speech, image or music generation, embeddings, real-time
  audio); "Other" takes any name.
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
