# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- The AI reads the debug log along. The chat is told which logs are open and what is new in them
  after every action, and the agent at every turn: lines with watched keywords, lines that look
  like a problem, and the latest few. "Test Netflix and watch the log for crash" sets the
  keywords, runs the test, and reports which ones came and when. The chat can also search the
  logs and write specs with `fail_on_log`. CLI: `--log-keyword` on `run` and `goal`.
- The chat knows and can use TVPilot's other features too: issues, debug logs and consoles,
  camera settings, connection, patterns, triggers, saved specs, recording and feature requests
  (`tvpilot/features.py`). It works on a request in rounds: it sees the results of its actions
  and the new screen, goes on by itself, and says how it ended. Reading needs no confirmation,
  other actions one per message, and deleting, overwriting, connecting and console commands
  one each time.
- Every step that acts on the TV is checked after it ran. `launch` and `press: Home` ask the TV
  which app is open and fail on the wrong one; other keys and `type` compare the screen before
  and after, and no change is shown as "not confirmed". `expect_change: true|false` makes that a
  pass/fail check, and `expect: "The Settings menu is open"` has the vision model check the
  screen after a `press`, `type`, `launch` or `wait`. Shown in the CLI, web UI, report and chat.
- Camera settings (Linux): exposure, gain, white balance, sharpness, 50/60 Hz anti-flicker and
  more, in the web UI (Connection > Camera settings…, with the live picture) and as
  `tvpilot camera show|set|reset`. They are remembered per camera and put back whenever it is
  opened or plugged in again.
- The first time an app is opened (a `launch` step, the chat's "open Tubi", the web UI's app
  button) and a vision model is set, its menus are scanned and remembered before going on, so
  later goals and gotos have the map. An app where no menu was found is remembered as having
  none and is not scanned on every launch; a failed scan does not fail the launch.
  `tvpilot run --no-scan-new-apps` turns it off.
- A scan of an app that is already open starts where it is instead of opening it again, so a
  profile picked first (Netflix's "Who's watching") is kept. When asked to scan an app or build
  its menu database ("掃描", "database"), the chat proposes `scan` after any keys needed first: a
  reply without one is sent back once, and if it still only opens the app, the launch becomes a
  scan. `scan_menus` written as a chat action counts as `scan`, and the chat is told which app is
  open, so "build its database" names the right app.
- App menus. `tvpilot menus scan APP` (chat: "scan Tubi"; spec: `scan_menus`) learns the items
  of an app's menus along the top and the left. `tvpilot menus goto ITEM --app APP` (chat: "go
  to Live Right Now in Tubi"; spec: `goto`) walks there and checks every key on the screen: a
  dropped key is pressed again, a jump is followed, a surprising reading is read twice, and
  after Select the page is checked. Apps that resume a video or a show's page are brought back
  with Back. Goto presses the keys to the item together, then checks where the focus landed
  and walks the rest from there; when the menu no longer matches (apps change their tabs during
  the day), it scans it again once. A menu is read by listing every marked item first, so a box
  showing the current page or a closed icon-only menu is not taken for the focus; when the item
  read does not move with the keys, the focus is brought into the menu first. After Select the
  page counts as opened when the screen changed and the menu no longer has the item focused, or
  most of the screen outside the menu changed. The scan remembers which page of the left menu
  has the top menu (`home`), and goto opens it to reach a top-menu item from another page. A key
  or launch the TV did not answer is sent once more. The goal agent gets the remembered menus as
  a map. Web API: `/api/menus`.
- Several things in one chat message: "open Tubi, play a live channel, and report it if the
  picture freezes for 10 minutes" becomes one proposal of steps (launch, goal, watch), run in
  order after one confirmation. A step that fails does not stop the rest (the watching still
  starts when the agent could not reach its goal); Stop does.
- The agent can open an app its goal names ("... in Tubi") directly, with a `launch` action,
  instead of looking for its tile. Apps the goal does not name are not offered.
- `RokuDevice.playback()` reads the media player (`/query/media-player`): play or pause, and
  whether the stream is live. The simulator answers it too. When the agent reports a goal about
  live video done, TVPilot asks the TV, and sends it back if nothing is playing or the video is
  on demand.
- Attach images and videos to a chat message (📎, paste, or drop). The model sees them (a few
  distinct frames of a video). It can propose watching for one: a pattern made from the file
  that presses keys the moment it appears (for example Play to pause), then saves the screen and
  the log. Patterns have `keys` (web API, `tvpilot patterns add --press KEY`), and issues record
  the keys pressed. Only the keys an agent may press are allowed.
- Loop tests: run a spec several times in a row (`tvpilot run --repeat N [--stop-on-failure]`,
  `repeat` in the web API, or ask the chat, which knows the saved specs). The summary counts the
  rounds passed, and the report shows the first failed round.

- Feature requests and self-growth. The chat can now add a log trigger, or remember the screen
  showing now as a known problem. When nothing it can do does what was asked, it offers to save
  a feature request, listed in the new **Requests** tab (`tvpilot requests`). **Implement with
  AI** asks for a coding agent (Claude Code or Codex) and its API key, which is never saved. The
  agent works on its own git branch, TVPilot runs ruff, mypy, and the tests on its change, and you
  review the diff and merge or discard it.

- Frozen screen detection. While watching, a screen that has not changed for a set number of
  minutes raises one issue with the screenshot and the debug log from just before it stopped
  changing. No model is involved. Set it in the Issues tab (**Report a frozen screen after**),
  with `tvpilot watch --frozen-after MINUTES`, or by asking in the chat, which proposes a new
  `watch` action. The web setting is kept in the data folder.

- A separate text model next to the vision model. The vision model handles everything that sends
  a screenshot. The text model handles `tvpilot edit` and web chat without a screen. Set it in
  *Model settings*, which now has a menu and a **Test** button for each model, or with
  `TVPILOT_LLM_TEXT_MODEL` and `TVPILOT_LLM_VISION_MODEL`. `TVPILOT_LLM_MODEL` and settings
  saved by earlier versions still work and set both.

### Changed

- The agent notices when a screen it saw before comes back (for example Home → For You →
  Back → Home), tells the model what it did there, and asks once more when the model repeats it.
  Small local models no longer go in circles until the step limit.
- The agent may not give up before it has tried a few keys: a `fail` on the first screen that
  does not show the goal yet is sent back once, and a `fail` needs a reason.

### Fixed

- Linux: frames of a USB camera or capture card that were damaged on the way are skipped. They
  used to be shown, and the picture jumped sideways for a moment (seen on a Raspberry Pi 4).
  A camera that stays silent after opening is started again.
- A camera or capture card that drops off USB and comes back is opened again. The live view
  used to freeze until the server was restarted (Windows: MSMF "can't grab frame").
- The chat proposes actions more reliably. A reply that leaves out the action is asked for once
  more. A shorthand action such as `{"launch": "Tubi"}`, which small local models write, is
  understood and validated; an action without a type is asked for again instead of dropped. A spec the model wrote into its reply text instead of the action is still found and
  validated.
- Web UI: two camera scans at the same moment no longer open cameras concurrently, which could
  crash the capture backends on Windows.
- Web UI: a tab in the background gives back its live view and log stream, and takes them again
  when shown. Browsers allow six connections per site, so two open TVPilot tabs used them all and
  the live view stayed blank.
- Web UI: opening a serial port that a log session already has returns that session. A second
  one could never open the port and kept retrying ("access denied" on Windows).
- The agent accepts a reply that has the action but leaves out `observation` and `reasoning`
  (and a screen check without `reason`), as small local models often do. The action and its
  keys are still validated.

- Web UI: scanning for cameras says how many it found and selects the first one, so its
  preview shows (they were only added to the closed list). The live view no longer fails, and
  may no longer crash the server, when a camera scan is loading OpenCV at the same moment.

- Terminal mode answers at once: typed characters show immediately (dimmed until the console's
  echo replaces them; not after a password prompt), and keys go over one WebSocket instead of
  a request each (requests remain the fallback). New dependency: `websockets`.
- Terminal mode keeps up with typing: the Logs tab draws the console's output once per frame
  and redraws its toolbar only when the connection's status changes (it did on every echoed
  key), and keys typed while one is being sent go out together in the next request.
