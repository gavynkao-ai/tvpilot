"""Single-file HTML report of a run, including every agent turn with its screenshot.

Log lines, agent turns, and steps carry wall-clock times, so each step lays them out on one
timeline: the log lines that arrived before a screenshot appear just above it, and every line
and screen shows how long after the step's start it came (``+1.25s``).
"""

import base64
from collections.abc import Sequence
from datetime import datetime
from html import escape
from pathlib import Path

from tvpilot.agent.loop import AgentTurn
from tvpilot.logs.session import LineKind, LogLine
from tvpilot.spec.runner import RunResult, StepResult, StepStatus

_CSS = """
:root {
  --bg: #f6f7f9; --card: #ffffff; --text: #1b1f27; --muted: #5d6577; --border: #dde1e8;
  --pass: #1a7f4b; --fail: #c2283b; --skip: #8a6a00; --code: #eef0f4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12141a; --card: #1b1e26; --text: #e8eaf0; --muted: #9aa2b3; --border: #2c303b;
    --pass: #4cc38a; --fail: #ff6b7a; --skip: #e0b84a; --code: #252935;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1040px; margin: 0 auto; padding: 32px 16px 64px; }
h1 { font-size: 26px; margin: 0 0 4px; }
.meta { color: var(--muted); margin-bottom: 24px; }
.summary { font-weight: 600; }
.summary.passed { color: var(--pass); } .summary.failed { color: var(--fail); }
.step { background: var(--card); border: 1px solid var(--border); border-left-width: 5px;
  border-radius: 10px; padding: 14px 16px; margin-bottom: 12px; }
.step.passed { border-left-color: var(--pass); } .step.failed { border-left-color: var(--fail); }
.step.skipped { border-left-color: var(--skip); opacity: .7; }
.head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
.badge { font-size: 12px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase; }
.passed .badge { color: var(--pass); } .failed .badge { color: var(--fail); }
.skipped .badge { color: var(--skip); }
.label { font-weight: 600; } .dur { color: var(--muted); font-size: 13px; margin-left: auto; }
.message { margin: 8px 0 0; color: var(--fail); }
.check { margin: 8px 0 0; color: var(--muted); } .check.unconfirmed { color: var(--skip); }
img { display: block; max-width: 100%; height: auto; border-radius: 6px;
  border: 1px solid var(--border); }
.shot { margin-top: 10px; max-width: 480px; }
details { margin-top: 10px; } summary { cursor: pointer; color: var(--muted); }
.turn { display: grid; grid-template-columns: minmax(0, 320px) 1fr; gap: 14px;
  padding: 12px 0; border-top: 1px solid var(--border); }
.turn p { margin: 0 0 6px; } .k { color: var(--muted); font-size: 13px; }
code { background: var(--code); padding: 1px 6px; border-radius: 4px; }
pre.log { margin: 8px 0 0; padding: 10px; max-height: 360px; overflow: auto;
  background: var(--code); border-radius: 6px; font-size: 12px; line-height: 1.45;
  white-space: pre-wrap; overflow-wrap: anywhere; }
pre.log .tx { color: var(--pass); } pre.log .info { color: var(--muted); }
pre.log .at { color: var(--muted); }
.trace pre.log { margin: 10px 0 0; max-height: 220px; }
.when { color: var(--muted); font-size: 13px; margin: 4px 0 0; }
@media (max-width: 640px) { .turn { grid-template-columns: 1fr; } }
"""

_BADGE = {StepStatus.PASSED: "pass", StepStatus.FAILED: "fail", StepStatus.SKIPPED: "skip"}


def _img(jpeg: bytes, alt: str, css_class: str = "") -> str:
    data = base64.b64encode(jpeg).decode("ascii")
    cls = f' class="{css_class}"' if css_class else ""
    return f'<img{cls} loading="lazy" alt="{escape(alt)}" src="data:image/jpeg;base64,{data}">'


def _offset(at: float, started: float) -> str:
    """``+1.25s``: how long after the step's start; empty without both times."""
    return f"+{max(0.0, at - started):.2f}s" if at and started else ""


def _turn(turn: AgentTurn, started: float = 0.0) -> str:
    offset = _offset(turn.time, started)
    when = f" · screen at {offset}" if offset else ""
    parts = [
        f'<div class="turn">{_img(turn.screenshot, f"Turn {turn.index} screenshot")}<div>',
        f'<p><span class="k">Turn {turn.index}{when}</span></p>',
        f'<p><span class="k">Saw:</span> {escape(turn.observation)}</p>',
    ]
    if turn.reasoning:
        parts.append(f'<p><span class="k">Thought:</span> {escape(turn.reasoning)}</p>')
    parts.append(f'<p><span class="k">Action:</span> <code>{escape(turn.action)}</code></p>')
    if turn.note:
        parts.append(f'<p class="k">{escape(turn.note)}</p>')
    parts.append(f'<p class="k">{turn.duration:.1f}s · {turn.usage.total:,} tokens</p></div></div>')
    return "".join(parts)


