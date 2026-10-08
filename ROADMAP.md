# Roadmap

TVPilot is pre-1.0. This is the rough plan; issues and discussion are welcome.

## Done

- Roku driver over ECP, SSDP discovery, and a simulated TV that speaks the same protocol
- YAML specs with deterministic steps (`press`, `wait`, `launch`, `type`, `assert_app`) and AI
  steps (`goal`, `assert_screen`)
- Vision agent with validated structured actions, screen settling, and turn and token budgets
- Recording sessions and generating specs from them (keys verified, measured waits) or from videos
- Web UI with live view, remote, runs, goals, recording, and a chat assistant
- Self-contained HTML reports with every screenshot and agent turn
- Debug logs from serial (UART), Telnet, and SSH consoles, in the web UI and in runs, with
  `fail_on_log` patterns

## Next

- **First PyPI release** (`pip install tvpilot`)
- **Documentation site** with a spec reference and guides for real hardware
- **Tested real-hardware setups**: common HDMI capture cards on Windows, Linux, and macOS
- **More providers verified**: OpenAI, Anthropic (via an OpenAI-compatible gateway), and local
  models through Ollama, with notes on which models work well for TV screens

## Later

- **Android TV / Google TV driver** (adb), behind the same `TVDevice` interface
- **More log sources**: adb logcat for Android TV, and syslog over the network
- **Several devices at once**: run a suite across devices in parallel
- **Flakiness tools**: rerun failed steps, and compare reports between runs
