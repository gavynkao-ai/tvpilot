"""Command-line entry point: ``tvpilot``."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from tvpilot import __version__
from tvpilot.devices import DeviceError, RokuDevice, TVDevice
from tvpilot.devices.discovery import discover
from tvpilot.devices.roku import ECP_PORT
from tvpilot.devices.simulator import SimulatorServer
from tvpilot.spec import Runner, SpecError, StepResult, StepStatus, load_spec

SIM = "sim"
EXIT_FAILED = 1
EXIT_USAGE = 2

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

_STATUS_STYLE = {
    StepStatus.PASSED: ("PASS", typer.colors.GREEN),
    StepStatus.FAILED: ("FAIL", typer.colors.RED),
    StepStatus.SKIPPED: ("SKIP", typer.colors.YELLOW),
}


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


def _split_address(address: str) -> tuple[str, int]:
    host, sep, port = address.rpartition(":")
    if sep and port.isdigit():
        return host, int(port)
    return address, ECP_PORT


@contextmanager
def _open_device(target: str) -> Iterator[TVDevice]:
    if target == SIM:
        with SimulatorServer() as server, RokuDevice(server.host, port=server.port) as device:
            yield device
    else:
        host, port = _split_address(target)
        with RokuDevice(host, port=port) as device:
            yield device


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


@app.command()
def run(
    spec_file: Annotated[Path, typer.Argument(help="YAML test spec to run.")],
    device: DeviceOption,
) -> None:
    """Run a test spec."""
    try:
        spec = load_spec(spec_file)
    except SpecError as e:
        raise _fail(str(e), EXIT_USAGE) from e

    typer.secho(spec.name, bold=True)
    with _open_device(device) as tv:
        result = Runner(tv, on_step=_print_step).run(spec)

    passed = sum(step.status is StepStatus.PASSED for step in result.steps)
    summary = f"{passed}/{len(result.steps)} steps passed in {result.duration:.2f}s"
    if result.passed:
        typer.secho(summary, fg=typer.colors.GREEN)
    else:
        typer.secho(summary, fg=typer.colors.RED)
        raise typer.Exit(EXIT_FAILED)


@app.command()
def press(
    keys: Annotated[list[str], typer.Argument(help="Keys to press in order, e.g. Home Down.")],
    device: DeviceOption,
) -> None:
    """Press one or more remote keys."""
    try:
        with _open_device(device) as tv:
            for key in keys:
                tv.press(key)
    except (DeviceError, ValueError) as e:
        raise _fail(str(e)) from e


@app.command()
def apps(device: DeviceOption) -> None:
    """List installed apps."""
    try:
        with _open_device(device) as tv:
            installed = tv.apps()
    except DeviceError as e:
        raise _fail(str(e)) from e
    for item in installed:
        typer.echo(f"{item.id:>8}  {item.name}")


@app.command()
def info(device: DeviceOption) -> None:
    """Show device information."""
    try:
        with _open_device(device) as tv:
            details = tv.info()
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
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("Stopped.")


@app.command()
def doctor() -> None:
    """Check the local environment."""
    typer.echo(f"tvpilot {__version__}: OK")
