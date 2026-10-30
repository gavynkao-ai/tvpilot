from pathlib import Path
from typing import Any

import pytest
import yaml
from PIL import Image

from tvpilot.generate import (
    GenerationError,
    edit_spec,
    generate_spec,
    key_sequence,
    spec_from_events,
)
from tvpilot.generate.from_keys import describe_keys
from tvpilot.generate.llm import SPEC_SCHEMA, apply_waits
from tvpilot.llm import ScriptedModel
from tvpilot.record import FrameRecord, KeyEvent, Recorder, Recording
from tvpilot.spec import dump_spec, load_spec, parse_spec
from tvpilot.spec.models import PressStep, TypeStep, WaitStep


def events(*items: tuple[float, str]) -> list[KeyEvent]:
    return [KeyEvent(t=t, key=key) for t, key in items]


def make_recording(tmp_path: Path, keys: list[tuple[float, str]], frames: int = 3) -> Recording:
    recorder = Recorder(tmp_path / "rec", source_name="sim")
    for n in range(frames):
        recorder.add_frame(Image.new("RGB", (320, 180), (n * 90, 0, 0)), n * 1.0)
    recorder.recording.meta.events = events(*keys)
    return recorder.finish(5.0)


# --- deterministic --------------------------------------------------------------------------


def test_groups_repeats_and_merges_typing() -> None:
    spec = spec_from_events(
        events(
            (0.0, "Down"),
            (0.5, "Down"),
            (1.0, "Down"),
            (1.2, "Select"),
            (1.4, "Lit_h"),
            (3.5, "Lit_i"),
            (3.7, "Down"),
            (5.0, "Down"),  # too far apart to be one repeat
        ),
        name="keys",
    )
    assert [step.model_dump(exclude_defaults=True) for step in spec.steps] == [
        {"press": "Down", "repeat": 3, "interval": 0.5},
        {"press": "Select"},
        {"type": "hi"},
        {"press": "Down"},
        {"press": "Down"},
    ]


def test_default_interval_is_not_repeated() -> None:
    spec = spec_from_events(events((0.0, "Up"), (0.3, "Up")), name="x")
    assert spec.steps[0].model_dump(exclude_defaults=True) == {"press": "Up", "repeat": 2}


def test_waits_without_frames_keep_long_pauses() -> None:
    spec = spec_from_events(
        events((0.0, "Select"), (1.5, "Down"), (4.2, "Down"), (40.0, "Back")), name="x"
    )
    waits = [step.wait for step in spec.steps if isinstance(step, WaitStep)]
    assert waits == [2.5, 10.0]


def test_waits_with_frames_follow_loading_only() -> None:
    keys = events((0.0, "Select"), (5.0, "Down"), (9.0, "Back"))
    frames = [
        FrameRecord(t=0.2, file="a"),  # the UI reacting to Select
        FrameRecord(t=1.0, file="b"),  # still loading...
        FrameRecord(t=2.2, file="c"),  # ...done
        FrameRecord(t=5.3, file="d"),  # reacting to Down; then the person just looked
    ]
    spec = spec_from_events(keys, name="x", frames=frames)
    assert [type(step) for step in spec.steps] == [PressStep, WaitStep, PressStep, PressStep]
    assert spec.steps[1].model_dump() == {"name": None, "wait": 3.0}  # 2.2 + 0.5, rounded up


def test_no_events() -> None:
    with pytest.raises(ValueError, match="no key presses"):
        spec_from_events([], name="x")


def test_key_sequence_and_description() -> None:
    spec = parse_spec(
        {
            "name": "x",
            "steps": [
                {"press": "Down", "repeat": 2},
                {"wait": 1},
                {"type": "ok"},
                {"goal": "anything"},
            ],
        }
    )
    keys = key_sequence(spec)
    assert keys == ["Down", "Down", "Lit_o", "Lit_k"]
    assert describe_keys(keys) == "Down x2, type 'ok'"


