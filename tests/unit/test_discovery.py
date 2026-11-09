import socket

import pytest

from tvpilot.devices.discovery import (
    SEARCH_REQUEST,
    SSDP_ADDRESS,
    DiscoveredDevice,
    discover,
    local_addresses,
    parse_response,
)


def _response(host: str, *, st: str = "roku:ecp", status: str = "200 OK") -> bytes:
    return (
        f"HTTP/1.1 {status}\r\n"
        "Cache-Control: max-age=3600\r\n"
        f"ST: {st}\r\n"
        f"Location: http://{host}:8060/\r\n"
        f"USN: uuid:roku:ecp:SERIAL-{host}\r\n"
        "\r\n"
    ).encode()


class FakeSocket:
    def __init__(self, replies: list[bytes]) -> None:
        self.replies = list(replies)
        self.sent: list[tuple[bytes, tuple[str, int]]] = []
        self.closed = False

    def settimeout(self, value: float | None, /) -> None:
        pass

    def sendto(self, data: bytes, address: tuple[str, int], /) -> int:
        self.sent.append((data, address))
        return len(data)

    def recvfrom(self, bufsize: int, /) -> tuple[bytes, object]:
        if not self.replies:
            raise TimeoutError
        return self.replies.pop(0), ("0.0.0.0", 1900)

    def close(self) -> None:
        self.closed = True


def test_parse_roku_response() -> None:
    assert parse_response(_response("192.168.1.20")) == DiscoveredDevice(
        "192.168.1.20", 8060, "uuid:roku:ecp:SERIAL-192.168.1.20"
    )


@pytest.mark.parametrize(
    "data",
    [
        b"",
        _response("10.0.0.2", st="urn:dial-multiscreen-org:service:dial:1"),
        _response("10.0.0.2", status="404 Not Found"),
        b"HTTP/1.1 200 OK\r\nST: roku:ecp\r\n\r\n",  # no Location
    ],
)
def test_parse_ignores_non_roku_replies(data: bytes) -> None:
    assert parse_response(data) is None


def test_discover_sends_search_and_deduplicates() -> None:
    sock = FakeSocket(
        [
            _response("10.0.0.9"),
            _response("10.0.0.3"),
            _response("10.0.0.9"),
            _response("10.0.0.5", st="other"),
        ]
    )
    devices = discover(timeout=5, sock=sock)
    assert [device.host for device in devices] == ["10.0.0.3", "10.0.0.9"]
    assert sock.sent == [(SEARCH_REQUEST, SSDP_ADDRESS)]
    assert sock.closed


def test_discover_searches_every_interface() -> None:
    """A computer on a VPN and the TV's network: the TV answers only on its own network."""
    replies = {
        None: [],  # the default route goes out through the VPN
        "10.221.0.5": [],
        "192.168.68.10": [_response("192.168.68.57"), _response("192.168.68.60")],
    }
    opened: dict[str | None, FakeSocket] = {}

    def open_socket(address: str | None) -> FakeSocket:
        if address == "172.16.0.1":
            raise OSError("no such interface")
        opened[address] = FakeSocket(replies[address])
        return opened[address]

    addresses = ["10.221.0.5", "172.16.0.1", "192.168.68.10"]
    devices = discover(timeout=5, addresses=addresses, open_socket=open_socket)
    assert [device.host for device in devices] == ["192.168.68.57", "192.168.68.60"]
    assert set(opened) == {None, "10.221.0.5", "192.168.68.10"}
    assert all(sock.closed and len(sock.sent) == 1 for sock in opened.values())


def test_an_interface_that_cannot_send_is_skipped() -> None:
    class Unreachable(FakeSocket):
        def sendto(self, data: bytes, address: tuple[str, int], /) -> int:
            raise OSError("network is unreachable")

    sockets = {None: Unreachable([]), "192.168.1.2": FakeSocket([_response("192.168.1.20")])}
    devices = discover(timeout=5, addresses=["192.168.1.2"], open_socket=sockets.__getitem__)
    assert [device.host for device in devices] == ["192.168.1.20"]
    assert sockets[None].closed


def test_local_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    infos = [(2, 2, 17, "", (address, 0)) for address in ("127.0.0.1", "169.254.3.4", "10.0.0.2")]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args: infos * 2)
    assert local_addresses() == ["10.0.0.2"]

    def fail(*args: object) -> None:
        raise OSError("no name")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert local_addresses() == []
