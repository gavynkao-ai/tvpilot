"""Debug logs from the TV: UART (serial), Telnet, and SSH consoles."""

from tvpilot.logs.commands import Command, CommandError, CommandStore, send_command
from tvpilot.logs.digest import Keywords, LogDigest
from tvpilot.logs.session import LineKind, LogLine, LogSession, SessionStatus
from tvpilot.logs.sources import SerialPort, list_serial_ports, parse_source
from tvpilot.logs.transports import (
    LogError,
    SerialSettings,
    SerialTransport,
    SSHTransport,
    TelnetTransport,
    Transport,
)

__all__ = [
    "Command",
    "CommandError",
    "CommandStore",
    "Keywords",
    "LineKind",
    "LogDigest",
    "LogError",
    "LogLine",
    "LogSession",
    "SSHTransport",
    "SerialPort",
    "SerialSettings",
    "SerialTransport",
    "SessionStatus",
    "TelnetTransport",
    "Transport",
    "list_serial_ports",
    "parse_source",
    "send_command",
]
