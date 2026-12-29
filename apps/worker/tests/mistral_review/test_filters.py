import pytest

from worker.workflows.mistral_review.filters import (
    ConfigurationError,
    detect_review_mode,
    evaluate_github_payload,
)
from worker.workflows.mistral_review.models import ReviewConfig


def make_config(**overrides):
    values = {"github_app_id": 123}
    values.update(overrides)
    return ReviewConfig(**values)


def headers(event_name="issue_comment"):
    return {
        "X-GitHub-Event": event_name,
        "X-GitHub-Delivery": "delivery-1",
    }


def comment_payload(comment="@mistral-review", comment_login="alice"):
    return {
        "action": "created",
        "installation": {"id": 456},
        "repository": {"full_name": "acme/widgets"},
        "sender": {"login": "alice", "type": "User"},
        "issue": {"number": 42, "pull_request": {"url": "https://example.test/pr/42"}},
        "comment": {
            "id": 789,
            "body": comment,
            "user": {"login": comment_login, "type": "User"},
        },
    }


def pull_request_payload(action="opened"):
    return {
        "action": action,
        "number": 42,
        "installation": {"id": 456},
        "repository": {"full_name": "acme/widgets"},
        "sender": {"login": "alice", "type": "User"},
        "pull_request": {"number": 42, "user": {"login": "alice", "type": "User"}},
    }


def test_issue_comment_is_ready():
    decision = evaluate_github_payload(headers(), comment_payload(), make_config())

    assert decision.status == "ready"
    assert decision.plan is not None
    assert decision.plan.target.repository == "acme/widgets"
    assert decision.plan.target.pr_number == 42
    assert decision.plan.target.installation_id == 456
    assert decision.plan.target.trigger_comment_id == 789
    assert decision.plan.target.mode == "general"


def test_security_command_overrides_default_mode():
    decision = evaluate_github_payload(
        headers(),
        comment_payload("  @MISTRAL-REVIEW SECURITY: focus on auth"),
        make_config(),
    )

    assert decision.status == "ready"
    assert decision.plan is not None
    assert decision.plan.target.mode == "security"


def test_security_command_requires_bot_mention_at_start():
    assert detect_review_mode("please @mistral-review security", "mistral-review[bot]", "general") == "general"
    assert detect_review_mode("@mistral-review securityish", "mistral-review[bot]", "general") == "general"


def test_issue_comment_must_be_on_pull_request():
    payload = comment_payload()
    del payload["issue"]["pull_request"]

    decision = evaluate_github_payload(headers(), payload, make_config())

    assert decision.status == "ignored"
    assert "not attached" in decision.reason


def test_keyword_is_required_for_comments():
    decision = evaluate_github_payload(
        headers(),
        comment_payload("looks good"),
        make_config(),
    )

    assert decision.status == "ignored"
    assert "TRIGGER_KEYWORD" in decision.reason


def test_keyword_star_disables_keyword_filter():
    decision = evaluate_github_payload(
        headers(),
        comment_payload("looks good"),
        make_config(trigger_keyword="*"),
    )

    assert decision.status == "ready"


def test_app_comment_is_ignored_for_loop_protection():
    decision = evaluate_github_payload(
        headers(),
        comment_payload(comment_login="mistral-review[bot]"),
        make_config(),
    )

    assert decision.status == "ignored"
    assert "App itself" in decision.reason


def test_event_list_is_configurable():
    decision = evaluate_github_payload(
        headers(),
        comment_payload(),
        make_config(trigger_events="pull_request"),
    )

    assert decision.status == "ignored"
    assert "TRIGGER_EVENTS" in decision.reason


def test_action_list_is_configurable():
    config = make_config(trigger_actions="opened")

    comment = evaluate_github_payload(headers(), comment_payload(), config)
    opened = evaluate_github_payload(
        headers("pull_request"),
        pull_request_payload("opened"),
        config,
    )

    assert comment.status == "ignored"
    assert opened.status == "ready"


def test_repository_allowlist_is_configurable():
    decision = evaluate_github_payload(
        headers(),
        comment_payload(),
        make_config(allowed_repositories="other/project"),
    )

    assert decision.status == "ignored"
    assert "not allowed" in decision.reason


def test_pull_request_supported_actions():
    config = make_config(trigger_actions="*")

    opened = evaluate_github_payload(headers("pull_request"), pull_request_payload("opened"), config)
    synchronize = evaluate_github_payload(headers("pull_request"), pull_request_payload("synchronize"), config)
    closed = evaluate_github_payload(headers("pull_request"), pull_request_payload("closed"), config)

    assert opened.status == "ready"
    assert synchronize.status == "ready"
    assert closed.status == "ignored"
    assert "not supported" in closed.reason


def test_unsupported_event_is_ignored_even_when_configured():
    decision = evaluate_github_payload(
        headers("push"),
        pull_request_payload("created"),
        make_config(trigger_events="*", trigger_actions="*"),
    )

    assert decision.status == "ignored"
    assert "not supported" in decision.reason


def test_missing_app_id_is_a_configuration_error():
    with pytest.raises(ConfigurationError, match="GITHUB_APP_ID"):
        evaluate_github_payload(headers(), comment_payload(), make_config(github_app_id=None))


def test_non_https_github_api_is_rejected():
    with pytest.raises(ConfigurationError, match="HTTPS"):
        evaluate_github_payload(
            headers(),
            comment_payload(),
            make_config(github_api_base="http://github.example.test"),
        )


def test_trigger_author_allowlist_is_configurable():
    allowed = evaluate_github_payload(
        headers(),
        comment_payload(),
        make_config(allowed_trigger_authors="alice,bob"),
    )
    denied = evaluate_github_payload(
        headers(),
        comment_payload(comment_login="mallory"),
        make_config(allowed_trigger_authors="alice,bob"),
    )

    assert allowed.status == "ready"
    assert denied.status == "ignored"
    assert "trigger author" in denied.reason


def test_overlong_webhook_fields_are_ignored_without_validation_errors():
    long_event_headers = headers()
    long_event_headers["X-GitHub-Event"] = "x" * 101
    long_action = comment_payload()
    long_action["action"] = "x" * 101
    long_repository = comment_payload()
    long_repository["repository"]["full_name"] = "a" * 201 + "/repo"

    assert evaluate_github_payload(long_event_headers, comment_payload(), make_config()).status == "ignored"
    assert evaluate_github_payload(headers(), long_action, make_config()).status == "ignored"
    assert evaluate_github_payload(headers(), long_repository, make_config()).status == "ignored"
