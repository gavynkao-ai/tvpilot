import pytest

from tvpilot.devices.keys import literal_keys, normalize_key


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Home", "Home"),
        ("home", "Home"),
        ("  VOLUMEUP ", "VolumeUp"),
        ("ok", "Select"),
        ("Mute", "VolumeMute"),
        ("Lit_a", "Lit_a"),
        ("Lit_ ", "Lit_ "),
    ],
)
def test_normalize_key(given: str, expected: str) -> None:
    assert normalize_key(given) == expected


def test_unknown_key_suggests_closest_match() -> None:
    with pytest.raises(ValueError, match="did you mean 'Home'"):
        normalize_key("Hom")


def test_unknown_key_without_suggestion() -> None:
    with pytest.raises(ValueError, match="unknown remote key") as excinfo:
        normalize_key("zzzzzz")
    assert "did you mean" not in str(excinfo.value)


@pytest.mark.parametrize("key", ["Lit_", "Lit_ab"])
def test_literal_key_needs_one_character(key: str) -> None:
    with pytest.raises(ValueError, match="exactly one character"):
        normalize_key(key)


def test_literal_keys() -> None:
    assert literal_keys("a b") == ["Lit_a", "Lit_ ", "Lit_b"]
