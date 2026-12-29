# Mistral Review Workflow

A community Mistral Workflows app that reviews GitHub pull requests from webhook events. Python filters decide whether an event deserves a model call, Mistral produces a structured review, and Python publishes validated inline comments plus a pull request summary.

## How it works

```text
GitHub App webhook
  -> Mistral webhook and trigger
  -> Python event filters
  -> GitHub App context collection
  -> Mistral structured analysis
  -> Python validation and idempotent GitHub publication
```

Supported triggers:

- `issue_comment` with action `created`, when the comment belongs to a pull request and matches `TRIGGER_KEYWORD`.
- `pull_request` with action `opened`, `reopened`, or `synchronize`.

The default comment invocation is `@mistral-review`. Use `@mistral-review security` for a defensive security review. Repository and author allowlists, anti-loop checks, and independent event/action filters run before any GitHub or model call.

## Review behavior

- General reviews look for concrete bugs introduced by the pull request, including correctness, security, performance, and maintainability issues.
- Security reviews require source-to-sink or risky-configuration evidence, a missing control, an impact, and the smallest defensive fix. They include severity and CWE when applicable.
- Inline findings are attached to a RIGHT-side diff line that was actually supplied to the model. Invalid paths, lines, duplicate findings, and findings beyond the configured limit are rejected.
- The summary is created or updated once per pull request and review mode. Inline markers are specific to the GitHub delivery, so redelivering the same delivery does not duplicate them.
- The summary leads with the verdict, finding count, and commit. Analysis, findings, coverage notes, and delivery metadata are collapsed under "Analysis and coverage details"; coverage limits are called out above that section.
- A status comment specific to each delivery moves through Starting, Running, Completed, or Failed. Issue-comment triggers receive an `eyes` reaction while work is in progress, replaced by `+1` after technical completion or `-1` after failure. This reaction describes workflow execution, not the review verdict. Status updates are best-effort and logged without blocking the review.
- Only comments authored by the configured GitHub App are reused. Markers placed by other users are ignored.
- Large, binary, unreadable, or omitted content is reported in the review coverage notes instead of being silently treated as reviewed.

This is a static review of the supplied diff and file excerpts. It does not clone the repository, explore callers autonomously, run tests or builds, or query live infrastructure.

## Guided setup

From the repository root in Vibe, invoke the `setup` skill (`/setup` on surfaces that support skill slash commands). The skill checks `gh` and the Mistral CLI, asks for the review and deployment settings, and guides the GitHub App and Mistral wiring. Its versioned templates live in `.vibe/skills/setup/templates/`; generated answers and credentials stay in the gitignored and Docker-ignored `.setup/` directory. Authentication and GitHub browser confirmations remain user steps.

## Prerequisites

### Mistral