# --- YAML output ----------------------------------------------------------------------------


def test_dump_round_trips(tmp_path: Path) -> None:
    spec = parse_spec(
        {
            "name": "Round trip",
            "description": "All step types",
            "steps": [
                {"press": "Down", "repeat": 3, "name": "Scroll"},
                {"wait": 1.5},
                {"type": "héllo"},
                {"launch": "TubeView"},
                {"assert_app": "TubeView"},
                {"goal": "Open Settings", "max_steps": 5},
                {"assert_screen": "Settings is open"},
            ],
        }
    )
    text = dump_spec(spec)
    assert text.startswith("name: Round trip\ndescription: All step types\nsteps:\n- press: Down\n")
    assert "version" not in text
    assert "héllo" in text
    path = tmp_path / "spec.yaml"
    path.write_text(text, encoding="utf-8")
    assert load_spec(path) == spec
    assert yaml.safe_load(text)["steps"][0] == {"press": "Down", "repeat": 3, "name": "Scroll"}


# --- AI generation --------------------------------------------------------------------------

KEYS = [(0.0, "Down"), (0.4, "Down"), (1.0, "Select")]


def spec_reply(*steps: dict[str, Any], name: str = "Open Display") -> dict[str, Any]:
    return {"name": name, "description": "d", "steps": list(steps)}


GOOD = spec_reply(
    {"press": "Down", "repeat": 2, "name": "Move to Display"},
    {"press": "Select", "wait": None},  # nulls from schema-constrained output are ignored
    {"assert_screen": "Display settings are open"},
)


def test_exact_style_accepts_matching_keys(tmp_path: Path) -> None:
    recording = make_recording(tmp_path, KEYS)
    model = ScriptedModel([GOOD])
    generated = generate_spec(recording, model)
    assert generated.note == ""
    assert generated.spec.name == "Open Display"
    assert generated.usage.total == 120
    call = model.calls[0]
    assert len(call.images) == 3
    assert "Style: exact" in call.prompt
    assert "0.4: Down" in call.prompt
    assert '[{"press": "Down", "repeat": 2, "interval": 0.4}, {"press": "Select"}]' in call.prompt
    assert "image 3 at 2.0s" in call.prompt


def test_exact_style_rejects_wrong_keys_then_accepts(tmp_path: Path) -> None:
    wrong = spec_reply({"press": "Down"}, {"press": "Select"})
    model = ScriptedModel([wrong, GOOD])
    generated = generate_spec(make_recording(tmp_path, KEYS), model)
    assert generated.note == ""
    feedback = model.calls[1].prompt
    assert "Recorded: Down x2, Select. Yours: Down, Select. First difference at key #2." in feedback


def test_exact_style_falls_back_to_recorded_keys(tmp_path: Path) -> None:
    wrong = spec_reply({"press": "Up"})
    generated = generate_spec(make_recording(tmp_path, KEYS), ScriptedModel([wrong, wrong]))
    assert generated.note.startswith("used the recorded keys without AI checkpoints")
    assert generated.spec.name == "Recorded: rec"
    assert key_sequence(generated.spec) == ["Down", "Down", "Select"]
    assert generated.usage.total == 240


def test_exact_style_survives_model_errors(tmp_path: Path) -> None:
    generated = generate_spec(make_recording(tmp_path, KEYS), ScriptedModel([]))
    assert "model error" in generated.note
    assert key_sequence(generated.spec) == ["Down", "Down", "Select"]


def test_invalid_spec_is_retried_with_errors(tmp_path: Path) -> None:
    model = ScriptedModel(["not json at all", spec_reply({"press": "Hom"}), GOOD])
    with pytest.raises(GenerationError):
        generate_spec(make_recording(tmp_path, []), model, style="goals")
    assert "reply contains no JSON object" in model.calls[1].prompt