def _lines(count: int) -> str:
    return f"{count} line{'s' if count != 1 else ''}"


def _log_rows(lines: Sequence[LogLine], started: float, several: bool) -> str:
    rows = []
    for line in lines:
        text = escape(line.format(source=several))
        if line.kind is not LineKind.RX:
            text = f'<span class="{line.kind}">{text}</span>'
        offset = _offset(line.time, started)
        rows.append(f'<span class="at">{offset:>8}</span> {text}' if offset else text)
    return f'<pre class="log">{chr(10).join(rows)}</pre>'


def _log(lines: tuple[LogLine, ...], failed: bool, started: float = 0.0) -> str:
    several = len({line.source for line in lines}) > 1
    return (
        f"<details{' open' if failed else ''}><summary>Log: {_lines(len(lines))}</summary>"
        f"{_log_rows(lines, started, several)}</details>"
    )


def _timeline(step: StepResult) -> str:
    """The agent's turns with the log lines that arrived before each screenshot above it."""
    several = len({line.source for line in step.logs}) > 1
    pending = sorted(step.logs, key=lambda line: line.time)
    parts = []
    for turn in step.turns:
        before = [line for line in pending if line.time < turn.time]
        pending = pending[len(before) :]
        if before:
            parts.append(_log_rows(before, step.started, several))
        parts.append(_turn(turn, step.started))
    if pending:
        parts.append(_log_rows(pending, step.started, several))
    return "".join(parts)


def _step(step: StepResult) -> str:
    status = step.status.value
    parts = [
        f'<section class="step {status}"><div class="head">',
        f'<span class="badge">{_BADGE[step.status]}</span>',
        f'<span class="label">{step.index}. {escape(step.label)}</span>',
    ]
    if step.status is not StepStatus.SKIPPED:
        parts.append(f'<span class="dur">{step.duration:.2f}s</span>')
    parts.append("</div>")
    if step.message:
        parts.append(f'<p class="message">{escape(step.message)}</p>')
    if step.check:
        kind, lead = ("", "Checked") if step.check.confirmed else (" unconfirmed", "Not confirmed")
        parts.append(f'<p class="check{kind}">{lead}: {escape(step.check.text)}</p>')
    failed = step.status is StepStatus.FAILED
    # With times on both, the log goes between the agent's screens instead of after them.
    together = bool(step.turns and step.logs and step.started and step.turns[0].time)
    if step.turns:
        tokens = f" · {step.usage.total:,} tokens" if step.usage.total else ""
        log = f" · log: {_lines(len(step.logs))}" if together else ""
        parts.append(
            f'<details class="trace"{" open" if failed else ""}><summary>Agent trace: '
            f"{len(step.turns)} turn{'s' if len(step.turns) != 1 else ''}{tokens}{log}</summary>"
        )
        parts.append(_timeline(step) if together else "".join(_turn(t) for t in step.turns))
        parts.append("</details>")
    if step.logs and not together:
        parts.append(_log(step.logs, failed, step.started))
    if step.screenshot:
        parts.append(_img(step.screenshot, f"Screen after step {step.index}", "shot"))
        if step.started and step.duration:
            parts.append(f'<p class="when">Screen after the step, at +{step.duration:.2f}s</p>')
    parts.append("</section>")
    return "".join(parts)


def render_report(
    result: RunResult, *, device: str = "", model: str = "", generated: datetime | None = None
) -> str:
    generated = generated or datetime.now().astimezone()
    passed = sum(step.status is StepStatus.PASSED for step in result.steps)
    outcome = "passed" if result.passed else "failed"
    meta = [generated.strftime("%Y-%m-%d %H:%M %Z").strip()]
    if device:
        meta.append(f"device {escape(device)}")
    if model:
        meta.append(f"model {escape(model)}")
    if result.usage.total:
        meta.append(f"{result.usage.total:,} tokens")
    return "".join(
        [
            '<!doctype html><html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{escape(result.spec_name)} · TVPilot</title><style>{_CSS}</style></head>",
            f"<body><main><h1>{escape(result.spec_name)}</h1>",
            f'<div class="meta"><span class="summary {outcome}">{outcome.upper()} · ',
            f"{passed}/{len(result.steps)} steps · {result.duration:.1f}s</span> · ",
            " · ".join(meta),
            "</div>",
            *(_step(step) for step in result.steps),
            "</main></body></html>",
        ]
    )


def write_report(path: Path, result: RunResult, *, device: str = "", model: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_report(result, device=device, model=model), encoding="utf-8")
