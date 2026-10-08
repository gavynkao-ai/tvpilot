"""Write a :class:`TestSpec` back out as clean, minimal YAML."""

from typing import Any

import yaml

from tvpilot.spec.models import Step, TestSpec


def step_to_dict(step: Step) -> dict[str, Any]:
    """The action key first, then only the options that differ from their defaults."""
    options = step.model_dump(exclude_defaults=True)
    data = {step.action: getattr(step, step.action)}
    data.update((key, value) for key, value in options.items() if key != step.action)
    return data


def spec_to_dict(spec: TestSpec) -> dict[str, Any]:
    data: dict[str, Any] = {"name": spec.name}
    if spec.description:
        data["description"] = spec.description
    if spec.fail_on_log:
        data["fail_on_log"] = list(spec.fail_on_log)
    data["steps"] = [step_to_dict(step) for step in spec.steps]
    return data


def dump_spec(spec: TestSpec) -> str:
    return yaml.safe_dump(spec_to_dict(spec), sort_keys=False, allow_unicode=True, width=100)