def test_goals_style(tmp_path: Path) -> None:
    reply = spec_reply({"goal": "Open Display settings"}, {"assert_screen": "Display is open"})
    model = ScriptedModel([reply])
    generated = generate_spec(make_recording(tmp_path, []), model, name="Display")
    assert [step.action for step in generated.spec.steps] == ["goal", "assert_screen"]
    assert "No key log" in model.calls[0].prompt
    assert "Use this spec name: Display" in model.calls[0].prompt


def test_style_requirements(tmp_path: Path) -> None:
    with pytest.raises(GenerationError, match="needs recorded keys"):
        generate_spec(make_recording(tmp_path / "a", []), ScriptedModel([]), style="exact")
    with pytest.raises(GenerationError, match="needs screen frames"):
        generate_spec(
            make_recording(tmp_path / "b", KEYS, frames=0), ScriptedModel([]), style="goals"
        )


def test_edit_spec() -> None:
    spec = parse_spec({"name": "x", "steps": [{"press": "Home"}]})
    edited_reply = spec_reply({"press": "Home"}, {"assert_screen": "Home is showing"}, name="x")
    model = ScriptedModel([edited_reply])
    edited = edit_spec(spec, "add a check at the end", model)
    assert [step.action for step in edited.spec.steps] == ["press", "assert_screen"]
    assert "Instruction: add a check at the end" in model.calls[0].prompt
    assert "- press: Home" in model.calls[0].prompt
    assert model.calls[0].images == ()


def test_edit_spec_gives_up(tmp_path: Path) -> None:
    spec = parse_spec({"name": "x", "steps": [{"press": "Home"}]})
    with pytest.raises(GenerationError, match="rejected twice"):
        edit_spec(spec, "break it", ScriptedModel(["{}", "{}"]))


def test_type_step_in_generated_specs(tmp_path: Path) -> None:
    keys = [(0.0, "Lit_a"), (0.1, "Lit_b")]
    reply = spec_reply({"type": "ab"})
    generated = generate_spec(make_recording(tmp_path, keys), ScriptedModel([reply]))
    assert isinstance(generated.spec.steps[0], TypeStep)


def test_measured_waits_replace_the_models() -> None:
    draft = parse_spec(
        {
            "name": "d",
            "steps": [
                {"press": "Right", "repeat": 2},
                {"press": "Select"},
                {"wait": 2.5},
                {"press": "Play"},
            ],
        }
    )
    model_spec = parse_spec(
        {
            "name": "m",
            "steps": [
                {"press": "Right"},
                {"wait": 9},  # the model's own wait: dropped
                {"press": "Right"},
                {"press": "Select", "name": "Open"},
                {"assert_screen": "App is open"},
                {"press": "Play"},
            ],
        }
    )
    merged = apply_waits(model_spec, draft)
    assert [step.label() for step in merged.steps] == [
        "press Right",
        "press Right",
        "Open",
        "wait 2.5s",  # right after the key that started loading, before the checkpoint
        "assert screen: App is open",
        "press Play",
    ]
    assert merged.name == "m"


def test_wait_inside_a_grouped_step_goes_after_it() -> None:
    draft = parse_spec({"name": "d", "steps": [{"press": "Down"}, {"wait": 3}, {"press": "Down"}]})
    model_spec = parse_spec({"name": "m", "steps": [{"press": "Down", "repeat": 2}]})
    assert [s.label() for s in apply_waits(model_spec, draft).steps] == ["press Down x2", "wait 3s"]


def test_spec_schema_offers_one_form_per_step_type() -> None:
    """Each step form lists only its own fields, so a constrained model cannot mix actions."""
    actions = {
        "press",
        "wait",
        "type",
        "launch",
        "assert_app",
        "goal",
        "assert_screen",
        "assert_playing",
    }
    forms = SPEC_SCHEMA["properties"]["steps"]["items"]["anyOf"]
    assert {form["required"][0] for form in forms} == actions
    for form in forms:
        (action,) = form["required"]
        assert set(form["properties"]) & actions == {action}
        assert "name" in form["properties"]
