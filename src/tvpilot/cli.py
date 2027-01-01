"""Command-line entry point: ``tvpilot``."""

import difflib
import os
import re
import secrets
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, TypeVar

import typer
from dotenv import find_dotenv, load_dotenv

from tvpilot import __version__
from tvpilot.agent import AgentTurn, VisionAgent
from tvpilot.devices import DeviceError, RokuDevice, TVDevice
from tvpilot.devices.discovery import discover
from tvpilot.devices.roku import ECP_PORT
from tvpilot.devices.simulator import SimulatedTV, SimulatorConsole, SimulatorServer
from tvpilot.generate import (
    GenerationError,
    Style,
    edit_spec,
    generate_spec,
    spec_from_events,
)
from tvpilot.issues import (
    FeatureError,
    Issue,
    IssueStore,
    IssueWatcher,
    LogTriggerStore,
    PatternError,
    PatternStore,
    TriggerError,
    WatchSettings,
    default_data_dir,
)
from tvpilot.issues.triggers import TRIGGERS_FILE
from tvpilot.llm import LLMError
from tvpilot.llm.config import SETUP_HINT, load_model, load_text_model
from tvpilot.llm.openai_compat import OpenAICompatModel
from tvpilot.logs import (
    CommandError,
    CommandStore,
    Keywords,
    LogDigest,
    LogError,
    LogSession,
    Transport,
    list_serial_ports,
    parse_source,
    send_command,
)
from tvpilot.logs.commands import checked
from tvpilot.logs.terminal import hexdump
from tvpilot.menus import MenuError, MenuStore
from tvpilot.record import Recorder, Recording, RecordingError, import_video
from tvpilot.record.interactive import HELP, run_session
from tvpilot.report import write_report
from tvpilot.spec import (
    Runner,
    SpecError,
    StepResult,
    StepStatus,
    TestSpec,
    dump_spec,
    load_spec,
)
from tvpilot.spec.models import GoalStep, GotoStep, LaunchStep, ScanMenusStep
from tvpilot.spec.rounds import run_rounds
from tvpilot.spec.runner import SETTLE_QUIET, SIM_SETTLE_QUIET
from tvpilot.video import (
    FrameError,
    FrameSource,
    SimulatorFrameSource,
    URLFrameSource,
    is_blank,
)
from tvpilot.video.capture import MAX_CAMERAS, CaptureCardSource, list_cameras
from tvpilot.video.controls import CAMERA_FILE, CameraSettings, Control, ControlError

SIM = "sim"
COMMANDS_FILE = "commands.json"  # saved console commands, in the data folder
SIM_LOAD_TIME = 1.5  # seconds the simulated apps take to load, so pauses look realistic
EXIT_FAILED = 1
EXIT_USAGE = 2
TURN_PREVIEW_CHARS = 90
LOG_CONNECT_WAIT = 6.0  # seconds to wait for log sources before a run starts


if TYPE_CHECKING:
    from tvpilot.web.growth import Growth

T = TypeVar("T")

app = typer.Typer(
    name="tvpilot",
    help="An LLM vision agent for Smart TV UI testing.",
    no_args_is_help=True,
)

DeviceOption = Annotated[
    str,
    typer.Option(
        "--device",
        "-d",
        envvar="TVPILOT_DEVICE",
        help=f"'{SIM}' for the built-in simulator, or a Roku address (HOST or HOST:PORT).",
    ),
]
ScreenOption = Annotated[
    str | None,
    typer.Option(
        "--screen",
        "-s",
        envvar="TVPILOT_SCREEN",
        help="Where to see the TV: a capture card index (e.g. 0) or a screenshot URL. "
        f"Automatic with --device {SIM}.",
    ),
]
ModelOption = Annotated[
    str | None,
    typer.Option("--model", "-m", help="Model name; overrides TVPILOT_LLM_MODEL."),
]
StyleOption = Annotated[
    Style | None,
    typer.Option(
        "--style",
        help="exact: replay the recorded keys and add AI checkpoints (default with a key log). "
        "goals: describe the session as vision-agent goals (default for videos).",
    ),
]
LogOption = Annotated[
    list[str] | None,
    typer.Option(
        "--log",
        "-l",
        help="Debug log to follow (repeatable): serial:/dev/ttyUSB0[?baud=N], "
        "telnet://HOST[:PORT], ssh://[USER@]HOST[:PORT][?cmd=COMMAND], "
        f"or '{SIM}' for the simulator's console. SSH passwords: TVPILOT_SSH_PASSWORD.",
    ),
]
LogKeywordOption = Annotated[
    list[str] | None,
    typer.Option(
        help="Word or regular expression the agent is told about when it appears in the --log "
        "(repeatable).",
    ),
]
DataDirOption = Annotated[
    Path | None,
    typer.Option(
        "--data-dir",
        envvar="TVPILOT_DATA_DIR",
        help="Where patterns and issues are kept (default: your user data folder).",
        show_default=False,
    ),
]
ReportOption = Annotated[
    Path | None,
    typer.Option("--report", "-r", help="Write an HTML report with screenshots to this file."),
]

_STATUS_STYLE = {
    StepStatus.PASSED: ("PASS", typer.colors.GREEN),
    StepStatus.FAILED: ("FAIL", typer.colors.RED),
    StepStatus.SKIPPED: ("SKIP", typer.colors.YELLOW),
}