- Finding Rokus on the network (`tvpilot discover`, the web UI's *Find*) searches on every
  network interface: on a computer that is also on a VPN, the search went out only through the
  VPN and found nothing.
- Logs tab: after a reload it shows the newest log session (such as a UART connected by hand)
  instead of the simulator's console, and a connected console that has sent nothing yet says
  so, instead of looking broken.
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

- Logs tab: the serial *Port* is a list of the ports found on this computer (*Scan* looks
  again); *Other* still lets you type a port that is not listed.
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

- The Logs tab works like a terminal (Tera Term style), in terminal mode by default:
  - **Terminal mode**: every key goes to the console as typed (Ctrl+C, Tab completion, arrow
    keys for the console's history, Home/End/Delete, F1-F4, Alt+key, paste). The line the
    console has not ended yet (a prompt, the echo of what you type) shows as it changes, and
    Enter sends CR, LF, or CR+LF (per session).
  - Lines are drawn the way a terminal draws them: colors (16, 256, and true color SGR),
    carriage returns that overwrite, backspaces, tabs, and erase/cursor sequences.
  - **Serial ports**: data bits, parity, stop bits, and flow control (also in source strings:
    `serial:COM7?baud=115200&bits=8&parity=N&stop=1&flow=rtscts`), changed while connected;
    send a break; set DTR and RTS; see CTS, DSR, CD, and RI.
  - **Find** with next/previous and a match count, **highlight** rules (text or `/regex/`, a
    color each, kept in the browser), **save to file** at any time (a new file every 100 MB,
    into the data folder's `logs/` or `--log-dir`), and a **hex view** of the bytes received.
    CLI: `tvpilot logs --hex`.
- Log triggers: while watching, a debug log line matching a trigger (a regular expression, any
  case) raises an issue at once with the screen at that moment and the log around it, so a
  crash seen only in the UART log gets its screenshot. Watching works with triggers alone. Web:
  the Issues tab's *Log triggers*; CLI: `tvpilot triggers list|add|remove`, used by
  `tvpilot watch --log ...`.
- Reports line the log up with the screen: steps and agent turns carry wall-clock times, the
  log lines that arrived before each of the agent's screenshots appear just above it, and every
  line and screen shows its time since the step began (`+1.25s`).
- Saved console commands: buttons above the Logs tab's command line send a saved command (one
  or more lines, sent in order) to the console shown; "+ Save command" keeps what you typed.
  They live in `commands.json` in the user data folder. CLI: `tvpilot commands list|add|remove`
  and `tvpilot logs --run NAME`.
- Web UI: a **Connection** dialog (the device name in the top bar) to connect to a Roku by IP
  address, or find one on the network, and to pick the screen from the cameras on this computer,
  each shown with a preview so a capture card is easy to tell from a laptop's camera. TV and
  screen can be switched while the server runs (not during a run, a recording, or watching).
- `tvpilot cameras` lists the capture devices for `--screen`; `--save DIR` keeps a picture
  from each.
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
