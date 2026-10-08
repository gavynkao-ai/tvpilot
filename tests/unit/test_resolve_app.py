import pytest

from tvpilot.devices import App, DeviceError, resolve_app

APPS = [
    App("12", "Netview"),
    App("837", "TubeView"),
    App("2285", "TubeView Kids"),
    App("50", "Music"),
]


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("837", "837"),
        ("tubeview", "837"),  # exact name wins over partial "TubeView Kids"
        ("  MUSIC ", "50"),
        ("kids", "2285"),
        ("netv", "12"),
    ],
)
def test_resolves(query: str, expected_id: str) -> None:
    assert resolve_app(query, APPS).id == expected_id


def test_ambiguous_partial_name() -> None:
    with pytest.raises(DeviceError, match="ambiguous: Netview, TubeView, TubeView Kids"):
        resolve_app("view", APPS)


def test_no_match() -> None:
    with pytest.raises(DeviceError, match="no installed app matches 'Radio'"):
        resolve_app("Radio", APPS)