def _load_env() -> None:
    """Read a .env file from the working directory (or a parent), without overriding."""
    load_dotenv(find_dotenv(usecwd=True))


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"tvpilot {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """TVPilot command-line interface."""
    _load_env()


@dataclass(frozen=True)
class _Session:
    device: TVDevice
    screen: FrameSource | None
    describe: Callable[[], str] | None = None  # text description of the screen (simulator only)
    logs: tuple[LogSession, ...] = ()
    tv: SimulatedTV | None = None  # with --device sim


def _split_address(address: str) -> tuple[str, int]:
    host, sep, port = address.rpartition(":")
    if sep and port.isdigit():
        return host, int(port)
    return address, ECP_PORT


def _camera_settings(data_dir: Path | None = None) -> CameraSettings:
    return CameraSettings((data_dir or default_data_dir()) / CAMERA_FILE)


def _open_screen(value: str, stack: ExitStack, data_dir: Path | None = None) -> FrameSource:
    if value.isdigit():
        card = CaptureCardSource(int(value), prepare=_camera_settings(data_dir).restore)
        stack.callback(card.close)
        return card
    if value.startswith(("http://", "https://")):
        url_source = URLFrameSource(value)
        stack.callback(url_source.close)
        return url_source
    raise FrameError(f"--screen must be a capture card index or an http(s) URL, not {value!r}")


def _open_log(
    source: str,
    stack: ExitStack,
    tv: SimulatedTV | None,
    *,
    password: str | None = None,
    log_file: Path | None = None,
) -> LogSession:
    """Start following a log source; it keeps reconnecting in the background until closed."""
    if source == SIM:
        if tv is None:
            raise _fail(f"--log {SIM} needs --device {SIM}", EXIT_USAGE)
        transport: Transport = SimulatorConsole(tv)
    else:
        try:
            transport = parse_source(source, password=password)
        except LogError as e:
            raise _fail(str(e), EXIT_USAGE) from e
    return stack.enter_context(LogSession(transport, log_file=log_file))


def _wait_for_logs(sessions: Sequence[LogSession]) -> None:
    for session in sessions:
        if not session.wait_connected(LOG_CONNECT_WAIT):
            typer.secho(
                f"Log {session.name}: {session.error or 'not connected yet'} "
                "(retrying in the background)",
                fg=typer.colors.YELLOW,
                err=True,
            )


@contextmanager
def _open_session(
    target: str,
    screen: str | None = None,
    logs: Sequence[str] = (),
    data_dir: Path | None = None,
) -> Iterator[_Session]:
    with ExitStack() as stack:
        source: FrameSource | None = None
        describe = None
        tv = None
        if target == SIM:
            server = stack.enter_context(SimulatorServer(SimulatedTV(load_time=SIM_LOAD_TIME)))
            device = stack.enter_context(RokuDevice(server.host, port=server.port))
            tv = server.tv
            source = SimulatorFrameSource(tv)
            describe = tv.describe
        else:
            host, port = _split_address(target)
            device = stack.enter_context(RokuDevice(host, port=port))
        if screen:
            source = _open_screen(screen, stack, data_dir)
        sessions = tuple(_open_log(log, stack, tv) for log in logs)
        yield _Session(device, source, describe, sessions, tv)


def _fail(message: str, code: int = EXIT_FAILED) -> typer.Exit:
    typer.secho(f"error: {message}", fg=typer.colors.RED, err=True)
    return typer.Exit(code)


def _print_step(step: StepResult) -> None:
    tag, color = _STATUS_STYLE[step.status]
    line = f"{typer.style(tag, fg=color, bold=True)} {step.index:>3}. {step.label}"
    if step.status is not StepStatus.SKIPPED:
        line += typer.style(f"  ({step.duration:.2f}s)", dim=True)
    typer.echo(line)
    if step.message:
        typer.echo(f"          {step.message}")
    if step.check:
        if step.check.confirmed:
            typer.secho(f"          checked: {step.check.text}", dim=True)
        else:
            typer.secho(f"          not confirmed: {step.check.text}", fg=typer.colors.YELLOW)


def _print_turn(turn: AgentTurn) -> None:
    seen = turn.observation.replace("\n", " ")
    if len(seen) > TURN_PREVIEW_CHARS:
        seen = seen[: TURN_PREVIEW_CHARS - 1] + "…"
    action = typer.style(turn.action, fg=typer.colors.CYAN)
    timing = typer.style(f"({turn.duration:.1f}s)", dim=True)
    typer.echo(f"          · turn {turn.index}: {action} {timing}  {typer.style(seen, dim=True)}")


def _print_retry(delay: float, reason: str) -> None:
    if len(reason) > TURN_PREVIEW_CHARS:
        reason = reason[: TURN_PREVIEW_CHARS - 1] + "…"
    typer.secho(f"          … waiting {delay:.0f}s to retry ({reason})", fg=typer.colors.YELLOW)


def _spec_model(
    spec: TestSpec, model_name: str | None, *, scan_new_apps: bool
) -> OpenAICompatModel | None:
    """The vision model the spec needs, or may use: a launch of a new app scans its menus."""
    model = None
    if spec.needs_vision:
        model = load_model(model=model_name)
        if model is None:
            raise _fail(f"this spec has AI steps: {SETUP_HINT}", EXIT_USAGE)
    elif scan_new_apps and any(isinstance(step, LaunchStep) for step in spec.steps):
        model = load_model(model=model_name)  # optional
    if model is not None:
        model.on_retry = _print_retry
    return model


def _execute(
    spec: TestSpec,
    device: str,
    screen: str | None,
    model_name: str | None,
    report: Path | None,
    logs: Sequence[str] = (),
    *,
    rounds: int = 1,
    stop_on_failure: bool = False,
    data_dir: Path | None = None,
    scan_new_apps: bool = True,
    keywords: Sequence[str] = (),
) -> None:
    if keywords and not logs:
        raise _fail("--log-keyword needs a log: add --log SOURCE", EXIT_USAGE)
    try:
        watched = Keywords(keywords)
    except ValueError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    menus = _menu_store(data_dir)
    model = _spec_model(spec, model_name, scan_new_apps=scan_new_apps)

    try:
        with _open_session(device, screen, logs) as session:
            _wait_for_logs(session.logs)
            agent = None
            if model is not None and (spec.needs_vision or session.screen is not None):
                if session.screen is None:
                    raise _fail(
                        "AI steps need to see the screen: use --device sim, or --screen with a "
                        "capture card index or a screenshot URL",
                        EXIT_USAGE,
                    )
                agent = VisionAgent(
                    session.device,
                    session.screen,
                    model,
                    on_turn=_print_turn,
                    menus=menus,
                    new_logs=LogDigest(lambda: session.logs, watched).new,
                )
            typer.secho(spec.name, bold=True)
            runner = Runner(
                session.device,
                agent=agent,
                screen=session.screen,
                logs=session.logs,
                menus=menus,
                on_step=_print_step,
                settle_quiet=SIM_SETTLE_QUIET if session.tv else SETTLE_QUIET,
                scan_new_apps=scan_new_apps,
            )

            def next_round(number: int, total: int) -> None:
                if total > 1:
                    typer.secho(f"Round {number} of {total}", bold=True)

            loop = run_rounds(
                lambda: runner.run(spec),
                rounds,
                stop_on_failure=stop_on_failure,
                on_round=next_round,
            )
    except FrameError as e:
        raise _fail(str(e)) from e
    finally:
        if model is not None:
            model.close()

    failure = loop.first_failure
    result = failure[1] if failure else loop.results[-1]  # the round worth a report
    passed = sum(step.status is StepStatus.PASSED for step in result.steps)
    summary = f"{passed}/{len(result.steps)} steps passed in {result.duration:.2f}s"
    if rounds > 1:
        summary = loop.summary()
    tokens = sum(r.usage.total for r in loop.results)
    if tokens:
        summary += f", {tokens:,} tokens"
    typer.secho(summary, fg=typer.colors.GREEN if loop.all_passed else typer.colors.RED)
    if report:
        write_report(report, result, device=device, model=model.name if model else "")
        typer.echo(
            f"Report: {report}" + (f" (round {failure[0]})" if failure and rounds > 1 else "")
        )
    if not loop.all_passed:
        raise typer.Exit(EXIT_FAILED)


@app.command()
def run(
    spec_file: Annotated[Path, typer.Argument(help="YAML test spec to run.")],
    device: DeviceOption,
    screen: ScreenOption = None,
    model: ModelOption = None,
    report: ReportOption = None,
    log: LogOption = None,
    log_keyword: LogKeywordOption = None,
    repeat: Annotated[
        int, typer.Option(min=1, max=1000, help="Run it this many times in a row (a loop test).")
    ] = 1,
    stop_on_failure: Annotated[
        bool, typer.Option("--stop-on-failure", help="With --repeat: stop at the first failure.")
    ] = False,
    scan_new_apps: Annotated[
        bool,
        typer.Option(
            "--scan-new-apps/--no-scan-new-apps",
            help="With a model: a launch of an app with no remembered menus scans them first.",
        ),
    ] = True,
) -> None:
    """Run a test spec, once or --repeat times."""
    try:
        spec = load_spec(spec_file)
    except SpecError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    if spec.fail_on_log and not log:
        raise _fail("this spec checks the logs (fail_on_log): add --log SOURCE", EXIT_USAGE)
    _execute(
        spec,
        device,
        screen,
        model,
        report,
        log or (),
        rounds=repeat,
        stop_on_failure=stop_on_failure,
        scan_new_apps=scan_new_apps,
        keywords=log_keyword or (),
    )


@app.command()
def goal(
    text: Annotated[str, typer.Argument(help="What to achieve, e.g. 'Open Settings > Display'.")],
    device: DeviceOption,
    screen: ScreenOption = None,
    model: ModelOption = None,
    report: ReportOption = None,
    max_steps: Annotated[int, typer.Option(min=1, max=100, help="Max agent turns.")] = 15,
    log: LogOption = None,
    log_keyword: LogKeywordOption = None,
) -> None:
    """Let the vision agent reach a goal on the TV."""
    spec = TestSpec(name=f"Goal: {text}", steps=[GoalStep(goal=text, max_steps=max_steps)])
    _execute(spec, device, screen, model, report, log or (), keywords=log_keyword or ())


def _require_text_model(model_name: str | None) -> OpenAICompatModel:
    model = load_text_model(model=model_name)
    if model is None:
        raise _fail(f"this needs a model: {SETUP_HINT}", EXIT_USAGE)
    model.on_retry = _print_retry
    return model


def _write_spec(spec: TestSpec, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_spec(spec), encoding="utf-8")


def _spec_for_recording(
    recording: Recording, style: Style | None, model_name: str | None, use_ai: bool
) -> TestSpec:
    """Generate a spec with the model if possible, else replay the recorded keys."""
    model = load_model(model=model_name) if use_ai else None
    if model is None:
        if not recording.events:
            raise _fail(
                "no keys were recorded, so the spec has to be written by a model: " + SETUP_HINT,
                EXIT_USAGE,
            )
        if use_ai:
            typer.secho("No API key: writing a key-exact spec without checkpoints.", dim=True)
        return spec_from_events(
            recording.events, name=f"Recorded: {recording.name}", frames=recording.frames
        )

    model.on_retry = _print_retry
    frames = len(recording.frames)
    typer.echo(f"Writing the spec with {model.name} from {frames} frames…")
    try:
        generated = generate_spec(recording, model, style=style)
    except GenerationError as e:
        raise _fail(str(e)) from e
    finally:
        model.close()
    if generated.note:
        typer.secho(f"Note: {generated.note}", fg=typer.colors.YELLOW)
    typer.secho(f"({generated.usage.total:,} tokens)", dim=True)
    return generated.spec


def _show_spec(spec: TestSpec, path: Path, device: str) -> None:
    typer.echo()
    typer.echo(dump_spec(spec).rstrip())
    typer.echo()
    typer.secho(f"Saved {path}", fg=typer.colors.GREEN)
    typer.echo(f"Run it:  tvpilot run {path} --device {device}")


@app.command()
def record(
    device: DeviceOption,
    output: Annotated[
        Path, typer.Option("--output", "-o", help="New directory for the recording.")
    ],
    screen: ScreenOption = None,
    style: StyleOption = None,
    model: ModelOption = None,
    spec_file: Annotated[
        Path | None,
        typer.Option("--spec", help="Where to write the spec (default: OUTPUT/spec.yaml)."),
    ] = None,
    no_ai: Annotated[
        bool, typer.Option("--no-ai", help="Write a key-exact spec without using a model.")
    ] = False,
    fps: Annotated[float, typer.Option(min=0.5, max=30, help="Screen samples per second.")] = 4.0,
) -> None:
    """Drive the TV from this keyboard while recording, then turn the session into a spec."""
    try:
        with _open_session(device, screen) as session:
            if session.screen is None:
                typer.secho(
                    "No screen source (--screen): recording keys only.", fg=typer.colors.YELLOW
                )
            recorder = Recorder(output, session.screen, source_name=device, fps=fps)
            typer.secho("Recording. Keys go to the TV.", bold=True)
            typer.echo(HELP)
            recorder.start()
            try:
                run_session(
                    session.device,
                    recorder,
                    read_key=typer.getchar,
                    read_text=lambda: str(typer.prompt("Text", default="", show_default=False)),
                    echo=typer.echo,
                    describe=session.describe,
                )
            finally:
                recording = recorder.stop()
    except (RecordingError, FrameError) as e:
        raise _fail(str(e)) from e

    typer.echo(
        f"Recorded {len(recording.events)} keys and {len(recording.frames)} screen changes "
        f"in {recording.duration:.1f}s → {output}"
    )
    spec = _spec_for_recording(recording, style, model, use_ai=not no_ai)
    path = spec_file or output / "spec.yaml"
    _write_spec(spec, path)
    _show_spec(spec, path, device)


@app.command()
def generate(
    source: Annotated[
        Path, typer.Argument(help="A recording directory, or a video file of the TV screen.")
    ],
    output: Annotated[Path, typer.Option("--output", "-o", help="Spec file to write.")],
    style: StyleOption = None,
    model: ModelOption = None,
    no_ai: Annotated[
        bool, typer.Option("--no-ai", help="Write a key-exact spec without using a model.")
    ] = False,
    device: Annotated[str, typer.Option(help="Device shown in the 'run it' hint.")] = SIM,
) -> None:
    """Write a test spec from a recording or a video."""
    try:
        if source.is_dir():
            spec = _spec_for_recording(Recording.load(source), style, model, use_ai=not no_ai)
        else:
            if no_ai:
                raise _fail("a video has no key log, so --no-ai cannot be used", EXIT_USAGE)
            with tempfile.TemporaryDirectory() as tmp:
                typer.echo(f"Reading {source}…")
                recording = import_video(source, Path(tmp) / source.stem)
                spec = _spec_for_recording(recording, style, model, use_ai=True)
    except RecordingError as e:
        raise _fail(str(e)) from e
    _write_spec(spec, output)
    _show_spec(spec, output, device)


@app.command()
def edit(
    spec_file: Annotated[Path, typer.Argument(help="Spec to change (comments are not kept).")],
    instruction: Annotated[
        str, typer.Argument(help="The change, e.g. 'check that Movie is selected at the end'.")
    ],
    model: ModelOption = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Save without asking.")] = False,
) -> None:
    """Change a spec by describing the change in words."""
    try:
        spec = load_spec(spec_file)
    except SpecError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    llm = _require_text_model(model)
    try:
        edited = edit_spec(spec, instruction, llm)
    except (GenerationError, LLMError) as e:
        raise _fail(str(e)) from e
    finally:
        llm.close()

    before, after = dump_spec(spec), dump_spec(edited.spec)
    if before == after:
        typer.echo("No changes.")
        return
    for line in difflib.unified_diff(
        before.splitlines(), after.splitlines(), str(spec_file), "edited", lineterm=""
    ):
        color = {"+": typer.colors.GREEN, "-": typer.colors.RED}.get(line[:1])
        typer.secho(line, fg=color if not line.startswith(("+++", "---")) else None)
    if not yes and not typer.confirm("Save?", default=True):
        raise typer.Exit
    _write_spec(edited.spec, spec_file)
    typer.secho(f"Saved {spec_file}", fg=typer.colors.GREEN)


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


@app.command()
def serve(
    device: DeviceOption,
    screen: ScreenOption = None,
    model: ModelOption = None,
    specs: Annotated[
        Path, typer.Option(help="Directory of specs to list, edit, and save recordings into.")
    ] = Path("."),
    host: Annotated[
        str, typer.Option(help="Address to listen on. Anything but localhost requires a token.")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8000,
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the browser.")
    ] = True,
    log: LogOption = None,
    log_dir: Annotated[
        Path | None,
        typer.Option(help="Also save every log session to a file in this directory."),
    ] = None,
    data_dir: DataDirOption = None,
    watch: Annotated[
        bool, typer.Option("--watch", help="Start watching for issues right away.")
    ] = False,
) -> None:
    """Open the web UI: live screen, remote, runs, goals, and recording."""
    _serve(
        device=device,
        screen=screen,
        model=model,
        specs=specs,
        host=host,
        port=port,
        open_browser=open_browser,
        log=log,
        log_dir=log_dir,
        data_dir=data_dir,
        watch=watch,
    )


def _serve(
    *,
    device: str,
    screen: str | None,
    model: str | None,
    specs: Path,
    host: str,
    port: int,
    open_browser: bool,
    log: Sequence[str] | None,
    log_dir: Path | None,
    data_dir: Path | None,
    watch: bool,
) -> None:
    """Open the web UI: live screen, remote, runs, goals, and recording."""
    from fastapi import HTTPException  # noqa: PLC0415

    from tvpilot.video.shared import LatestFrame  # noqa: PLC0415
    from tvpilot.web import WebState, run_server  # noqa: PLC0415
    from tvpilot.web.attachments import Attachments  # noqa: PLC0415
    from tvpilot.web.connection import Connection  # noqa: PLC0415
    from tvpilot.web.growth import Growth  # noqa: PLC0415
    from tvpilot.web.issues import Issues, start_watching  # noqa: PLC0415
    from tvpilot.web.logs import log_file_for  # noqa: PLC0415

    token = None if host in LOOPBACK_HOSTS else secrets.token_urlsafe(16)
    if log is None and device == SIM:
        log = [SIM]  # the simulator's console, so the Logs tab has something to show
    try:
        with _open_session(device, screen, data_dir=data_dir) as session, ExitStack() as stack:
            camera_settings = _camera_settings(data_dir)
            # A capture card can keep up with a smooth live view; the simulator draws each frame.
            fps = 10 if device == SIM else 30
            shared = (
                stack.enter_context(LatestFrame(session.screen, fps=fps))
                if session.screen
                else None
            )
            state = WebState(
                device=session.device,
                device_label=device,
                screen=shared,
                specs_dir=specs.resolve(),
                model_factory=lambda: load_model(model=model),
                text_model_factory=lambda: load_text_model(model=model),
                describe=session.describe,
                token=token,
                log_dir=log_dir.resolve() if log_dir else None,
                simulator=session.tv,
                issues=Issues(data_dir or default_data_dir()),
                growth=Growth(data_dir or default_data_dir()),
                attachments=Attachments((data_dir or default_data_dir()) / "attachments"),
                commands=CommandStore((data_dir or default_data_dir()) / COMMANDS_FILE),
                menus=_menu_store(data_dir),
                connection=Connection(
                    simulator=session.tv,
                    sim_device=session.device if session.tv else None,
                    screen_label=_screen_label(device, screen),
                    open_camera=partial(CaptureCardSource, prepare=camera_settings.restore),
                    camera_settings=camera_settings,
                ),
            )
            stack.callback(state.connection.close)
            stack.callback(state.issues.close)  # type: ignore[union-attr]
            for source in log or ():
                name = SimulatorConsole.label if source == SIM else source
                log_file = log_file_for(state.log_dir, name)
                state.logs.adopt(_open_log(source, stack, session.tv, log_file=log_file))
            url = f"http://{'localhost' if host in LOOPBACK_HOSTS else host}:{port}/"
            if token:
                url += f"?token={token}"
                typer.secho(
                    "Listening beyond localhost: anyone with this URL can control the TV.",
                    fg=typer.colors.YELLOW,
                )
            typer.secho(f"TVPilot is running at {url}  (Ctrl+C to stop)", bold=True)
            if open_browser:
                threading.Timer(1.0, webbrowser.open, [url]).start()
            stack.callback(state.logs.close_all)
            if watch:
                try:
                    start_watching(state)
                    typer.echo("Watching the screen for issues.")
                except HTTPException as e:
                    typer.secho(f"Not watching: {e.detail}", fg=typer.colors.YELLOW)
            run_server(state, host=host, port=port)
    except FrameError as e:
        raise _fail(str(e)) from e


def _screen_label(device: str, screen: str | None) -> str:
    """How the web UI names the screen source chosen on the command line."""
    if screen:
        return f"camera {screen}" if screen.isdigit() else screen
    return "simulator" if device == SIM else "none"


@app.command()
def logs(  # noqa: PLR0912, PLR0915 - one option each, in order
    sources: Annotated[
        list[str] | None,
        typer.Argument(
            help="serial:/dev/ttyUSB0[?baud=N], telnet://HOST[:PORT], "
            "or ssh://[USER@]HOST[:PORT][?cmd=COMMAND]. Several are shown together."
        ),
    ] = None,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Also append the lines to this file.")
    ] = None,
    grep: Annotated[
        str | None, typer.Option("--grep", "-g", help="Only show lines matching this regex.")
    ] = None,
    timestamps: Annotated[
        bool, typer.Option("--timestamps/--no-timestamps", help="Show when each line arrived.")
    ] = True,
    ask_password: Annotated[
        bool, typer.Option("--ask-password", help="Prompt for the SSH password.")
    ] = False,
    duration: Annotated[
        float | None, typer.Option(min=0, help="Stop after this many seconds.")
    ] = None,
    ports: Annotated[
        bool, typer.Option("--ports", help="List the serial ports on this computer and exit.")
    ] = False,
    hex_view: Annotated[
        bool, typer.Option("--hex", help="Show the bytes received in hex, as they came.")
    ] = False,
    run_commands: Annotated[
        list[str] | None,
        typer.Option(
            "--run",
            help="A saved command (see tvpilot commands) to send once connected. Repeatable.",
        ),
    ] = None,
    data_dir: DataDirOption = None,
) -> None:
    """Follow debug logs from UART, Telnet, or SSH consoles until Ctrl+C."""
    if ports:
        found = list_serial_ports()
        if not found:
            raise _fail("no serial ports found (serial ports need: pip install 'tvpilot[serial]')")
        for port in found:
            typer.echo(f"{port.device}  {port.description}".rstrip())
        return
    if not sources:
        raise _fail("give at least one log source, or --ports", EXIT_USAGE)
    try:
        pattern = re.compile(grep) if grep else None
    except re.error as e:
        raise _fail(f"invalid --grep pattern: {e}", EXIT_USAGE) from e
    store = _command_store(data_dir)
    try:
        commands = [store.get(name) for name in run_commands or ()]
    except CommandError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    password = typer.prompt("SSH password", hide_input=True) if ask_password else None
    deadline = None if duration is None else time.monotonic() + duration
    several = len(sources) > 1
    with ExitStack() as stack:
        sessions = [_open_log(source, stack, None, password=password) for source in sources]
        file = stack.enter_context(output.open("a", encoding="utf-8")) if output else None
        if commands:
            _wait_for_logs(sessions)
            for session in sessions:
                for command in commands:
                    try:
                        send_command(session, command)
                    except LogError as e:
                        typer.secho(f"Not sent: {e}", fg=typer.colors.YELLOW, err=True)
                        break
        cursors = [0] * len(sessions)
        offsets = [0] * len(sessions)  # with --hex: the next byte to show
        try:
            while deadline is None or time.monotonic() < deadline:
                for n, session in enumerate(sessions):
                    timeout = 0.2 / len(sessions)
                    if hex_view:
                        time.sleep(timeout)
                        data, start = session.raw()
                        fresh = data[max(0, offsets[n] - start) :]
                        offsets[n] = start + len(data)
                        prefix = f"[{session.name}] " if several else ""
                        for row in hexdump(fresh, offsets[n] - len(fresh)):
                            typer.echo(prefix + row)
                        continue
                    for line in session.lines_since(cursors[n], timeout=timeout):
                        cursors[n] = line.id + 1
                        if pattern and not pattern.search(line.text):
                            continue
                        text = line.format(timestamps=timestamps, source=several)
                        typer.secho(text, dim=line.kind != "rx")
                        if file:
                            file.write(line.format(source=several) + "\n")
                            file.flush()
        except KeyboardInterrupt:
            pass


def _print_issue(issue: Issue) -> None:
    found = f"log: {issue.trigger}" if issue.kind == "log" else f"score {issue.score:.2f}"
    typer.secho(
        f"ISSUE #{issue.number}: {issue.pattern_name} ({found}, {issue.log_lines} log lines)",
        fg=typer.colors.RED,
        bold=True,
    )


@app.command()
def watch(
    device: DeviceOption,
    screen: ScreenOption = None,
    log: LogOption = None,
    data_dir: DataDirOption = None,
    interval: Annotated[float, typer.Option(min=0.1, help="Seconds between checks.")] = 0.5,
    cooldown: Annotated[
        float, typer.Option(min=0, help="Seconds before the same pattern can raise again.")
    ] = 60.0,
    duration: Annotated[
        float | None, typer.Option(min=0, help="Stop after this many seconds.")
    ] = None,
    frozen_after: Annotated[
        float,
        typer.Option(
            min=0,
            max=1440,
            metavar="MINUTES",
            help="Also report a screen that has not changed for this many minutes (0: off).",
        ),
    ] = 0,
) -> None:
    """Watch the screen for known-bad screens, a frozen screen, and the logs for trigger
    lines; save each sighting as an issue."""
    root = data_dir or default_data_dir()
    triggers = _trigger_store(data_dir)
    try:
        patterns = PatternStore(root / "patterns")
        active = triggers.enabled()
    except FeatureError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    except TriggerError as e:
        raise _fail(str(e)) from e
    if not patterns.all() and not active and not frozen_after:
        raise _fail(
            "nothing to watch for: add a pattern (tvpilot patterns add VIDEO), "
            "a log trigger (tvpilot triggers add NAME REGEX), or --frozen-after MINUTES",
            EXIT_USAGE,
        )
    if active and not log:
        typer.secho(
            "Log triggers need a log: add --log to check them.", fg=typer.colors.YELLOW, err=True
        )
    issues = IssueStore(root / "issues")
    try:
        with _open_session(device, screen, log or ()) as session:
            if session.screen is None:
                raise _fail("watching needs a screen: use --device sim or --screen", EXIT_USAGE)
            watcher = IssueWatcher(
                session.screen,
                patterns,
                issues,
                logs=lambda: session.logs,
                device=device,
                on_issue=_print_issue,
                press=session.device.press,
                settings=WatchSettings(
                    interval=interval, cooldown=cooldown, frozen_after=frozen_after * 60
                ),
                triggers=triggers,
            )
            names = ", ".join(
                [pattern.name for pattern in patterns.all()]
                + [f"log /{trigger.pattern}/" for trigger in active]
                + ([f"a screen frozen for {frozen_after:g} min"] if frozen_after else [])
            )
            typer.echo(f"Watching for: {names}  (Ctrl+C to stop)")
            typer.echo(f"Issues are saved in {issues.root}")
            deadline = None if duration is None else time.monotonic() + duration
            try:
                while deadline is None or time.monotonic() < deadline:
                    started = time.monotonic()
                    watcher.check(session.screen.capture())
                    time.sleep(max(0.0, interval - (time.monotonic() - started)))
            except KeyboardInterrupt:
                pass
    except (FrameError, FeatureError) as e:
        raise _fail(str(e)) from e


patterns_app = typer.Typer(
    help="Known-bad screens (from videos or images) that watching looks for.",
    no_args_is_help=True,
)
app.add_typer(patterns_app, name="patterns")


def _pattern_store(data_dir: Path | None) -> PatternStore:
    try:
        return PatternStore((data_dir or default_data_dir()) / "patterns")
    except FeatureError as e:
        raise _fail(str(e), EXIT_USAGE) from e


@patterns_app.command("list")
def patterns_list(data_dir: DataDirOption = None) -> None:
    """List the patterns."""
    found = _pattern_store(data_dir).all()
    if not found:
        typer.echo("No patterns yet: add one with tvpilot patterns add VIDEO")
    for pattern in found:
        state = "" if pattern.enabled else "  (off)"
        typer.echo(
            f"{pattern.id}  {pattern.name}  {len(pattern.frames)} frames, "
            f"threshold {pattern.threshold:.2f}{state}"
        )


@patterns_app.command("add")
def patterns_add(
    file: Annotated[Path, typer.Argument(help="A video or an image of the bad screen.")],
    name: Annotated[str, typer.Option("--name", "-n", help="What the problem is called.")],
    threshold: Annotated[
        float, typer.Option(min=0.5, max=1.0, help="Similarity (0.5-1) that counts as a match.")
    ] = 0.9,
    press: Annotated[
        list[str] | None,
        typer.Option(
            "--press",
            help="A remote key to press when it is seen (repeatable), e.g. Play to pause.",
        ),
    ] = None,
    data_dir: DataDirOption = None,
) -> None:
    """Add a pattern from a video (its distinct frames) or an image."""
    if not file.is_file():
        raise _fail(f"no such file: {file}", EXIT_USAGE)
    store = _pattern_store(data_dir)
    try:
        pattern = store.add_file(name, file, keys=press or [])
    except (PatternError, FeatureError) as e:
        raise _fail(str(e)) from e
    if threshold != pattern.threshold:
        pattern = store.update(pattern.id, threshold=threshold)
    typer.echo(f"Added {pattern.id}  {pattern.name}: {len(pattern.frames)} frames")


@patterns_app.command("remove")
def patterns_remove(
    pattern_id: Annotated[str, typer.Argument(help="The id shown by tvpilot patterns list.")],
    data_dir: DataDirOption = None,
) -> None:
    """Delete a pattern."""
    try:
        _pattern_store(data_dir).delete(pattern_id)
    except PatternError as e:
        raise _fail(str(e)) from e
    typer.echo(f"Removed {pattern_id}")


requests_app = typer.Typer(
    help="Feature requests: what TVPilot cannot do yet, and a coding agent to add it.",
    no_args_is_help=True,
)
app.add_typer(requests_app, name="requests")


def _growth(data_dir: Path | None) -> "Growth":
    from tvpilot.web.growth import Growth  # noqa: PLC0415

    return Growth(data_dir or default_data_dir())


def _request_call(action: Callable[[], T]) -> T:
    from tvpilot.growth import RequestError  # noqa: PLC0415

    try:
        return action()
    except RequestError as e:
        raise _fail(str(e), EXIT_USAGE) from e


@requests_app.command("list")
def requests_list(data_dir: DataDirOption = None) -> None:
    """List the feature requests."""
    found = _request_call(_growth(data_dir).store.all)
    if not found:
        typer.echo("No requests yet: the web chat offers to save what it cannot do.")
    for request in found:
        typer.echo(f"{request.id}  [{request.status}]  {request.summary}")


@requests_app.command("add")
def requests_add(
    summary: Annotated[str, typer.Argument(help="What TVPilot should be able to do.")],
    detail: Annotated[str, typer.Option(help="Why it cannot today, and what is needed.")] = "",
    data_dir: DataDirOption = None,
) -> None:
    """Add a feature request."""
    request = _request_call(lambda: _growth(data_dir).store.add(summary, detail))
    typer.echo(f"Added request {request.id}.")


@requests_app.command("remove")
def requests_remove(request_id: str, data_dir: DataDirOption = None) -> None:
    """Delete a feature request."""
    _request_call(lambda: _growth(data_dir).store.remove(request_id))
    typer.echo(f"Removed request {request_id}.")


@requests_app.command("implement")
def requests_implement(
    request_id: str,
    agent: Annotated[str, typer.Option(help="Coding agent: claude or codex.")] = "claude",
    data_dir: DataDirOption = None,
) -> None:
    """Have a coding agent add a request on its own git branch, then run the checks.

    The API key comes from the agent's environment variable (ANTHROPIC_API_KEY for claude,
    OPENAI_API_KEY for codex), or is asked for without echoing it."""
    from tvpilot.growth import AGENTS  # noqa: PLC0415

    known = next((a for a in AGENTS if a.id == agent), None)
    if known is None:
        raise _fail(f"unknown agent {agent!r}: use claude or codex", EXIT_USAGE)
    key = os.environ.get(known.key_env) or typer.prompt(
        f"API key for {known.label} ({known.key_hint})", hide_input=True
    )
    growth = _growth(data_dir)
    _request_call(lambda: growth.implementer.start(request_id, agent, key))
    typer.echo(f"{known.label} is working on request {request_id} (this can take a while)...")
    growth.implementer.wait()
    request = growth.store.get(request_id)
    typer.echo(request.log[-3000:])
    if request.status != "ready":
        raise _fail(f"request {request_id} {request.status}")
    typer.echo(
        f"Ready: read it with `tvpilot requests diff {request_id}`, "
        f"then `tvpilot requests merge {request_id}` or `discard {request_id}`."
    )


@requests_app.command("diff")
def requests_diff(request_id: str, data_dir: DataDirOption = None) -> None:
    """Show the change a coding agent made for a request."""
    typer.echo(_request_call(lambda: _growth(data_dir).implementer.diff(request_id)))


@requests_app.command("merge")
def requests_merge(request_id: str, data_dir: DataDirOption = None) -> None:
    """Merge a ready change into the current branch."""
    _request_call(lambda: _growth(data_dir).implementer.merge(request_id))
    typer.echo(f"Merged request {request_id}. Restart TVPilot to use it.")


@requests_app.command("discard")
def requests_discard(request_id: str, data_dir: DataDirOption = None) -> None:
    """Drop a coding agent's change; the request is open again."""
    _request_call(lambda: _growth(data_dir).implementer.discard(request_id))
    typer.echo(f"Discarded the change for request {request_id}.")


