"""Find Roku devices on the local network with SSDP."""

import socket
import time
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from tvpilot.devices.roku import ECP_PORT

SSDP_ADDRESS = ("239.255.255.250", 1900)
SEARCH_REQUEST = (
    b"M-SEARCH * HTTP/1.1\r\n"
    b"HOST: 239.255.255.250:1900\r\n"
    b'MAN: "ssdp:discover"\r\n'
    b"ST: roku:ecp\r\n"
    b"MX: 2\r\n"
    b"\r\n"
)


@dataclass(frozen=True)
class DiscoveredDevice:
    host: str
    port: int
    usn: str


class _UDPSocket(Protocol):
    def settimeout(self, value: float | None, /) -> None: ...
    def sendto(self, data: bytes, address: tuple[str, int], /) -> int: ...
    def recvfrom(self, bufsize: int, /) -> tuple[bytes, object]: ...
    def close(self) -> None: ...


def parse_response(data: bytes) -> DiscoveredDevice | None:
    """Parse one SSDP response; return ``None`` if it is not from a Roku."""
    lines = data.decode("utf-8", errors="replace").splitlines()
    if not lines or not lines[0].upper().startswith("HTTP/1.1 200"):
        return None

    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()

    if "roku:ecp" not in headers.get("st", "").lower():
        return None
    location = urlsplit(headers.get("location", ""))
    if not location.hostname:
        return None
    return DiscoveredDevice(location.hostname, location.port or ECP_PORT, headers.get("usn", ""))


def discover(timeout: float = 3.0, *, sock: _UDPSocket | None = None) -> list[DiscoveredDevice]:
    """Broadcast an SSDP search and collect Roku replies until ``timeout`` seconds pass."""
    udp = sock or socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    found: dict[str, DiscoveredDevice] = {}
    try:
        udp.sendto(SEARCH_REQUEST, SSDP_ADDRESS)
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            udp.settimeout(remaining)
            try:
                data, _ = udp.recvfrom(4096)
            except TimeoutError:
                break
            device = parse_response(data)
            if device:
                found.setdefault(device.host, device)
    finally:
        udp.close()
    return sorted(found.values(), key=lambda device: device.host)
