import base64
from types import SimpleNamespace

import pytest

from worker.workflows.mistral_review.github import (
    _require_status,
    decode_github_content,
)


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