menus_app = typer.Typer(
    help="App menus: scan an app's menus once, then go to an item with every key checked.",
    no_args_is_help=True,
)
app.add_typer(menus_app, name="menus")


def _menu_store(data_dir: Path | None) -> MenuStore:
    return MenuStore((data_dir or default_data_dir()) / "menus")


@menus_app.command("list")
def menus_list(data_dir: DataDirOption = None) -> None:
    """List the apps whose menus are remembered, with their items."""
    found = _menu_store(data_dir).all()
    if not found:
        typer.echo("No menus remembered yet: scan an app with tvpilot menus scan APP")
    for menus in found:
        typer.secho(f"{menus.app_name} ({menus.app_id})", bold=True)
        for menu in menus.menus:
            typer.echo(f"  {menu.side}: " + ", ".join(menu.items))


@menus_app.command("scan")
def menus_scan(
    app_name: Annotated[str, typer.Argument(metavar="APP", help="The app, by name or ID.")],
    device: DeviceOption,
    screen: ScreenOption = None,
    model: ModelOption = None,
    report: ReportOption = None,
    data_dir: DataDirOption = None,
) -> None:
    """Open an app and remember the items of its menus along the top and the left."""
    spec = TestSpec(name=f"Scan {app_name}", steps=[ScanMenusStep(scan_menus=app_name)])
    _execute(spec, device, screen, model, report, data_dir=data_dir)


