import base64
from types import SimpleNamespace

import httpx
import jwt
import pytest

from worker.workflows.mistral_review.github import (
    GitHubSession,
    _require_status,
    decode_github_content,
)
from worker.workflows.mistral_review.models import ReviewConfig


def response(status, headers=None):
    return SimpleNamespace(status_code=status, headers=headers or {})


def test_http_422_is_not_retryable():
    with pytest.raises(Exception) as caught:
        _require_status(response(422), (201,))

    assert caught.value.non_retryable is True


def test_rate_limited_403_is_retryable():
    with pytest.raises(Exception) as caught:
        _require_status(response(403, {"x-ratelimit-remaining": "0"}), (200,))

    assert caught.value.non_retryable is False


def test_other_403_is_not_retryable():
    with pytest.raises(Exception) as caught:
        _require_status(response(403), (200,))

    assert caught.value.non_retryable is True


def test_transient_503_is_retryable():
    with pytest.raises(Exception) as caught:
        _require_status(response(503, {"Retry-After": "12"}), (200,))

    assert caught.value.non_retryable is False


def content_payload(raw):
    return {
        "type": "file",
        "encoding": "base64",
        "content": base64.b64encode(raw).decode(),
    }


def test_decode_github_content_bounds_and_truncation():
    assert decode_github_content(content_payload(b"abcdef"), 5) == ("abcde", True)
    assert decode_github_content(content_payload(b"abc\x00def"), 100) is None
    assert decode_github_content(content_payload(b"x" * 100), 5) is None
    assert decode_github_content({"type": "file", "encoding": "base64", "content": "!!!"}, 100) is None


async def test_connect_uses_string_app_id_and_exchanges_installation_token(monkeypatch):
    captured = {}

    def fake_encode(payload, key, algorithm):
        captured.update(payload=payload, key=key, algorithm=algorithm)
        return "app-jwt"

    class FakeResponse:
        status_code = 201
        headers = {}

        def json(self):
            return {"token": "installation-token"}

    class FakeClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

        async def post(self, path, headers):
            captured["path"] = path
            captured["headers"] = headers
            return FakeResponse()

        async def aclose(self):
            captured["closed"] = True

    monkeypatch.setattr(jwt, "encode", fake_encode)
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    session = await GitHubSession.connect(
        ReviewConfig(github_app_id=123),
        "test-pem",
        456,
    )

    assert captured["payload"]["iss"] == "123"
    assert isinstance(captured["payload"]["iss"], str)
    assert captured["algorithm"] == "RS256"
    assert captured["path"] == "/app/installations/456/access_tokens"
    assert captured["headers"]["Authorization"] == "Bearer app-jwt"
    await session.close()
    assert captured["closed"] is True


async def test_reaction_endpoints_accept_idempotent_statuses():
    calls = []

    class FakeResponse:
        def __init__(self, status, payload=None):
            self.status_code = status
            self.headers = {}
            self.payload = payload

        def json(self):
            return self.payload

    class FakeHTTP:
        async def request(self, method, path, **kwargs):
            calls.append((method, path, kwargs))
            if method == "POST":
                return FakeResponse(200, {"id": 77, "content": "eyes"})
            if method == "GET":
                return FakeResponse(200, [])
            return FakeResponse(404)

        async def aclose(self):
            return None

    session = GitHubSession(FakeHTTP(), "installation-token")

    reaction = await session.add_reaction("acme/widgets", 789, "eyes")
    await session.delete_reaction("acme/widgets", 789, 77)
    await session.get_reactions("acme/widgets", 789, page=2)
    await session.close()

    assert reaction["id"] == 77
    assert [call[0] for call in calls] == ["POST", "DELETE", "GET"]
    assert calls[0][1] == "/repos/acme/widgets/issues/comments/789/reactions"
    assert calls[0][2]["json"] == {"content": "eyes"}
    assert calls[1][1].endswith("/reactions/77")
    assert calls[2][2]["params"] == {"per_page": 100, "page": 2}
