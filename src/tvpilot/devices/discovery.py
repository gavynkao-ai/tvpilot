"""Find Roku devices on the local network with SSDP.

The search goes out on every network interface: a computer on a VPN as well as the TV's network
would otherwise send it only where the default route points, and hear nothing.
"""

import socket
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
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


def local_addresses() -> list[str]:
    """This computer's IPv4 addresses, without loopback and link-local ones."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    addresses = {str(info[4][0]) for info in infos}
    return sorted(a for a in addresses if not a.startswith(("127.", "169.254.")))


def _socket_on(address: str | None) -> _UDPSocket:
    """A UDP socket whose multicast goes out on the interface with ``address`` (None: default)."""
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    if address is not None:
        try:
            udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
            udp.bind((address, 0))
        except OSError:
            udp.close()
            raise
    return udp


def discover(
    timeout: float = 3.0,
    *,
    sock: _UDPSocket | None = None,
    addresses: Sequence[str] | None = None,
    open_socket: Callable[[str | None], _UDPSocket] = _socket_on,
) -> list[DiscoveredDevice]:
    """Send an SSDP search and collect Roku replies until ``timeout`` seconds pass.

    With ``sock`` the search uses that socket only; otherwise it goes out on each of
    ``addresses`` (default: :func:`local_addresses`) at once, and on the default interface.
    """
    if sock is not None:
        return _search(sock, timeout)
    sockets = []
    for address in [None, *(local_addresses() if addresses is None else addresses)]:
        try:
            sockets.append(open_socket(address))
        except OSError:
            continue  # an interface that is going away, or has no multicast
    found: dict[str, DiscoveredDevice] = {}
    with ThreadPoolExecutor(max_workers=max(1, len(sockets))) as pool:
        for devices in pool.map(lambda udp: _search(udp, timeout), sockets):
            for device in devices:
                found.setdefault(device.host, device)
    return sorted(found.values(), key=lambda device: device.host)


def _search(udp: _UDPSocket, timeout: float) -> list[DiscoveredDevice]:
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
    except OSError:
        pass  # this interface cannot reach the network (others may)
    finally:
        udp.close()
    return sorted(found.values(), key=lambda device: device.host)