@menus_app.command("goto")
def menus_goto(
    item: Annotated[str, typer.Argument(help="The menu item, e.g. 'Live Right Now'.")],
    device: DeviceOption,
    app_name: Annotated[
        str | None, typer.Option("--app", help="Open this app first (default: the one in front).")
    ] = None,
    select: Annotated[
        bool, typer.Option("--select/--no-select", help="Open the item and check it opened.")
    ] = True,
    screen: ScreenOption = None,
    model: ModelOption = None,
    report: ReportOption = None,
    data_dir: DataDirOption = None,
) -> None:
    """Walk to a menu item, checking the screen after every key (scans the app first if
    its menus are not remembered)."""
    step = GotoStep(goto=item, app=app_name, select=select)
    _execute(
        TestSpec(name=step.describe(), steps=[step]),
        device,
        screen,
        model,
        report,
        data_dir=data_dir,
    )


@menus_app.command("forget")
def menus_forget(
    app_name: Annotated[str, typer.Argument(metavar="APP", help="The app, by name or ID.")],
    data_dir: DataDirOption = None,
) -> None:
    """Forget an app's menus (they are scanned again when needed)."""
    store = _menu_store(data_dir)
    found = store.find(app_name)
    if found is None:
        raise _fail(f"no menus remembered for {app_name!r}")
    try:
        store.delete(found.app_id)
    except MenuError as e:
        raise _fail(str(e)) from e
    typer.echo(f"Forgot the menus of {found.app_name}")


