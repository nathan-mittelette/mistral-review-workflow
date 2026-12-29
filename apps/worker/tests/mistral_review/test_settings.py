from pathlib import Path
from types import SimpleNamespace

from env.review import Env

from worker.workflows.mistral_review import activities
from worker.workflows.mistral_review.models import ReviewConfig


ROOT = Path(__file__).resolve().parents[4]


def test_env_example_declares_every_review_setting_without_values():
    expected = {name.upper() for name in Env.model_fields}
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    declarations = {
        line.split("=", 1)[0]: line.split("=", 1)[1]
        for line in lines
        if line and not line.startswith("#") and "=" in line
    }

    assert expected <= declarations.keys()
    assert all(declarations[name] == "" for name in expected)


def test_mistral_defaults_use_5_flash_with_max_reasoning():
    values = {name: field.default for name, field in Env.model_fields.items()}
    from_env = activities._config_from_env(SimpleNamespace(**values))
    defaults = ReviewConfig()

    assert from_env.mistral_model == "mistral-5-flash"
    assert from_env.mistral_reasoning_effort == "max"
    assert defaults.mistral_model == from_env.mistral_model
    assert defaults.mistral_reasoning_effort == from_env.mistral_reasoning_effort
