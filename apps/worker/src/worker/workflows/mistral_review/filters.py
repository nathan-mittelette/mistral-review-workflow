import re
from typing import Any

from .models import ReviewConfig, ReviewDecision, ReviewMode, ReviewPlan, ReviewTarget

_SUPPORTED_PULL_REQUEST_ACTIONS = frozenset({"opened", "reopened", "synchronize"})
_DELIVERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_REPOSITORY = re.compile(r"[^/\s]+/[^/\s]+")


class ConfigurationError(ValueError):
    pass


def _csv(value: str) -> frozenset[str]:
    return frozenset(item.strip().casefold() for item in value.split(",") if item.strip())


def _matches(value: str, configured: frozenset[str]) -> bool:
    return "*" in configured or value.casefold() in configured


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _login(user: Any) -> str:
    return _str(_dict(user).get("login")).strip()


def bot_name(bot_login: str) -> str:
    login = bot_login.strip()
    login = re.sub(r"\[bot\]$", "", login, flags=re.IGNORECASE)
    return login.removeprefix("@")


def _is_app_actor(user: Any, bot_login: str) -> bool:
    login = _login(user).casefold()
    if not login:
        return False
    name = bot_name(bot_login).casefold()
    return login in {bot_login.strip().casefold(), name, f"{name}[bot]"}


def detect_review_mode(comment: str, bot_login: str, default: ReviewMode) -> ReviewMode:
    fields = comment.strip().split()
    if len(fields) < 2:
        return default
    mention = fields[0].casefold()
    command = fields[1].rstrip(":,;!?.").casefold()
    if mention == f"@{bot_name(bot_login)}".casefold() and command == "security":
        return "security"
    return default


def _ignored(reason: str) -> ReviewDecision:
    return ReviewDecision(status="ignored", reason=reason[:500])


def evaluate_github_payload(
    headers: dict[str, str], body: Any, config: ReviewConfig
) -> ReviewDecision:
    normalized_headers = {str(key).lower(): str(value) for key, value in headers.items()}
    event_name = normalized_headers.get("x-github-event", "").strip().casefold()
    delivery_id = normalized_headers.get("x-github-delivery", "").strip()
    if not event_name or len(event_name) > 100 or not _DELIVERY_ID.fullmatch(delivery_id):
        return _ignored("missing or invalid GitHub event headers")
    if not _matches(event_name, _csv(config.trigger_events)):
        return _ignored(f"event {event_name} is disabled by TRIGGER_EVENTS")
    if not isinstance(body, dict):
        return _ignored("GitHub webhook body is not a JSON object")

    action = _str(body.get("action")).strip().casefold()
    if not action or len(action) > 100:
        return _ignored("GitHub webhook action is missing or too long")
    if not _matches(action, _csv(config.trigger_actions)):
        return _ignored(f"action {action} is disabled by TRIGGER_ACTIONS")

    repository = _str(_dict(body.get("repository")).get("full_name")).strip()
    if len(repository) > 200 or not _REPOSITORY.fullmatch(repository):
        return _ignored("repository full_name is missing, too long or invalid")
    allowed_repositories = _csv(config.allowed_repositories)
    if allowed_repositories and not _matches(repository, allowed_repositories):
        return _ignored(f"repository {repository} is not allowed")

    installation_id = _int(_dict(body.get("installation")).get("id"))
    if installation_id is None or installation_id <= 0:
        return _ignored("GitHub App installation id is missing")

    bot_login = config.github_app_bot_login
    sender = _dict(body.get("sender"))
    if _is_app_actor(sender, bot_login):
        return _ignored("event sender is the GitHub App itself")

    mode: ReviewMode = config.review_mode
    trigger_author = _login(sender)
    trigger_comment = ""
    trigger_comment_id: int | None = None

    if event_name == "issue_comment":
        if action != "created":
            return _ignored(f"issue_comment action {action} is not supported")
        issue = _dict(body.get("issue"))
        if not isinstance(issue.get("pull_request"), dict):
            return _ignored("comment is not attached to a pull request")
        comment = _dict(body.get("comment"))
        comment_body = _str(comment.get("body"))
        comment_user = _dict(comment.get("user"))
        if _is_app_actor(comment_user, bot_login):
            return _ignored("comment author is the GitHub App itself")
        keyword = config.trigger_keyword.strip()
        if keyword and keyword != "*" and keyword.casefold() not in comment_body.casefold():
            return _ignored("comment does not contain TRIGGER_KEYWORD")
        pr_number = _int(issue.get("number"))
        mode = detect_review_mode(comment_body, bot_login, config.review_mode)
        trigger_author = _login(comment_user) or trigger_author
        trigger_comment = comment_body[:20_000]
        trigger_comment_id = _int(comment.get("id"))
    elif event_name == "pull_request":
        if action not in _SUPPORTED_PULL_REQUEST_ACTIONS:
            return _ignored(f"pull_request action {action} is not supported")
        pull_request = _dict(body.get("pull_request"))
        if _is_app_actor(pull_request.get("user"), bot_login):
            return _ignored("pull request author is the GitHub App itself")
        pr_number = _int(body.get("number")) or _int(pull_request.get("number"))
        trigger_author = trigger_author or _login(pull_request.get("user"))
    else:
        return _ignored(f"event {event_name} is not supported by this version")

    if pr_number is None or pr_number <= 0:
        return _ignored("pull request number is missing or invalid")
    allowed_authors = _csv(config.allowed_trigger_authors)
    if allowed_authors and not _matches(trigger_author, allowed_authors):
        return _ignored("trigger author is not allowed")
    if config.github_app_id is None:
        raise ConfigurationError("GITHUB_APP_ID is required for a review")
    if not config.github_api_base.startswith("https://"):
        raise ConfigurationError("GITHUB_API_BASE must use HTTPS")

    target = ReviewTarget(
        delivery_id=delivery_id,
        event_name=event_name,
        action=action,
        installation_id=installation_id,
        repository=repository,
        pr_number=pr_number,
        mode=mode,
        trigger_author=trigger_author[:200],
        trigger_comment=trigger_comment,
        trigger_comment_id=trigger_comment_id,
    )
    return ReviewDecision(
        status="ready",
        plan=ReviewPlan(target=target, config=config),
    )