triggers_app = typer.Typer(
    help="Log triggers: log lines (regular expressions) that raise an issue while watching.",
    no_args_is_help=True,
)
app.add_typer(triggers_app, name="triggers")


def _trigger_store(data_dir: Path | None) -> LogTriggerStore:
    return LogTriggerStore((data_dir or default_data_dir()) / TRIGGERS_FILE)


@triggers_app.command("list")
def triggers_list(data_dir: DataDirOption = None) -> None:
    """List the log triggers."""
    try:
        found = _trigger_store(data_dir).all()
    except TriggerError as e:
        raise _fail(str(e)) from e
    if not found:
        typer.echo('No log triggers yet: add one with tvpilot triggers add NAME "REGEX"')
    for trigger in found:
        state = "" if trigger.enabled else "  (off)"
        typer.echo(f"{trigger.id}  {trigger.name}  /{trigger.pattern}/{state}")


@triggers_app.command("add")
def triggers_add(
    name: Annotated[str, typer.Argument(help="What the problem is called.")],
    pattern: Annotated[
        str, typer.Argument(help="A regular expression, matched case-insensitively.")
    ],
    data_dir: DataDirOption = None,
) -> None:
    """Add a log trigger."""
    try:
        trigger = _trigger_store(data_dir).add(name, pattern)
    except TriggerError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    typer.echo(f"Added {trigger.id}  {trigger.name}")


