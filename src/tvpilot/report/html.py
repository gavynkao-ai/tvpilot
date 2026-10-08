"""Single-file HTML report of a run, including every agent turn with its screenshot."""

import base64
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
@media (max-width: 640px) { .turn { grid-template-columns: 1fr; } }
"""

_BADGE = {StepStatus.PASSED: "pass", StepStatus.FAILED: "fail", StepStatus.SKIPPED: "skip"}


def _img(jpeg: bytes, alt: str, css_class: str = "") -> str:
    data = base64.b64encode(jpeg).decode("ascii")
    cls = f' class="{css_class}"' if css_class else ""
    return f'<img{cls} loading="lazy" alt="{escape(alt)}" src="data:image/jpeg;base64,{data}">'


def _turn(turn: AgentTurn) -> str:
    parts = [
        f'<div class="turn">{_img(turn.screenshot, f"Turn {turn.index} screenshot")}<div>',
        f'<p><span class="k">Turn {turn.index}</span></p>',
        f'<p><span class="k">Saw:</span> {escape(turn.observation)}</p>',
    ]
    if turn.reasoning:
        parts.append(f'<p><span class="k">Thought:</span> {escape(turn.reasoning)}</p>')
    parts.append(f'<p><span class="k">Action:</span> <code>{escape(turn.action)}</code></p>')
    if turn.note:
        parts.append(f'<p class="k">{escape(turn.note)}</p>')
    parts.append(f'<p class="k">{turn.duration:.1f}s · {turn.usage.total:,} tokens</p></div></div>')
    return "".join(parts)


def _log(lines: tuple[LogLine, ...], failed: bool) -> str:
    several = len({line.source for line in lines}) > 1
    rows = []
    for line in lines:
        text = escape(line.format(source=several))
        if line.kind is not LineKind.RX:
            text = f'<span class="{line.kind}">{text}</span>'
        rows.append(text)
    count = f"{len(lines)} line{'s' if len(lines) != 1 else ''}"
    return (
        f"<details{' open' if failed else ''}><summary>Log: {count}</summary>"
        f'<pre class="log">{chr(10).join(rows)}</pre></details>'
    )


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
    if step.turns:
        is_open = " open" if step.status is StepStatus.FAILED else ""
        tokens = f" · {step.usage.total:,} tokens" if step.usage.total else ""
        parts.append(
            f"<details{is_open}><summary>Agent trace: {len(step.turns)} "
            f"turn{'s' if len(step.turns) != 1 else ''}{tokens}</summary>"
        )
        parts.extend(_turn(turn) for turn in step.turns)
        parts.append("</details>")
    if step.logs:
        parts.append(_log(step.logs, step.status is StepStatus.FAILED))
    if step.screenshot:
        parts.append(_img(step.screenshot, f"Screen after step {step.index}", "shot"))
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
