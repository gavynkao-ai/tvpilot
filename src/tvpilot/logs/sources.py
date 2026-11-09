"""Log sources written as one string, for the command line and the web UI.

=========================================  ============================================
``serial:/dev/ttyUSB0`` or ``/dev/ttyUSB0``  UART, 115200 baud
``serial:COM3?baud=921600``                  UART at another speed (``COM3`` alone works)
``serial:COM3?bits=7&parity=E&stop=2``       other framing (default 8N1)
``serial:COM3?flow=rtscts``                  flow control: rtscts, xonxoff, or dsrdtr
``telnet://192.168.1.20``                    Telnet, port 23
``telnet://192.168.1.20:8085``               another port (e.g. a Roku debug console)
``ssh://root@192.168.1.20``                  an SSH shell
``ssh://root@host:2222?cmd=logcat``          one command's output over SSH
=========================================  ============================================

SSH options: ``cmd`` (command to run instead of a shell), ``key`` (private key file), and
``hostkey=accept`` (trust a host that is not in ``known_hosts``). The password comes from the
``password`` argument or ``TVPILOT_SSH_PASSWORD``; passwords in the URL work but end up in
your shell history.
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

from tvpilot.logs.transports import (
    LogError,
    SerialSettings,
    SerialTransport,
    SSHTransport,
    TelnetTransport,
    Transport,
)

DEFAULT_BAUD = 115200
SERIAL_OPTIONS = ("baud", "bits", "parity", "stop", "flow")
_WINDOWS_PORT = re.compile(r"^COM\d+$", re.IGNORECASE)


def parse_source(
    text: str, *, password: str | None = None, env: Mapping[str, str] | None = None
) -> Transport:
    """Build the transport a source string describes.

    Raises:
        LogError: if the string is not a source this understands.
    """
    env = os.environ if env is None else env
    text = text.strip()
    if text.startswith("/dev/") or _WINDOWS_PORT.match(text):
        return SerialTransport(text, DEFAULT_BAUD)
    if text.startswith("serial:"):
        return _serial(text)
    parts = urlsplit(text)
    options = {key: values[-1] for key, values in parse_qs(parts.query).items()}
    try:
        port = parts.port
    except ValueError as e:
        raise LogError(f"invalid port in {text!r}") from e
    if parts.scheme in ("telnet", "tcp"):
        if not parts.hostname:
            raise LogError(f"{text!r} needs a host: telnet://HOST[:PORT]")
        return TelnetTransport(parts.hostname, port or 23)
    if parts.scheme == "ssh":
        if not parts.hostname:
            raise LogError(f"{text!r} needs a host: ssh://[USER@]HOST[:PORT]")
        unknown = set(options) - {"cmd", "key", "hostkey"}
        if unknown:
            raise LogError(f"unknown SSH option {sorted(unknown)[0]!r}: use cmd, key, or hostkey")
        return SSHTransport(
            parts.hostname,
            port or 22,
            user=unquote(parts.username) if parts.username else None,
            password=password
            or (unquote(parts.password) if parts.password else None)
            or env.get("TVPILOT_SSH_PASSWORD")
            or None,
            key_file=options.get("key"),
            command=options.get("cmd"),
            accept_unknown_host=options.get("hostkey") == "accept",
        )
    raise LogError(
        f"unknown log source {text!r}: use serial:PORT, telnet://HOST[:PORT], "
        "or ssh://[USER@]HOST[:PORT]"
    )


def _serial(text: str) -> SerialTransport:
    rest = text.removeprefix("serial:")
    if rest.startswith("//"):
        rest = rest[2:]  # serial://COM3 → COM3, serial:///dev/ttyUSB0 → /dev/ttyUSB0
    port, _, query = rest.partition("?")
    if not port:
        raise LogError(f"{text!r} needs a port: serial:/dev/ttyUSB0 or serial:COM3")
    options = {key: values[-1] for key, values in parse_qs(query).items()}
    unknown = set(options) - set(SERIAL_OPTIONS)
    if unknown:
        raise LogError(
            f"unknown serial option {sorted(unknown)[0]!r}: use {', '.join(SERIAL_OPTIONS)}"
        )
    try:
        baud = int(options.get("baud", DEFAULT_BAUD))
    except ValueError as e:
        raise LogError(f"invalid baud rate in {text!r}") from e
    try:
        bits = int(options.get("bits", "8"))
        stop = float(options.get("stop", "1"))
    except ValueError as e:
        raise LogError(f"invalid data or stop bits in {text!r}") from e
    settings = SerialSettings(
        baud=baud,
        bits=bits,
        parity=options.get("parity", "N").upper()[:1] or "N",
        stop=stop,
        flow=options.get("flow", "none").lower(),
    )
    return SerialTransport(port, settings=settings)


@dataclass(frozen=True)
class SerialPort:
    device: str
    description: str


def list_serial_ports() -> list[SerialPort]:
    """Serial ports on this computer (empty if pyserial is not installed)."""
    try:
        from serial.tools import list_ports  # noqa: PLC0415 - optional dependency
    except ImportError:
        return []
    return [
        SerialPort(port.device, port.description if port.description != "n/a" else "")
        for port in sorted(list_ports.comports(), key=lambda port: port.device)
    ]