@triggers_app.command("remove")
def triggers_remove(
    trigger_id: Annotated[str, typer.Argument(help="The id shown by tvpilot triggers list.")],
    data_dir: DataDirOption = None,
) -> None:
    """Delete a log trigger."""
    try:
        _trigger_store(data_dir).delete(trigger_id)
    except TriggerError as e:
        raise _fail(str(e)) from e
    typer.echo(f"Removed {trigger_id}")


commands_app = typer.Typer(
    help="Saved console commands, for tvpilot logs --run and the web UI's Logs tab.",
    no_args_is_help=True,
)
app.add_typer(commands_app, name="commands")


def _command_store(data_dir: Path | None) -> CommandStore:
    return CommandStore((data_dir or default_data_dir()) / COMMANDS_FILE)


@commands_app.command("list")
def commands_list(data_dir: DataDirOption = None) -> None:
    """List the saved commands."""
    try:
        found = _command_store(data_dir).all()
    except CommandError as e:
        raise _fail(str(e)) from e
    if not found:
        typer.echo('No saved commands yet: add one with tvpilot commands add NAME "TEXT"')
    for command in found:
        typer.echo(f"{command.name}:  " + " ⏎ ".join(command.lines))


@commands_app.command("add")
def commands_add(
    name: Annotated[str, typer.Argument(help="What to call it.")],
    text: Annotated[str, typer.Argument(help="The line to send; several lines are sent in order.")],
    data_dir: DataDirOption = None,
) -> None:
    """Save a command (or change the one with that name)."""
    try:
        _command_store(data_dir).save(checked(name, text))
    except CommandError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    typer.echo(f"Saved {name.strip()}")


