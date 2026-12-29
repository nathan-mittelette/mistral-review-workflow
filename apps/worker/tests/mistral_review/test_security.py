from types import SimpleNamespace

import pytest
from mistralai.workflows.plugins.triggers import github

from env.review import Env
from worker.workflows.mistral_review import activities
from worker.workflows.mistral_review.filters import ConfigurationError
from worker.workflows.mistral_review.models import ReviewConfig
from worker.workflows.mistral_review.review import render_prompt


async def test_filter_activity_uses_platform_authenticated_event_without_webhook_secret(monkeypatch):
    env = Env(
        github_app_id=123,
        github_app_private_key="-----BEGIN TEST-----\nabc\n-----END TEST-----",
    )
    monkeypatch.setattr(activities, "_load_env", lambda: env)
    event = github.Event.model_validate(
        {
            "method": "POST",
            "headers": {
                "x-github-event": "custom",
                "x-github-delivery": "delivery-1",
            },
            "body": {"action": "created"},
            "raw_body": '{"action":"created"}',
        }
    )
    assert isinstance(event, github.EventReceived)

    decision = await activities.filter_github_event.__original_func__(event)

    assert decision.status == "ignored"
    assert "TRIGGER_EVENTS" in decision.reason


def test_private_key_accepts_escaped_newlines_and_requires_pem():
    env = SimpleNamespace(
        github_app_private_key="-----BEGIN TEST-----\\nabc\\n-----END TEST-----",
        github_app_private_key_path=None,
    )

    key = activities._private_key(env)

    assert "\n" in key
    assert "\\n" not in key
    with pytest.raises(ConfigurationError, match="PEM"):
        activities._private_key(
            SimpleNamespace(
                github_app_private_key="not-a-key",
                github_app_private_key_path=None,
            )
        )


def test_prompt_paths_cannot_leave_app_root():
    with pytest.raises(ConfigurationError, match="inside the app root"):
        activities._read_prompt(ReviewConfig(review_prompt_path="../outside.md"), "general")


def test_repository_prompts_have_no_unresolved_placeholders():
    values = {"REVIEW_MODE": "general", "BOT_NAME": "mistral-review"}

    general = activities._read_prompt(ReviewConfig(), "general")
    security = activities._read_prompt(ReviewConfig(), "security")

    assert "{{" not in render_prompt(general, values)
    assert "{{" not in render_prompt(security, values)
