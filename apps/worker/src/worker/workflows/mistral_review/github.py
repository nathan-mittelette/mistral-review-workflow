from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import mistralai.workflows as workflows

from .models import ReviewConfig

_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "mistral-review-workflow",
    }


def _retry_after(response: Any) -> timedelta | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(timedelta(seconds=int(value)), timedelta(0))
    except (TypeError, ValueError, OverflowError):
        try:
            delay = parsedate_to_datetime(value) - datetime.now(UTC)
        except (TypeError, ValueError, OverflowError):
            return None
        return max(delay, timedelta(0))


def _require_status(response: Any, expected: tuple[int, ...]) -> None:
    if response.status_code in expected:
        return
    retryable = response.status_code in _TRANSIENT_STATUSES or (
        response.status_code == 403
        and (
            response.headers.get("x-ratelimit-remaining") == "0"
            or response.headers.get("Retry-After") is not None
        )
    )
    raise workflows.WorkflowError(
        f"github_http_{response.status_code}",
        non_retryable=not retryable,
        next_retry_delay=_retry_after(response) if retryable else None,
    )


def _json_response(response: Any) -> Any:
    try:
        return response.json()
    except (ValueError, TypeError):
        raise workflows.WorkflowError(
            "invalid_github_json_response",
            non_retryable=True,
        ) from None


class GitHubSession:
    """Activity-local GitHub App session. Its token never leaves the activity."""

    def __init__(self, http: Any, token: str) -> None:
        self._http = http
        self._token = token

    def __repr__(self) -> str:
        return "GitHubSession(<redacted>)"

    @classmethod
    async def connect(
        cls,
        config: ReviewConfig,
        private_key: str,
        installation_id: int,
    ) -> GitHubSession:
        import httpx
        import jwt

        if config.github_app_id is None:
            raise workflows.WorkflowError(
                "github_app_id_not_configured",
                non_retryable=True,
            )
        base_url = config.github_api_base.rstrip("/")
        if not base_url.startswith("https://"):
            raise workflows.WorkflowError(
                "github_api_base_must_use_https",
                non_retryable=True,
            )

        now = datetime.now(UTC)
        try:
            app_jwt = jwt.encode(
                {
                    "iat": int((now - timedelta(seconds=60)).timestamp()),
                    "exp": int((now + timedelta(minutes=9)).timestamp()),
                    "iss": str(config.github_app_id),
                },
                private_key,
                algorithm="RS256",
            )
        except Exception:
            raise workflows.WorkflowError(
                "github_app_jwt_failed",
                non_retryable=True,
            ) from None

        http = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(20.0),
            follow_redirects=False,
        )
        try:
            response = await http.post(
                f"/app/installations/{installation_id}/access_tokens",
                headers=_headers(app_jwt),
            )
            _require_status(response, (201,))
            payload = _json_response(response)
            token = payload.get("token") if isinstance(payload, dict) else None
            if not isinstance(token, str) or not token:
                raise workflows.WorkflowError(
                    "invalid_github_installation_token",
                    non_retryable=True,
                )
            return cls(http, token)
        except Exception:
            await http.aclose()
            raise

    async def close(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        expected: tuple[int, ...] = (200,),
        json_body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self._http.request(
            method,
            path,
            headers=_headers(self._token),
            json=json_body,
            params=params,
        )
        _require_status(response, expected)
        return response

    async def get_json(
        self,
        path: str,
        *,
        expected: tuple[int, ...] = (200,),
        params: dict[str, Any] | None = None,
    ) -> Any:
        response = await self.request("GET", path, expected=expected, params=params)
        if response.status_code == 404 and 404 in expected:
            return None
        return _json_response(response)

    async def post_json(self, path: str, payload: dict[str, Any]) -> Any:
        response = await self.request(
            "POST",
            path,
            expected=(201,),
            json_body=payload,
        )
        return _json_response(response)

    async def patch_json(self, path: str, payload: dict[str, Any]) -> Any:
        response = await self.request(
            "PATCH",
            path,
            expected=(200,),
            json_body=payload,
        )
        return _json_response(response)

    async def get_reactions(
        self,
        repository: str,
        comment_id: int,
        *,
        page: int,
    ) -> Any:
        return await self.get_json(
            f"/repos/{repository_path(repository)}/issues/comments/{comment_id}/reactions",
            params={"per_page": 100, "page": page},
        )

    async def add_reaction(
        self,
        repository: str,
        comment_id: int,
        content: str,
    ) -> Any:
        response = await self.request(
            "POST",
            f"/repos/{repository_path(repository)}/issues/comments/{comment_id}/reactions",
            expected=(200, 201),
            json_body={"content": content},
        )
        return _json_response(response)

    async def delete_reaction(
        self,
        repository: str,
        comment_id: int,
        reaction_id: int,
    ) -> None:
        await self.request(
            "DELETE",
            f"/repos/{repository_path(repository)}/issues/comments/{comment_id}/reactions/{reaction_id}",
            expected=(204, 404),
        )


def repository_path(repository: str) -> str:
    return quote(repository, safe="/")


def file_path(path: str) -> str:
    return quote(path, safe="/")


def decode_github_content(payload: Any, max_chars: int) -> tuple[str, bool] | None:
    if not isinstance(payload, dict) or payload.get("type") != "file":
        return None
    if payload.get("encoding") != "base64":
        return None
    encoded = payload.get("content")
    if not isinstance(encoded, str):
        return None

    compact = "".join(encoded.split())
    max_bytes = max_chars * 4
    max_encoded = ((max_bytes + 2) // 3) * 4 + 4
    if len(compact) > max_encoded:
        return None
    try:
        raw = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) > max_bytes or b"\x00" in raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    return text[:max_chars], len(text) > max_chars