@commands_app.command("remove")
def commands_remove(
    name: Annotated[str, typer.Argument(help="The name shown by tvpilot commands list.")],
    data_dir: DataDirOption = None,
) -> None:
    """Delete a saved command."""
    try:
        _command_store(data_dir).delete(name)
    except CommandError as e:
        raise _fail(str(e)) from e
    typer.echo(f"Removed {name}")


@app.command()
def screenshot(
    device: DeviceOption,
    screen: ScreenOption = None,
    output: Annotated[Path, typer.Option("--output", "-o", help="Image file to write.")] = Path(
        "screenshot.png"
    ),
) -> None:
    """Save the current TV picture."""
    try:
        with _open_session(device, screen) as session:
            if session.screen is None:
                raise _fail("no screen source: use --device sim or --screen", EXIT_USAGE)
            session.screen.capture().save(output)
    except (FrameError, OSError, ValueError) as e:
        raise _fail(str(e)) from e
    typer.echo(f"Saved {output}")


@app.command()
def cameras(
    save: Annotated[
        Path | None,
        typer.Option(help="Also save a picture from each camera into this directory."),
    ] = None,
) -> None:
    """List the capture cards (and other cameras) on this computer, for --screen."""
    try:
        found = list_cameras()
    except FrameError as e:
        raise _fail(str(e)) from e
    if not found:
        raise _fail(f"no camera opens (tried indexes 0-{MAX_CAMERAS - 1})")
    if save:
        save.mkdir(parents=True, exist_ok=True)
    for camera in found:
        line = f"{camera.index}  {camera.backend:<7} {camera.preview.width}x{camera.preview.height}"
        if is_blank(camera.preview):
            line += "  (black: no signal?)"
        if save:
            path = save / f"camera-{camera.index}.jpg"
            camera.preview.convert("RGB").save(path)
            line += f"  {path}"
        typer.echo(line)


