# TVPilot

[![CI](https://github.com/gavynkao-ai/tvpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/gavynkao-ai/tvpilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**An LLM vision agent that turns screen recordings into replayable, self-healing Smart TV UI tests.**

> Status: pre-alpha, under active development.

TV apps are hard to automate: there is no DOM and no selectors, only a remote control and the
picture on the screen. TVPilot drives the TV the way a person does: it looks at the screen, presses
remote keys, and checks the result.

![Demo: given the goal "Open Settings > Display > Resolution and select 4K", the agent navigates the TV turn by turn while each step streams into the activity feed](docs/images/demo.gif)

*A live run with Gemini on the built-in simulator: the agent is given a goal and finds its own way
there. The long pause on one turn is the free-tier API rate limit.*

## How it works

```mermaid
flowchart LR
    subgraph Inputs
        R["Recording<br/>(keys + screen changes)"]
        V["Video of the screen"]
        Y["YAML spec"]
        C["Chat"]
    end
    subgraph TVPilot
        G["Spec generator<br/>(LLM, keys verified)"]
        RN["Runner<br/>press · wait · launch · assert"]
        A["Vision agent<br/>look → decide → press"]
    end
    subgraph TV
        D["Roku (ECP) or simulator"]
        S["Screen<br/>(capture card / simulator)"]
    end
    R --> G
    V --> G
    G --> Y
    C --> Y
    C --> A
    Y --> RN
    RN -- goal / assert_screen --> A
    RN -- keys --> D
    A -- keys --> D
    S -- frames --> A
    S -- frames --> RN
    RN --> Rep["HTML report<br/>with every screenshot"]
```

- **Deterministic where possible, AI where needed.** Known paths are plain key presses; the
  vision agent handles the parts that need looking at the screen, and `assert_screen` checks the
  result.
- **The model never acts unchecked.** Agent actions are a fixed JSON schema validated before any
  key is sent; generated specs must parse and, when recorded keys exist, reproduce them exactly.
- **Everything is testable without hardware.** The simulator speaks the same ECP protocol as a
  Roku and renders its own screen, so the whole pipeline runs in CI with a scripted model.

## Features

- **Vision agent**: describe a goal ("open Settings > Display > Picture mode") and the agent
  navigates there by looking at the screen, adapting when the UI is not what it expected.
- **Mixed specs**: deterministic steps (`press`, `wait`, `launch`) and AI steps (`goal`,
  `assert_screen`) in one YAML file.
- **Trace reports**: every step's screenshot, and every agent turn's screenshot, observation,
  reasoning, and action, in a single HTML file.
- **Built-in TV simulator**: try everything without hardware; run end-to-end tests in CI.
- **Bring your own LLM**: Gemini by default, or any OpenAI-compatible endpoint (OpenAI, Ollama,
  OpenRouter, ...).
- **Record → test**: operate the TV from your keyboard while TVPilot records the screen and the
  keys; the model turns the session into a spec with named steps and screen checkpoints, and the
  replayed keys are verified to match the recording exactly. Videos of the screen work too.
- **Edit in words**: `tvpilot edit spec.yaml "check that Movie is selected at the end"`.
- **Web UI**: live picture, a remote (on screen or your keyboard), and runs, goals, and
  recordings with live progress, in one page: `tvpilot serve`.
- **Chat**: ask about the screen, have it operate the TV, explain why a run failed, or write and
  edit specs. It proposes one action at a time, and nothing happens until you confirm.
- **Debug logs**: follow UART (serial), Telnet, and SSH consoles in the web UI or the terminal;
  every run keeps each step's log lines, and specs can fail on patterns such as kernel panics.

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

## Vision agent

Put a [Gemini API key](https://aistudio.google.com/apikey) in `.env` (see `.env.example`):

```bash
echo "GEMINI_API_KEY=..." > .env
uv run tvpilot goal "Start playing music in the MusicBox app" --device sim
```

```
Goal: Start playing music in the MusicBox app
          · turn 1: press Right, Right, Select (3.1s)  Home screen with five app tiles...
          · turn 2: press Play (2.4s)  Inside the MusicBox app; it shows 'Paused'...
          · turn 3: done (2.2s)  The screen shows 'MusicBox' with a play icon and 'Playing'.
PASS   1. goal: Start playing music in the MusicBox app
```

Each turn, the agent waits for the screen to settle, sends a screenshot to the model, and gets
back a structured action (`press` up to 5 keys, `wait`, `done`, or `fail`), validated before
anything is pressed. It stops when the model reports the goal is visible, when the screen stops
responding, or when a turn or token budget runs out. Power and input-switching keys are not
available to the agent.

AI steps need to see the screen. With `--device sim` that is automatic; with a real TV pass
`--screen 0` for an HDMI capture card (`pip install 'tvpilot[capture]'`) or `--screen URL` for
any HTTP endpoint that returns a screenshot.

> **Capture cards on Windows with WSL:** WSL cannot see USB video devices, so run TVPilot on
> Windows itself. From the project folder, `uv tool install --editable ".[capture,serial,ssh]"`
> installs a `tvpilot` command on Windows that runs the same code. TVPilot opens the card with
> Media Foundation (fast, about 30 fps at 1080p with common USB HDMI sticks) and falls back to
> DirectShow; if the picture stays black, check that the HDMI source is on and not HDCP-protected.

> **A camera pointed at the TV (Linux, Raspberry Pi):** if small text is hard to read, open
> **Connection > Camera settings…** in the web UI, or use `tvpilot camera show` and
> `tvpilot camera set sharpness=200`. The settings are remembered for that camera.

Add `--report report.html` to `run` or `goal` for a self-contained HTML report with the agent's
full trace.

Other providers: set `TVPILOT_LLM_API_KEY`, `TVPILOT_LLM_BASE_URL`, and `TVPILOT_LLM_MODEL`.
`--model` overrides the model for one run.

TVPilot can use two models from the same provider. The **vision model** handles everything that
sends a screenshot: goals, screen checks, chat while a screen is connected, and specs written from
recordings. The **text model** handles text-only work: `tvpilot edit` and chat without a screen.
A text model can be cheaper or faster since it never has to read images. Set them with
`TVPILOT_LLM_VISION_MODEL` and `TVPILOT_LLM_TEXT_MODEL`. `TVPILOT_LLM_MODEL` fills whichever is
not set, and with only one model set, it does both jobs.

Or set it up in the web UI: **Model** in the top bar lets you pick a provider (Gemini, OpenAI,
OpenRouter, Ollama, or another OpenAI-compatible endpoint), choose the text and vision models
and enter the key. **Test** checks each model: the text model with a short prompt, and the vision
model with a small image. The key never goes back to the browser. **Remember on this
computer** saves it to `~/.config/tvpilot/config.json` (`%APPDATA%\tvpilot` on Windows), outside
your project, and the CLI uses it too. Environment variables and `.env` take precedence.

> Free-tier Gemini keys have low per-minute and per-day request limits. TVPilot waits and retries
> when the provider asks it to; if the provider asks for a long wait (a daily quota), the step fails
> with that message instead.

## App menus

A small vision model is poor at planning a route through an app, but good at one narrow
question: which menu item has the focus. TVPilot uses that to learn an app's menus once and then
walk to any item with every key checked:

```bash
uv run tvpilot menus scan Tubi -d 192.168.1.20 --screen 0     # learn the menus
uv run tvpilot menus goto "Live Right Now" --app Tubi -d 192.168.1.20 --screen 0
uv run tvpilot menus list
```

A **scan** opens the app, leaves a page without menus (a resumed video, a show's page) with
Back, finds the menu along the top (Up) and the one along the left, and walks each from its
first item to its last, remembering the names in order (`menus/` in the data folder). It
remembers names, not key paths: apps come back where they were left, so the walk starts from
wherever the focus is.

The first time TVPilot opens an app (a `launch` step, "open Tubi" in the chat, the app button in
the web UI), it scans the app's menus before going on, when a vision model is set. An app with no
menus (YouTube's sign-in screen) is remembered as having none, so it is not scanned on every
launch; scan it again by hand once it has menus. `tvpilot run --no-scan-new-apps` turns this off.

**Goto** finds the focus, presses the keys to the item together (it knows how far it is), and
reads the focused item:

- the item it should have reached: verified;
- the same item as before: the keys were dropped, so they are pressed again; a second miss
  means the item is not where it was;
- another remembered item: some keys were dropped or counted twice; the rest of the way is
  walked from there;
- an unexpected answer is read a second time before it is acted on.

When the menu no longer matches the remembered one (apps change their tabs during the day),
goto scans it again once. A scan also remembers which page of the left menu has the top menu
(Tubi: Home), and goto opens that page first to reach a top-menu item from elsewhere.

After Select it checks that the item's page opened: the screen changed and the menu no longer
has the item focused, or most of the screen outside the menu changed (a page that marks its own
tab keeps the tab boxed). It looks again while the page loads. Each step is in the report with
what was read and verified. A scan checks every key the same way.

In a menu only that strip of the screen is read, and the model first lists every item that
looks different and how, then picks the focus: menus also box the page you are on, and show
only icons while closed. On 40 camera pictures of Tubi's menus this read all 40 right, against
34 when asked for the focused item straight away. When the item read does not move with the
keys, it was only the page's mark and the focus was elsewhere (on a show below): the focus is
brought into the menu first.

Known limits: pages with a second list of their own (Tubi's Categories, with its genre list next
to the main menu) still confuse it, and an item at the very edge of a camera picture can be
missed (Tubi's Search tab). An app that is not remembered yet is scanned
the first time goto needs it.

In a spec: `scan_menus: Tubi`, and `goto: Live Right Now` with optional `app:` and
`select: false`. In the web chat: "go to Live Right Now in Tubi". The goal agent also gets the
remembered menus of the app its goal names, as a map.

## Web UI

```bash
uv run tvpilot serve --device sim --specs examples/specs
```

Opens `http://localhost:8000` with:

- **Live screen** (MJPEG) and a **remote**: click the buttons, or focus the screen and use the
  arrow keys, Enter, Backspace, `H`, and Space.
- **Run**: pick a spec from `--specs`, edit it in place, run it, and watch each step pass or fail.
- **Goal**: give the agent a goal and watch every turn, with its screenshot and reasoning.
- **Record**: record a session with the remote, then get the generated spec, saved next to your
  other specs and ready to open in the editor.
- **Chat** with the assistant (below).
- **Logs**: debug consoles over UART, Telnet, or SSH (see [Debug logs](#debug-logs)).
- **Issues**: watch the TV for known problems and keep the evidence (see
  [Issue detection](#issue-detection)).
- **English or 中文**: switch the page language from the top bar.
- **Stop** any run or goal; it stops at the next step or agent turn.
- An HTML **report** for every run.

**Everything is set up in the web UI — no config files needed.** On first start it opens
*Model settings*: pick a provider, paste your API key, click **Test**, and check *Remember on
this computer* — the key is saved in your user folder, never shown again. The *Connection*
dialog switches the TV at any time (search the network for Rokus, or use the built-in
simulator). A `.env` file and `TVPILOT_DEVICE` remain available for deploying several test
machines unattended, but nobody has to touch them.

### Chat

The assistant sees the TV screen, the spec in the editor, and the last run: every step's result,
the agent's turns, and the screens leading up to a failure. It can:

- **answer** questions about the screen,
- **operate the TV**: it proposes a goal (or a few keys), and you click *Run goal*,
- **explain a failure** and propose a fixed spec, shown as a diff you *Apply to editor*,
- **write a new spec** from a description.

Proposals are validated before you see them: specs must parse, and power or input-switching keys
are never offered. It replies in the language you write in.

![Asking the assistant why a run failed: it spots that Play was pressed while the app was still loading and proposes a longer wait, shown as a one-line diff](docs/images/chat.png)

*"Why did the last run fail?" The assistant compares the screens before the failure, sees that
Play was pressed while the app was still loading, and proposes a longer wait.*

![The TVPilot web UI after a goal run: live screen, remote, and each agent turn with its screenshot and reasoning](docs/images/web-ui.png)

It listens on `127.0.0.1` only. With `--host 0.0.0.0` it prints a URL containing a random token,
and every request without that token is rejected: whoever can open the page can drive the TV.

## Record → test

```bash
uv run tvpilot record --device sim --output recordings/picture-mode
```

Arrow keys, Enter, Backspace, `h` (Home), Space (Play), and `t` (type text) go to the TV; `q`
finishes. TVPilot stores every screen change and every key on one timeline, then writes
`recordings/picture-mode/spec.yaml`:

```yaml
name: Change Picture Mode to Movie and Start MusicBox
steps:
- press: Down
- press: Right
- assert_screen: Home screen with Settings focused
- press: Select
...
- press: Select
- wait: 2.5
- assert_screen: MusicBox app open in Paused state
```

[`examples/specs/recorded_session.yaml`](examples/specs/recorded_session.yaml) is a complete
spec generated this way; replaying it passes 23/23 steps.

How it works:

- **Keys are kept exact.** The model names the steps and adds `assert_screen` checkpoints, but
  its spec is rejected unless its `press`/`type` steps send exactly the recorded keys. After two
  rejections, TVPilot falls back to the recorded keys without checkpoints, and says so.
- **Only real loading becomes a wait.** A pause is kept only if the screen was still changing
  during it (an app loading), and is sized to cover that; pauses where you were just looking at
  the screen are dropped.
- **Keyframes, not every frame.** Only screen changes are stored, and frames that were
  mid-animation are dropped before the model sees them.

Other ways in:

```bash
tvpilot generate recordings/picture-mode -o spec.yaml        # regenerate, e.g. --style goals
tvpilot generate phone-video.mp4 -o spec.yaml               # a video: written as vision goals
tvpilot record -d 192.168.1.20 --screen 0 -o rec            # real TV + HDMI capture card
tvpilot edit spec.yaml "wait for the app to load before checking"
```

Without an API key (or with `--no-ai`), `record` writes the key-exact spec without checkpoints.

## Debug logs

Follow the TV's debug consoles while you test. Serial ports need `pip install 'tvpilot[serial]'`
and SSH needs `pip install 'tvpilot[ssh]'`; Telnet needs nothing extra.

| Source | Example |
|---|---|
| Serial (UART) | `serial:/dev/ttyUSB0`, `serial:COM3?baud=921600` (default 115200) |
| Telnet | `telnet://192.168.1.20` (port 23), `telnet://192.168.1.20:8085` |
| SSH shell | `ssh://root@192.168.1.20` |
| SSH command | `ssh://root@192.168.1.20?cmd=logcat` (or `dmesg -w`, `tail -f ...`) |
| Simulator | `sim`, with `--device sim` |

SSH logs in with your keys and agent, or with a password from `TVPILOT_SSH_PASSWORD` (or
`--ask-password`). Host keys are checked against `~/.ssh/known_hosts`; add `?hostkey=accept` to
trust a new device.

```bash
uv run tvpilot logs --ports                                  # list serial ports
uv run tvpilot logs serial:/dev/ttyUSB0 -o uart.log          # follow until Ctrl+C
uv run tvpilot logs serial:COM3 ssh://root@dut?cmd=logcat --grep "panic|ANR"
uv run tvpilot serve -d 192.168.1.20 --log serial:/dev/ttyUSB0 --log-dir logs
uv run tvpilot run spec.yaml -d 192.168.1.20 --log serial:/dev/ttyUSB0 -r report.html
```

In the web UI, the **Logs** tab connects any number of sessions (or starts with the ones given
by `--log`): a live view with timestamps, a filter (text or `/regex/`), errors and warnings
highlighted, a command line with history, Clear, and Download. Sessions reconnect on their own
when the TV reboots or a cable is unplugged.

During a run, every step keeps the log lines that arrived while it ran. They appear in the
HTML report, and the chat assistant reads them when you ask why a run failed. To fail a step on
a log line, list regular expressions in the spec:

```yaml
name: Play without crashing
fail_on_log: ["Kernel panic", "Fatal signal", "ANR in"]
steps:
  - launch: MusicBox
  - press: Play
```

Try it without hardware: `tvpilot serve -d sim` opens the simulator's console, which prints
every key and app launch; type `crash` in it to see a failing log check.

## Issue detection

Teach TVPilot what a problem looks like, then let it watch the TV: whenever a similar screen
appears, it saves an issue with the screenshot, the sample it matched, and the debug log from
30 seconds before to 5 seconds after, and notifies you in the browser. Needs OpenCV:
`pip install 'tvpilot[capture]'`.

1. **Add a pattern** in the **Issues** tab: upload a video or an image of the problem (a crash
   screen, corrupted video, a black screen), or click **Use current screen** while it is showing.
   From a video, TVPilot keeps the visibly different frames; remove any that show a normal
   screen.
2. **Start watching.** Each check compares the screen with every pattern (OpenCV: normalized
   correlation of a small grayscale thumbnail, plus a color histogram) and shows the scores live.
3. **Issues** appear with a notification. Open one to compare the screen with the sample and
   read the log; close or delete it when handled.

A pattern must match on two checks in a row (adjustable), and a problem that stays on screen is
one issue; the same pattern raises again only after the screen recovered and a minute passed.
Lower a pattern's threshold (default 0.90) if it misses the problem, raise it if it fires on
normal screens. Samples taken from the same video source (capture card or screenshots) match
best; a phone video of the TV works only roughly.

### Frozen screens

TVPilot can also report a screen that stops changing: a hung player, a frozen picture, or a
menu that no longer responds. In the **Issues** tab, set **Report a frozen screen after** N
minutes and start watching (no pattern is needed). Or ask in the chat ("report it if the screen
does not change for 30 minutes") and confirm the proposal. When the screen has not changed for
that long, TVPilot saves one issue with the screenshot and the debug log from just before it
stopped changing. It reports again only after the screen has changed. This uses no model: each
check compares the screen with the one from when it last changed. A still screen seen through a
camera scores about 0.9998, and playing video about 0.94; anything below 0.99 counts as a change.

```bash
uv run tvpilot patterns add crash.mp4 --name "Decoder crash"
uv run tvpilot patterns list
uv run tvpilot watch -d 192.168.1.20 --screen 0 --log serial:/dev/ttyUSB0
uv run tvpilot watch -d 192.168.1.20 --screen 0 --log COM5 --frozen-after 30   # frozen screens
uv run tvpilot serve -d 192.168.1.20 --screen 0 --watch     # start watching with the web UI
```

Patterns and issues are kept in your user data folder (`~/.local/share/tvpilot`,
`%LOCALAPPDATA%\tvpilot` on Windows; `--data-dir` or `TVPILOT_DATA_DIR` to change it), not in
your project. To try it on the simulator: run `tvpilot serve -d sim`, type `crash` in the Logs
tab, add the crash screen with **Use current screen**, press Home, start watching, and type
`crash` again.

## Doing it all from the chat

The chat is the simplest way to use TVPilot: say what you want, check the proposal, and
confirm it. The assistant then looks at the results and the screen and goes on until your request
is done, or says why it could not. Looking something up needs no confirmation. Anything else waits
for your first OK, and the next steps of the same request then run by themselves, except for
deleting, overwriting, changing the connection, and console commands: those ask every time. It can:

- **operate the TV**: open an app, press keys, or let the agent reach a goal;
- **write or fix a spec**, and **run it, once or in a loop** ("run picture_mode.yaml 50 times,
  stop at the first failure");
- **test and read the log along**: "test Netflix and watch the log for crash and error". Open a
  log first (Logs tab, or ask the chat to). The assistant, and the agent at every turn, see the
  new lines with your keywords, and the answer says which came during which step;
- **watch the log**: "report it when the log shows a kernel panic" adds a log trigger;
- **watch for a screen**: attach an image or a video (📎, paste, or drop it on the chat) and say
  "watch for this; when it shows, press Pause and save the log". TVPilot makes a pattern from
  it, presses the keys the moment it appears, and saves the screen and the log, including what
  happened after the keys. It also works with the screen showing now;
- **watch for a frozen screen**: "report it if the screen does not change for 30 minutes";
- **several of these at once**: "open Tubi, play a live channel, and report it if the picture
  does not change for 10 minutes" is one proposal of steps, run in order after one confirmation;
  a step that fails does not stop the rest (it still starts watching), only Stop does;
- **use the rest of TVPilot**: "which issues were found last night?", "make the camera picture
  sharper", "why did the TV crash? look at the log", "turn off the Crash pattern";
- save what it cannot do yet as a **feature request** (see below).

Loop runs also work from the CLI: `tvpilot run spec.yaml --repeat 50 --stop-on-failure`. The
report shows the first failed round. Keys a pattern presses: `tvpilot patterns add crash.mp4
-n Crash --press Play`. Roku's Play key both plays and pauses.

## Growing new features

The chat does what it can with the actions it has: keys, goals, specs, watching for a frozen
screen, log triggers ("tell me when a kernel panic is logged"), and patterns ("remember this
screen as a problem"). When none of them does what you asked, it says so and offers to save a
**feature request**. Requests are listed in the **Requests** tab, with your own words.

A request can be handed to a coding agent: click **Implement with AI**, choose the agent
(Claude Code or Codex, whichever CLI is installed), and enter an API key for a model that is
good at writing code. The key goes only to the agent for that run and is never saved. The agent
works in its own git worktree on the branch `tvpilot/request-NNNN`, never in the running copy.
TVPilot then commits its change and runs ruff, mypy, and every test there. A change that passes
is ready for you to read (**Show change**). Then **Merge** it into the current branch and restart
TVPilot, or **Discard** it. Nothing the agent writes runs, or reaches the TV, before you merge.
This needs TVPilot to run from a git checkout, with `uv` installed for the checks.

```bash
uv run tvpilot requests list
uv run tvpilot requests implement 0001          # ANTHROPIC_API_KEY, or asks for it
uv run tvpilot requests diff 0001
uv run tvpilot requests merge 0001              # or: discard 0001
```

## Test specs

A spec is a YAML file with a name and a list of steps. Each step has one action:

```yaml
name: Launch an app and return home
steps:
  - launch: tubeview          # app ID or name; partial names work if unique
  - wait: 0.5                 # seconds
  - assert_app: TubeView      # fails if another app (or the home screen) is in front;
                              # `assert_app: home` expects the home screen
  - press: Down
    repeat: 3                 # optional: repeat with `interval` seconds between presses
    name: Scroll the list     # optional: label shown in output
  - type: hello world         # on-screen keyboard text
  - press: Back
  - goal: Open Settings > Display > Picture mode and select Movie   # vision agent
    max_steps: 12             # optional: agent turn limit (default 15)
  - assert_screen: The picture mode is set to Movie                 # vision check
  - assert_playing: true      # video is moving; false = paused or frozen (needs a screen,
                              # no model: watches for motion for `seconds`, default 3)
  - goto: Live Right Now      # walk to a remembered menu item, checking every key (vision)
    app: Tubi                 # optional: opened first; `select: false` stops on the item
  - scan_menus: Tubi          # learn an app's menus (goto does this itself when needed)
```

Every step that acts on the TV is checked after it ran, and the result is shown under the step:

- `launch` and `press: Home` ask the TV which app is open; the wrong app fails the step.
- Other keys and `type` compare the screen before and after. No change is shown as "not
  confirmed" and does not fail the step: a key at the end of a list rightly does nothing.

Say what should happen to make a step stricter:

```yaml
  - press: Right
    expect_change: true       # fails if the screen looks the same (false: if it changed); no model
  - press: Select
    expect: The Settings menu is open   # vision check; also for launch, type and wait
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
| `tvpilot goal TEXT -d DEVICE` | Let the vision agent reach a goal |
| `tvpilot record -d DEVICE -o DIR` | Drive the TV from the keyboard while recording; writes a spec |
| `tvpilot generate SOURCE -o SPEC` | Write a spec from a recording directory or a video |
| `tvpilot edit SPEC "change"` | Change a spec by describing the change |
| `tvpilot screenshot -d DEVICE` | Save the current screen |
| `tvpilot press KEY... -d DEVICE` | Press remote keys |
| `tvpilot apps -d DEVICE` | List installed apps |
| `tvpilot info -d DEVICE` | Show device information |
| `tvpilot discover` | Find Roku devices with SSDP |
| `tvpilot serve -d DEVICE` | Open the web UI |
| `tvpilot logs SOURCE...` | Follow debug logs from UART, Telnet, or SSH consoles |
| `tvpilot requests list\|add\|implement\|diff\|merge\|discard` | Feature requests, and a coding agent that adds them |
| `tvpilot watch -d DEVICE` | Watch the screen for known problems (and, with `--frozen-after MINUTES`, a frozen screen) and save issues |
| `tvpilot patterns add\|list\|remove` | Manage the known-problem patterns |
| `tvpilot menus scan\|goto\|list\|forget` | Learn an app's menus, and go to a menu item with every key checked |
| `tvpilot sim [--port 8060]` | Run the simulated TV as a standalone server |

## Roadmap

See [ROADMAP.md](ROADMAP.md). Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Development

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
uv run ruff check . && uv run mypy
uv run tvpilot --version
```

The test suite needs no TV and no API key: the simulator stands in for the TV and a scripted
model stands in for the LLM.

## License

[MIT](LICENSE)
