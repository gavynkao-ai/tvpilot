"""Entry point of the stand-alone TVPilot executable.

Started without arguments (a double-click), it opens the web UI. The folder holding the
executable is the working folder: specs live in `specs/` there (seeded with the examples on
first start), and a `.env` there configures the model. `TVPILOT_DEVICE` picks the TV; the
simulator is the default. With arguments it is the full `tvpilot` CLI.
"""

import ctypes
import os
import shutil
import sys
import traceback
from pathlib import Path

from dotenv import load_dotenv

SPECS_DIR = "specs"


def _home() -> Path:
    """The folder of the executable, or of this script when run from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _bundled_examples() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "examples" / "specs"


def _seed_specs(specs: Path) -> None:
    if specs.exists():
        return
    examples = _bundled_examples()
    if examples.is_dir():
        shutil.copytree(examples, specs)
    else:
        specs.mkdir(parents=True)


def _cli() -> None:
    from tvpilot.cli import app  # noqa: PLC0415 - inside main's error handling

    app(prog_name="tvpilot")


def _serve_from_home() -> None:
    from tvpilot.cli import SIM, _serve  # noqa: PLC0415 - inside main's error handling

    home = _home()
    os.chdir(home)  # .env, reports, and recordings sit next to the executable
    _seed_specs(home / SPECS_DIR)
    load_dotenv(home / ".env")
    device = os.environ.get("TVPILOT_DEVICE", SIM)
    # Call the serve logic directly, not the CLI: click's Windows console handling breaks
    # pywebview's message loop, so the desktop window must not go through Typer.
    _serve(
        device=device,
        screen=None,
        model=None,
        specs=Path(SPECS_DIR),
        host="127.0.0.1",
        port=8000,
        open_browser=False,
        window=True,
        log=None,
        log_dir=None,
        data_dir=None,
        watch=False,
        quiet=True,
    )


def _report_error(exc: BaseException) -> None:
    """Save the crash where the user can find it and say so in a message box.

    In a windowed program there is no console to read a traceback from; ctypes keeps this
    dependency-free (no extra GUI toolkit inside the executable)."""
    log = _home() / "tvpilot-error.log"
    try:
        with log.open("w", encoding="utf-8") as out:
            traceback.print_exc(file=out)
    except OSError:
        pass
    ctypes.windll.user32.MessageBoxW(
        0,
        f"TVPilot stopped with an error.\nDetails are in {log.name} next to the program.",
        "TVPilot",
        0x10,  # MB_ICONERROR
    )


def _guard_streams() -> None:
    """Give a windowed (no-console) program real stdout/stderr sinks.

    Without a console PyInstaller leaves sys.stdout/sys.stderr as None, and libraries that
    log while shutting down (uvicorn's asyncio loop reports the WebView connections it drops
    when the window closes) then raise trying to print — masking a clean exit as a crash.
    """
    if sys.stdout is None or sys.stderr is None:
        sink = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - lives as long as we do
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink


def main() -> None:
    _guard_streams()
    if len(sys.argv) > 1:
        _cli()
        return
    # Double-clicked: show the UI in a window (no console is attached, so errors go to a
    # log file and a message box instead).
    try:
        _serve_from_home()
    except KeyboardInterrupt:
        sys.exit(0)
    except SystemExit as stop:
        sys.exit(0 if stop.code in (0, None) else stop.code)
    except BaseException as exc:
        _report_error(exc)
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
