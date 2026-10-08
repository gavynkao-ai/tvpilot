"""Roku driver using the External Control Protocol (ECP).

Reference: https://developer.roku.com/docs/developer-program/dev-tools/external-control-api.md
"""

from types import TracebackType
from typing import Self
from urllib.parse import quote
from xml.etree import ElementTree as ET

import httpx

from tvpilot.devices.base import App, DeviceError, DeviceInfo
from tvpilot.devices.keys import LITERAL_PREFIX, literal_keys, normalize_key

ECP_PORT = 8060


class RokuDevice:
    """A Roku device reachable over ECP on the local network."""

    def __init__(
        self,
        host: str,
        *,
        port: int = ECP_PORT,
        timeout: float = 5.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = f"http://{host}:{port}"
        self._client = client or httpx.Client(base_url=self.base_url, timeout=timeout)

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
        # On the home screen Roku reports an <app> without an id.
        if element is None or not element.get("id"):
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
        try:
            response = self._client.request(method, path)
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise DeviceError(f"{method} {path}: HTTP {e.response.status_code}") from e
        except httpx.HTTPError as e:
            raise DeviceError(f"cannot reach Roku at {self.base_url}: {e}") from e
        return response


def _parse_app(element: ET.Element) -> App:
    return App(
        id=element.get("id", ""),
        name=(element.text or "").strip(),
        version=element.get("version", ""),
    )
