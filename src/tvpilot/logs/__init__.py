"""Debug logs from the TV: UART (serial), Telnet, and SSH consoles."""

from tvpilot.logs.session import LineKind, LogLine, LogSession, SessionStatus
from tvpilot.logs.sources import SerialPort, list_serial_ports, parse_source
from tvpilot.logs.transports import (
    LogError,
    SerialTransport,
    SSHTransport,
    TelnetTransport,
    Transport,
)

__all__ = [
    "LineKind",
    "LogError",
    "LogLine",
    "LogSession",
    "SSHTransport",
    "SerialPort",
    "SerialTransport",
    "SessionStatus",
    "TelnetTransport",
    "Transport",
    "list_serial_ports",
    "parse_source",
]
