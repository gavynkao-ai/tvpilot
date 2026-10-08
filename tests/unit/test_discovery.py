import pytest

from tvpilot.devices.discovery import (
    SEARCH_REQUEST,
    SSDP_ADDRESS,
    DiscoveredDevice,
    discover,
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
