"""Command-line entry point: ``tvpilot``."""

from typing import Annotated

import typer

from tvpilot import __version__

app = typer.Typer(
    name="tvpilot",
    help="An LLM vision agent for Smart TV UI testing.",
    no_args_is_help=True,
)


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


@app.command()
def doctor() -> None:
    """Check the local environment."""
    typer.echo(f"tvpilot {__version__}: OK")
