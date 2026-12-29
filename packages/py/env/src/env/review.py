from typing import Annotated, Literal

from pydantic import Field

from env._base import BaseEnv
from env._mistral_secrets import WorkspaceSecret


class Env(BaseEnv):
    trigger_events: str = "issue_comment,pull_request"
    trigger_actions: str = "created,opened,reopened,synchronize"
    allowed_repositories: str = ""
    allowed_trigger_authors: str = ""
    trigger_keyword: str = "@mistral-review"
    mistral_model: str = "mistral-large-latest"
    review_mode: Literal["general", "security"] = "general"
    post_inline_comments: bool = True
    post_summary: bool = True
    review_prompt_path: str = "prompts/review.md"
    security_prompt_path: str = "prompts/security.md"
    max_changed_files: int = 100
    max_context_files: int = 20
    max_file_chars: int = 20_000
    max_diff_chars: int = 120_000
    max_findings: int = 20
    github_app_id: Annotated[int | None, WorkspaceSecret()] = None
    github_app_private_key: Annotated[str | None, WorkspaceSecret()] = Field(
        default=None,
        repr=False,
    )
    github_webhook_secret: Annotated[str | None, WorkspaceSecret()] = Field(
        default=None,
        repr=False,
    )
    github_app_private_key_path: str | None = None
    github_app_bot_login: str = "mistral-review[bot]"
    github_api_base: str = "https://api.github.com"


# Instantiate Env inside activities. A module-level instance would read dotenv and
# workspace secrets while the determinism sandbox imports workflow modules.