- A Mistral Studio account with access to Workflows, managed deployments, and Secrets Manager.
- The [Mistral CLI](https://docs.mistral.ai/studio/workflows/quickstarts), authenticated with `mistral login`.
- A GitHub repository connected to Mistral, with the Mistral GitHub App allowed to read it for deployment.

### GitHub App

Create or reuse a GitHub App and install it on the repositories to review. Grant these repository permissions:

| Permission | Access | Purpose |
| --- | --- | --- |
| Contents | Read | Read changed file excerpts and the base revision's `AGENTS.md`. |
| Issues | Read and write | Read, create, and update status and summary comments, and manage trigger-comment reactions. |
| Pull requests | Read and write | Read pull request data and publish inline review comments. |
| Metadata | Read | Read repository and installation metadata. Required automatically by GitHub. |

Subscribe the app webhook to:

- `issue_comment`
- `pull_request`

Use JSON as the payload format. The app webhook secret must exactly match the secret configured on the Mistral webhook. This secret is used by Mistral Webhooks, not by the worker.

Set `GITHUB_APP_BOT_LOGIN` to the app's bot login, usually `<app-slug>[bot]`. The default is `mistral-review[bot]`.

## Configuration

Defaults live in `packages/py/env/src/env/review.py`. `.env.example` declares custom variable names only; it is not a complete capability `.env` and must not be copied over one.

Lists are comma-separated and case-insensitive. `*` matches every value. Empty `ALLOWED_REPOSITORIES` and `ALLOWED_TRIGGER_AUTHORS` allow all repositories and authors.

### Required credentials

| Variable | Default | Purpose |
| --- | --- | --- |
| `GITHUB_APP_ID` | none | Numeric GitHub App ID used to sign installation token requests. |
| `GITHUB_APP_PRIVATE_KEY` | none | PEM private key for the GitHub App. Required on a managed worker. |
| `GITHUB_APP_PRIVATE_KEY_PATH` | none | Local-only alternative that reads the PEM from a file. |

Exactly one of `GITHUB_APP_PRIVATE_KEY` and `GITHUB_APP_PRIVATE_KEY_PATH` must provide the PEM. Never commit either credential. The webhook secret is configured only in GitHub and Mistral Webhooks.

### Review settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `TRIGGER_EVENTS` | `issue_comment,pull_request` | Enabled webhook event names. Unsupported event types remain ignored. |
| `TRIGGER_ACTIONS` | `created,opened,reopened,synchronize` | Enabled action names. Event-specific restrictions still apply. |
| `ALLOWED_REPOSITORIES` | empty | Allowlist of `owner/repository` full names, or `*`. |
| `ALLOWED_TRIGGER_AUTHORS` | empty | Allowlist of comment authors or event senders, or `*`. |
| `TRIGGER_KEYWORD` | `@mistral-review` | Required case-insensitive text in issue comments. Empty or `*` disables this filter. |
| `MISTRAL_MODEL` | `mistral-5-flash` | Mistral model used for structured analysis. |
| `MISTRAL_REASONING_EFFORT` | `max` | Reasoning effort sent to the model. The selected model must support it. Mistral 5 Flash supports `low`, `high` and `max`; higher effort increases latency and token usage. |
| `REVIEW_MODE` | `general` | Default mode: `general` or `security`. |
| `POST_INLINE_COMMENTS` | `true` | Publish validated inline findings. |
| `POST_SUMMARY` | `true` | Create or update the pull request summary. |
| `REVIEW_PROMPT_PATH` | `prompts/review.md` | General prompt template, relative to the app root. |
| `SECURITY_PROMPT_PATH` | `prompts/security.md` | Security prompt template, relative to the app root. |
| `MAX_CHANGED_FILES` | `300` | Maximum changed files collected, from 1 to 300. |
| `MAX_CONTEXT_FILES` | `100` | Maximum files whose current content is fetched, from 0 to 100. |
| `MAX_FILE_CHARS` | `200000` | Per-file content budget, from 1,000 to 200,000 characters. |
| `MAX_DIFF_CHARS` | `1000000` | Total model context budget, from 4,000 to 1,000,000 characters. |
| `MAX_FINDINGS` | `100` | Maximum published findings, from 1 to 100. |
| `GITHUB_APP_BOT_LOGIN` | `mistral-review[bot]` | Bot login used for anti-loop checks and comment ownership. |
| `GITHUB_API_BASE` | `https://api.github.com` | GitHub API base URL. HTTPS is required. |

With Mistral 5 Flash reasoning, the API controls sampling from `reasoning_effort`. The worker sends `temperature=1.0` as required and leaves the other sampling parameters at their model defaults.

The default context budgets use the maximum supported values. They can substantially increase latency, token usage, and cost, especially with `max` reasoning. Collection order still determines which files fit, and any truncation is reported as a coverage limit. The analysis activity and its Mistral HTTP request both allow up to 15 minutes per attempt; the workflow execution timeout remains one hour.

Prompt paths must stay inside the app root. Templates support only the `{{REVIEW_MODE}}` and `{{BOT_NAME}}` placeholders. Prompt instructions are static system content; pull request data and repository content are always placed in a separate, untrusted user message.

## Install and verify locally

The repository pins Bun through `packageManager` and uses the supplied uv wrapper. Do not replace these with an unpinned Bun or a bare `uv sync`.

```bash
bun run install-all
bun run check
bunx nx run worker:semgrep
```

For local workflow development, use the root `.env` generated for the installed Mistral capabilities and add the required review credentials there. The CLI login session and the workflow runtime API key are separate concerns. `.env` is gitignored.

## Deploy to Mistral Studio

### 1. Push and deploy the worker

Commit and push the app, then run from the repository root:

```bash
mistral apps deploy
```

The first deployment asks for an organization and workspace. Confirm both before accepting. The app name in `mistral.json` produces the deployment name `mistral-review-worker` and the workflow name `mistral-review`.

The deployment builds the pushed commit, not uncommitted local changes. If Mistral reports `github_repository_not_found`, grant its GitHub App access to this repository.

### 2. Create and bind workspace secrets

In Studio, open **Secrets Manager** and create secrets for at least:

- the GitHub App ID;
- the GitHub App PEM private key.

The webhook signing secret is configured in **Webhooks**, not bound to the worker. Then open the `mistral-review-worker` deployment settings and bind the GitHub App credentials to environment variables with the same names as the variables in the configuration table. Optional overrides, including `GITHUB_APP_BOT_LOGIN`, can be bound the same way. Unset optional variables use their code defaults.

The equivalent API call is:

```bash
curl -X PATCH https://api.mistral.ai/v1/workflows/deployments/mistral-review-worker \
  -H "Authorization: Bearer $MISTRAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "spec": {
      "secrets": [
        {
          "env_var_name": "GITHUB_APP_ID",
          "reference": "secret:workspace:<app-id-secret-name>"
        },
        {
          "env_var_name": "GITHUB_APP_PRIVATE_KEY",
          "reference": "secret:workspace:<private-key-secret-name>"
        }
      ]
    }
  }'
```

The secrets list replaces all existing bindings, so send the complete list, including unrelated bindings that must be preserved. Secret values are write-only. After rotating a value, restart the deployment so the worker reads the new version.

### 3. Create the Mistral webhook

Create a GitHub webhook from Studio's **Webhooks** page, or with:

```bash
curl -X POST https://api.mistral.ai/v1/webhooks \
  -H "Authorization: Bearer $MISTRAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "provider": "github",
    "name": "mistral-review",
    "secret": "<same-secret-as-the-github-app>",
    "owner_type": "workspace"
  }'
```

Save the returned webhook ID and URL. A webhook signing secret cannot be changed later; rotate it by creating a replacement webhook and trigger.

### 4. Create the trigger

Create the trigger from Studio's **Triggers** page, or with:

```bash
curl -X POST https://api.mistral.ai/v1/triggers \
  -H "Authorization: Bearer $MISTRAL_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "Mistral Review",
    "event_source_id": "<webhook-id>",
    "handler": "workflows",
    "action": {
      "primitive_id": "mistral-review",
      "type": "start_workflow"
    },
    "owner_type": "workspace",
    "filters": null
  }'
```

Filtering deliberately stays in the Python activity so every authenticated delivery follows the same allowlist, anti-loop, and configuration rules.

### 5. Point the GitHub App at Mistral

In the GitHub App settings, set the webhook URL to the URL returned by Mistral. Keep JSON as the content type and use exactly the same secret as the Mistral webhook. Do not add this secret to the worker bindings.

If this app previously sent its only webhook to another worker, that worker stops receiving these events when the URL changes.

## Use the reviewer

On a pull request, comment:

```text
@mistral-review review
```

Or request a security review:

```text
@mistral-review security
```

Opened, reopened, and synchronized pull requests are reviewed automatically when their actions are enabled. Issue comments must be on a pull request, not a plain issue.

Check **Triggers** in Studio for delivery status, then inspect the workflow execution and worker logs. The trigger event history is also available through `GET /v1/triggers/<trigger-id>/events`.

## Security and operational limits

- Mistral verifies the GitHub webhook signature before the trigger starts the workflow. The filter activity handles event, allowlist, and anti-loop checks only.
- GitHub App JWTs and installation tokens are created only inside activities. Installation tokens never appear in workflow inputs or outputs.
- GitHub HTTPS redirects are disabled. Transient responses honor `Retry-After`, and GitHub activities use a shared rate limit.
- Model output is parsed into bounded Pydantic models and validated again before publication. Rendered comments remove hidden HTML, control characters, and unwanted mentions.
- The workflow execution timeout is one hour. Context and finding limits are explicit and reported when they reduce coverage.
- Payload encryption is not enabled by this app. Do not send repositories or credentials that require payload encryption without reviewing Mistral's payload-encryption guidance first.

## Troubleshooting

| Symptom | Checks |
| --- | --- |
| Execution returns `ignored` | Read its `reason`: event, action, keyword, repository, author, installation, or anti-loop filter. |
| Webhook delivery is rejected | Check that the GitHub App and the Mistral webhook use the same signing secret. |
| GitHub returns 403 or 404 | Verify the app installation, repository access, permissions, and `GITHUB_APP_ID`. |
| Inline comment returns 422 | The line is no longer commentable on the head commit. The publication result records the rejection and the summary remains available. |
| Deployment cannot see the repository | Grant the Mistral deployment GitHub App access; this is separate from the review GitHub App. |
| Changed secret is not used | Restart the deployment after updating the workspace secret. |

## References

- [Mistral Workflows quickstarts](https://docs.mistral.ai/studio/workflows/quickstarts)
- [Triggers and webhooks](https://docs.mistral.ai/studio/workflows/building-workflows/triggers-and-webhooks)
- [Managed workflow deployments](https://docs.mistral.ai/studio/workflows/managing-workflows-in-production/managed-deployments/getting-started)
- [Deployment secrets](https://docs.mistral.ai/studio/deployments/managed/workflows/secrets)
- [Secrets Manager](https://docs.mistral.ai/studio/secrets)
