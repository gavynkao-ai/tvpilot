"""Build the stand-alone TVPilot executable with PyInstaller.

    uv run --group build --all-extras python packaging/build.py

The result is `dist/tvpilot.exe` (`dist/tvpilot` on macOS and Linux). It bundles the web UI,
the example specs, and whatever optional extras are installed (capture card, serial, SSH).
PyInstaller cannot cross-compile: build on the system the executable is for.
"""

import importlib.util
import os
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
OPTIONAL = ("cv2", "serial", "paramiko")  # the capture, serial, and ssh extras


def main() -> None:
    sep = os.pathsep  # PyInstaller's SOURCE:DEST separator is ';' on Windows
    args = [
        str(ROOT / "packaging" / "launcher.py"),
        "--name=tvpilot",
        "--onefile",
        "--noconsole",  # a windowed program: double-click opens the TVPilot window
        "--noconfirm",
        "--clean",
        f"--distpath={ROOT / 'dist'}",
        f"--workpath={ROOT / 'build'}",
        f"--specpath={ROOT / 'build'}",
        f"--paths={ROOT / 'src'}",
        f"--add-data={ROOT / 'src' / 'tvpilot' / 'web' / 'static'}{sep}tvpilot/web/static",
        f"--add-data={ROOT / 'examples' / 'specs'}{sep}examples/specs",
        "--copy-metadata=tvpilot",  # tvpilot.__version__ reads it
        # Modules imported inside functions or by name (uvicorn picks its protocols at run time).
        "--collect-submodules=tvpilot",
        "--collect-submodules=uvicorn",
        "--collect-submodules=websockets",
    ]
    if importlib.util.find_spec("webview"):  # the desktop window (GUI_EXTRA / --window)
        args += ["--collect-submodules=webview", "--collect-submodules=clr_loader"]
    else:
        print("note: pywebview is not installed, so the executable opens the browser instead")
    for module in OPTIONAL:
        if importlib.util.find_spec(module):
            args.append(f"--hidden-import={module}")
        else:
            print(f"note: {module} is not installed, so the executable will not include it")
    PyInstaller.__main__.run(args)


if __name__ == "__main__":
    sys.exit(main())
