"""Command-line entry point: ``tvpilot``."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from dotenv import find_dotenv, load_dotenv

from tvpilot import __version__
from tvpilot.agent import AgentTurn, VisionAgent
from tvpilot.devices import DeviceError, RokuDevice, TVDevice
from tvpilot.devices.discovery import discover
from tvpilot.devices.roku import ECP_PORT
from tvpilot.devices.simulator import SimulatorServer
from tvpilot.llm.config import SETUP_HINT, load_model
from tvpilot.report import write_report
from tvpilot.spec import Runner, SpecError, StepResult, StepStatus, TestSpec, load_spec
from tvpilot.spec.models import GoalStep
from tvpilot.video import FrameError, FrameSource, SimulatorFrameSource, URLFrameSource
from tvpilot.video.capture import CaptureCardSource

SIM = "sim"
EXIT_FAILED = 1
EXIT_USAGE = 2
TURN_PREVIEW_CHARS = 90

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


def _split_address(address: str) -> tuple[str, int]:
    host, sep, port = address.rpartition(":")
    if sep and port.isdigit():
        return host, int(port)
    return address, ECP_PORT


def _open_screen(value: str, stack: ExitStack) -> FrameSource:
    if value.isdigit():
        card = CaptureCardSource(int(value))
        stack.callback(card.close)
        return card
    if value.startswith(("http://", "https://")):
        url_source = URLFrameSource(value)
        stack.callback(url_source.close)
        return url_source
    raise FrameError(f"--screen must be a capture card index or an http(s) URL, not {value!r}")


@contextmanager
def _open_session(target: str, screen: str | None = None) -> Iterator[_Session]:
    with ExitStack() as stack:
        source: FrameSource | None = None
        if target == SIM:
            server = stack.enter_context(SimulatorServer())
            device = stack.enter_context(RokuDevice(server.host, port=server.port))
            source = SimulatorFrameSource(server.tv)
        else:
            host, port = _split_address(target)
            device = stack.enter_context(RokuDevice(host, port=port))
        if screen:
            source = _open_screen(screen, stack)
        yield _Session(device, source)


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


def _print_turn(turn: AgentTurn) -> None:
    seen = turn.observation.replace("\n", " ")
    if len(seen) > TURN_PREVIEW_CHARS:
        seen = seen[: TURN_PREVIEW_CHARS - 1] + "…"
    action = typer.style(turn.action, fg=typer.colors.CYAN)
    timing = typer.style(f"({turn.duration:.1f}s)", dim=True)
    typer.echo(f"          · turn {turn.index}: {action} {timing}  {typer.style(seen, dim=True)}")


def _print_retry(delay: float, reason: str) -> None:
    typer.secho(f"          … waiting {delay:.0f}s to retry ({reason})", fg=typer.colors.YELLOW)


def _execute(
    spec: TestSpec, device: str, screen: str | None, model_name: str | None, report: Path | None
) -> None:
    model = None
    if spec.needs_vision:
        model = load_model(model=model_name)
        if model is None:
            raise _fail(f"this spec has AI steps: {SETUP_HINT}", EXIT_USAGE)
        model.on_retry = _print_retry

    try:
        with _open_session(device, screen) as session:
            agent = None
            if model is not None:
                if session.screen is None:
                    raise _fail(
                        "AI steps need to see the screen: use --device sim, or --screen with a "
                        "capture card index or a screenshot URL",
                        EXIT_USAGE,
                    )
                agent = VisionAgent(session.device, session.screen, model, on_turn=_print_turn)
            typer.secho(spec.name, bold=True)
            runner = Runner(session.device, agent=agent, screen=session.screen, on_step=_print_step)
            result = runner.run(spec)
    except FrameError as e:
        raise _fail(str(e)) from e
    finally:
        if model is not None:
            model.close()

    passed = sum(step.status is StepStatus.PASSED for step in result.steps)
    summary = f"{passed}/{len(result.steps)} steps passed in {result.duration:.2f}s"
    if result.usage.total:
        summary += f", {result.usage.total:,} tokens"
    typer.secho(summary, fg=typer.colors.GREEN if result.passed else typer.colors.RED)
    if report:
        write_report(report, result, device=device, model=model.name if model else "")
        typer.echo(f"Report: {report}")
    if not result.passed:
        raise typer.Exit(EXIT_FAILED)


@app.command()
def run(
    spec_file: Annotated[Path, typer.Argument(help="YAML test spec to run.")],
    device: DeviceOption,
    screen: ScreenOption = None,
    model: ModelOption = None,
    report: ReportOption = None,
) -> None:
    """Run a test spec."""
    try:
        spec = load_spec(spec_file)
    except SpecError as e:
        raise _fail(str(e), EXIT_USAGE) from e
    _execute(spec, device, screen, model, report)


@app.command()
def goal(
    text: Annotated[str, typer.Argument(help="What to achieve, e.g. 'Open Settings > Display'.")],
    device: DeviceOption,
    screen: ScreenOption = None,
    model: ModelOption = None,
    report: ReportOption = None,
    max_steps: Annotated[int, typer.Option(min=1, max=100, help="Max agent turns.")] = 15,
) -> None:
    """Let the vision agent reach a goal on the TV."""
    spec = TestSpec(name=f"Goal: {text}", steps=[GoalStep(goal=text, max_steps=max_steps)])
    _execute(spec, device, screen, model, report)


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
    server = SimulatorServer(host=host, port=port)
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