camera_app = typer.Typer(
    help="Adjust a camera's picture: exposure, gain, white balance, sharpness (Linux).",
    no_args_is_help=True,
)
app.add_typer(camera_app, name="camera")

CameraArgument = Annotated[int, typer.Argument(min=0, help="Camera index (see: tvpilot cameras).")]


def _print_controls(controls: list[Control]) -> None:
    for c in controls:
        if c.kind == "menu":
            allowed = ", ".join(f"{value}={label}" for value, label in c.options.items())
        else:
            allowed = f"{c.minimum}-{c.maximum}"
        line = f"{c.name:<27} {c.value:>6}  ({allowed}; default {c.default})"
        typer.echo(line if c.active else f"{line}  automatic")


@camera_app.command("show")
def camera_show(index: CameraArgument = 0) -> None:
    """Show a camera's settings and what they can be."""
    try:
        with _camera_settings().open_controls(index) as controls:
            _print_controls(controls.all())
    except ControlError as e:
        raise _fail(str(e)) from e


@camera_app.command("set")
def camera_set(
    values: Annotated[
        list[str], typer.Argument(help="NAME=VALUE, e.g. auto_exposure=1 sharpness=160.")
    ],
    index: Annotated[int, typer.Option("--camera", min=0, help="Camera index.")] = 0,
    data_dir: DataDirOption = None,
) -> None:
    """Change settings. They are remembered and put back whenever the camera is opened."""
    wanted: dict[str, int] = {}
    for item in values:
        name, _, number = item.partition("=")
        try:
            wanted[name.strip()] = int(number)
        except ValueError:
            raise _fail(f"use NAME=NUMBER, not {item!r}", EXIT_USAGE) from None
    try:
        _print_controls(_camera_settings(data_dir).set(index, wanted))
    except ControlError as e:
        raise _fail(str(e)) from e


@camera_app.command("reset")
def camera_reset(index: CameraArgument = 0, data_dir: DataDirOption = None) -> None:
    """Go back to the camera's own defaults and forget the remembered settings."""
    try:
        _print_controls(_camera_settings(data_dir).reset(index))
    except ControlError as e:
        raise _fail(str(e)) from e


@app.command()
def press(
    keys: Annotated[list[str], typer.Argument(help="Keys to press in order, e.g. Home Down.")],
    device: DeviceOption,
) -> None:
    """Press one or more remote keys."""
    try:
        with _open_session(device) as session:
            for key in keys:
                session.device.press(key)
    except (DeviceError, ValueError) as e:
        raise _fail(str(e)) from e


@app.command()
def apps(device: DeviceOption) -> None:
    """List installed apps."""
    try:
        with _open_session(device) as session:
            installed = session.device.apps()
    except DeviceError as e:
        raise _fail(str(e)) from e
    for item in installed:
        typer.echo(f"{item.id:>8}  {item.name}")


@app.command()
def info(device: DeviceOption) -> None:
    """Show device information."""
    try:
        with _open_session(device) as session:
            details = session.device.info()
    except DeviceError as e:
        raise _fail(str(e)) from e
    for label, value in (
        ("Name", details.name),
        ("Model", details.model),
        ("Serial", details.serial),
        ("Software", details.software_version),
        ("Power", details.power_mode),
    ):
        typer.echo(f"{label:<9} {value}")


@app.command("discover")
def discover_command(
    timeout: Annotated[float, typer.Option(help="Seconds to wait for replies.")] = 3.0,
) -> None:
    """Find Roku devices on the local network."""
    devices = discover(timeout)
    if not devices:
        raise _fail("no Roku devices found")
    for found in devices:
        typer.echo(f"{found.host}:{found.port}  {found.usn}")


@app.command()
def sim(
    host: Annotated[str, typer.Option(help="Address to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = ECP_PORT,
) -> None:
    """Run the simulated TV as a standalone ECP server."""
    server = SimulatorServer(SimulatedTV(load_time=SIM_LOAD_TIME), host=host, port=port)
    address = f"{server.host}:{server.port}"
    typer.echo(f"Simulated TV listening on http://{address}  (Ctrl+C to stop)")
    typer.echo(f"Try: tvpilot apps --device {address}")
    typer.echo(f"Screen for AI steps: --screen http://{address}/sim/screenshot.png")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("Stopped.")


@app.command()
def doctor() -> None:
    """Check the local environment."""
    typer.echo(f"tvpilot {__version__}: OK")
