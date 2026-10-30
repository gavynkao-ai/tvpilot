"""Roku driver using the External Control Protocol (ECP).

Reference: https://developer.roku.com/docs/developer-program/dev-tools/external-control-api.md
"""

import time
from collections.abc import Callable, Sequence
from types import TracebackType
from typing import Self
from urllib.parse import quote
from xml.etree import ElementTree as ET

import httpx

from tvpilot.devices.base import App, DeviceError, DeviceInfo
from tvpilot.devices.keys import LITERAL_PREFIX, literal_keys, normalize_key

ECP_PORT = 8060
CONNECT_TIMEOUT = 3.0
# Right after a Home keypress or an app launch a Roku TV may refuse or drop connections for a
# few seconds while it reloads. Requests that never reached the TV are sent again after these
# pauses; a keypress whose answer timed out is not, since the TV may have acted on it.
RETRY_DELAYS = (0.5, 1.0, 2.0, 4.0)


class RokuDevice:
    """A Roku device reachable over ECP on the local network."""

    def __init__(
        self,
        host: str,
        *,
        port: int = ECP_PORT,
        # Some Roku TVs answer a Home keypress only after reloading the home screen, about 5 s.
        timeout: float = 10.0,
        client: httpx.Client | None = None,
        retry_delays: Sequence[float] | None = None,  # RETRY_DELAYS
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = f"http://{host}:{port}"
        self._client = client or httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT)),
        )
        self._retry_delays = RETRY_DELAYS if retry_delays is None else retry_delays
        self._sleep = sleep

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def info(self) -> DeviceInfo:
        root = self._get_xml("/query/device-info")
        return DeviceInfo(
            name=root.findtext("friendly-device-name", ""),
            model=root.findtext("model-name", ""),
            serial=root.findtext("serial-number", ""),
            software_version=root.findtext("software-version", ""),
            power_mode=root.findtext("power-mode", ""),
        )

    def press(self, key: str) -> None:
        key = normalize_key(key)
        if key.startswith(LITERAL_PREFIX):
            path = LITERAL_PREFIX + quote(key[len(LITERAL_PREFIX) :], safe="")
        else:
            path = key
        self._request("POST", f"/keypress/{path}")

    def type_text(self, text: str) -> None:
        for key in literal_keys(text):
            self.press(key)

    def apps(self) -> list[App]:
        root = self._get_xml("/query/apps")
        return [_parse_app(element) for element in root.iter("app")]

    def active_app(self) -> App | None:
        element = self._get_xml("/query/active-app").find("app")
        # On the home screen older Roku OS reports an <app> without an id; newer ones report
        # the home screen's own channel ("Roku Dynamic Menu") with type="home".
        if element is None or not element.get("id") or element.get("type") == "home":
            return None
        return _parse_app(element)

    def launch(self, app_id: str) -> None:
        self._request("POST", f"/launch/{quote(app_id, safe='')}")

    def _get_xml(self, path: str) -> ET.Element:
        response = self._request("GET", path)
        try:
            return ET.fromstring(response.content)
        except ET.ParseError as e:
            raise DeviceError(f"GET {path}: invalid XML from device: {e}") from e

    def _request(self, method: str, path: str) -> httpx.Response:
        # Queries are safe to repeat after any network error; keypresses and launches only
        # when the connection was never made.
        retry_on = (
            httpx.TransportError if method == "GET" else (httpx.ConnectError, httpx.ConnectTimeout)
        )
        for delay in (*self._retry_delays, None):
            try:
                response = self._client.request(method, path)
                response.raise_for_status()
            except httpx.HTTPStatusError as e:
                raise DeviceError(f"{method} {path}: HTTP {e.response.status_code}") from e
            except httpx.HTTPError as e:
                if delay is None or not isinstance(e, retry_on):
                    raise DeviceError(f"cannot reach Roku at {self.base_url}: {e}") from e
                self._sleep(delay)
            else:
                return response
        raise AssertionError("unreachable")


def _parse_app(element: ET.Element) -> App:
    return App(
        id=element.get("id", ""),
        name=(element.text or "").strip(),
        version=element.get("version", ""),
    )
