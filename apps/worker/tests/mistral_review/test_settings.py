from pathlib import Path

from env.review import Env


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
