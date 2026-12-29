import hashlib
import json
import re
from datetime import UTC, datetime

from .filters import bot_name
from .models import (
    ChangedFile,
    LineRange,
    ReviewAnalysis,
    ReviewFinding,
    ReviewPlan,
    ReviewStatus,
)

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DELIVERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def parse_new_line_ranges(patch: str) -> list[LineRange]:
    ranges: list[LineRange] = []
    for line in patch.splitlines():
        match = _HUNK.match(line)
        if match is None:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        if count > 0:
            ranges.append(LineRange(start=start, end=start + count - 1))
            if len(ranges) >= 1_000:
                break
    return ranges


def finding_location_error(finding: ReviewFinding, files: list[ChangedFile]) -> str | None:
    file = next((item for item in files if item.path == finding.path), None)
    if file is None:
        return "path is not present in the reviewed diff"
    if not file.context_included:
        return "file content was not included in the model context"
    if file.status == "removed":
        return "removed files have no RIGHT diff lines"
    if not any(
        line_range.start <= finding.line <= line_range.end
        for line_range in file.new_line_ranges
    ):
        return "line is outside the provided RIGHT diff ranges"
    return None


def validate_analysis(
    analysis: ReviewAnalysis,
    files: list[ChangedFile],
    max_findings: int,
) -> ReviewAnalysis:
    notes = list(analysis.coverage_limits)
    valid: list[ReviewFinding] = []
    seen: set[tuple[str, int, str]] = set()

    for finding in analysis.findings:
        location_error = finding_location_error(finding, files)
        if location_error is not None:
            notes.append(
                f"Rejected finding at {finding.path}:{finding.line}: {location_error}."
            )
            continue
        key = (finding.path, finding.line, finding.title.strip().casefold())
        if key in seen:
            continue
        seen.add(key)
        valid.append(finding)

    valid.sort(key=lambda finding: _PRIORITY_ORDER[finding.priority])
    if len(valid) > max_findings:
        notes.append(f"Finding limit reached: kept the first {max_findings} by priority.")
        valid = valid[:max_findings]
    return analysis.model_copy(
        update={
            "findings": valid,
            "coverage_limits": notes[:50],
        }
    )


def render_prompt(template: str, values: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ValueError(f"unknown prompt placeholder: {name}")
        return values[name]

    return _PLACEHOLDER.sub(replace, template)


def sanitize_text(value: str, max_chars: int, *, escape_html: bool = True) -> str:
    text = _HTML_COMMENT.sub("", value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS.sub("", text)
    text = text.replace("@", "@\u200b")
    if escape_html:
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text[:max_chars]


def _inline_code(value: str, max_chars: int) -> str:
    return " ".join(sanitize_text(value, max_chars).replace("`", "'").split())


def finding_digest(delivery_id: str, finding: ReviewFinding) -> str:
    payload = "\n".join(
        [
            delivery_id,
            finding.path,
            str(finding.line),
            finding.priority,
            finding.title,
            finding.explanation,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def finding_marker(delivery_id: str, finding: ReviewFinding) -> str:
    if not _DELIVERY_ID.fullmatch(delivery_id):
        raise ValueError("invalid delivery id for finding marker")
    marker = {
        "delivery": delivery_id,
        "digest": finding_digest(delivery_id, finding),
    }
    return f"<!-- mistral-review-finding:v1 {json.dumps(marker, separators=(',', ':'))} -->"


def summary_marker(mode: str) -> str:
    if mode not in {"general", "security"}:
        raise ValueError("invalid mode for summary marker")
    marker = {"mode": mode}
    return f"<!-- mistral-review-summary:v1 {json.dumps(marker, separators=(',', ':'))} -->"


_STATUS_META: dict[ReviewStatus, tuple[str, str]] = {
    "starting": ("🚀", "Starting"),
    "running": ("⚙️", "Running"),
    "completed": ("✅", "Completed"),
    "failed": ("❌", "Failed"),
}


def status_marker(delivery_id: str, mode: str) -> str:
    if not _DELIVERY_ID.fullmatch(delivery_id):
        raise ValueError("invalid delivery id for status marker")
    if mode not in {"general", "security"}:
        raise ValueError("invalid mode for status marker")
    marker = {"delivery": delivery_id, "mode": mode}
    return f"<!-- mistral-review-status:v1 {json.dumps(marker, separators=(',', ':'))} -->"


def _review_state_marker(
    plan: ReviewPlan,
    head_sha: str,
    status: ReviewStatus,
) -> str:
    entry = {
        "commit_sha": head_sha or None,
        "has_any_findings": None,
        "has_unresolved_findings": None,
        "status": status,
    }
    empty = {
        "commit_sha": None,
        "has_any_findings": None,
        "has_unresolved_findings": None,
        "status": None,
    }
    state = {
        "code_review": entry if plan.target.mode == "general" else empty,
        "security_review": entry if plan.target.mode == "security" else empty,
    }
    return json.dumps(state, separators=(",", ":"))


def render_status_comment(
    plan: ReviewPlan,
    status: ReviewStatus,
    head_sha: str,
    error: str = "",
    *,
    now: datetime,
) -> str:
    target = plan.target
    emoji, label = _STATUS_META[status]
    if target.mode == "security":
        kind_emoji, kind_label = "🛡️", "Security Review"
    else:
        kind_emoji, kind_label = "📝", "Code Review"
    short_sha = _inline_code(head_sha[:7], 7) or "pending"
    timestamp = (
        now.astimezone(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    author = " ".join(sanitize_text(target.trigger_author, 200).split())
    trigger = (
        f"Comment by @{author}"
        if target.event_name == "issue_comment"
        else f"Pull request by @{author}"
    )
    bot = " ".join(
        sanitize_text(bot_name(plan.config.github_app_bot_login), 200).split()
    )
    error_text = " ".join(sanitize_text(error, 500).split())
    lines = [
        "<!-- mistral-review-pull-request-review-summary -->",
        status_marker(target.delivery_id, target.mode),
        f"<!-- mistral-review-state:v1 {_review_state_marker(plan, head_sha, status)} -->",
        "",
        "<details>",
        f"<summary><strong>Mistral Review Summary</strong>: {emoji} {label}</summary>",
        "",
        "This comment shows the latest Mistral Review activity on this pull request.",
        "",
        "| Review | Status | Commit | Review trigger |",
        "| --- | --- | --- | --- |",
        f"| {kind_emoji} **{kind_label}** | {emoji} **{label}** "
        f"<relative-time datetime=\"{timestamp}\">{timestamp}</relative-time> "
        f"| `{short_sha}` | {trigger} |",
    ]
    if error_text:
        lines.extend(["", f"**Error**: {error_text}"])
    lines.extend(
        [
            "",
            "<details> <summary>ℹ️ About Mistral Review in GitHub</summary>",
            "<br/>",
            "",
            "Mistral Review reviews pull requests in this repo. Reviews are triggered when you",
            f'- Comment "@{bot}" on a pull request (code review)',
            f'- Comment "@{bot} security" on a pull request (security review).',
            "",
            "Mistral Review updates this comment while a review is running, posts inline",
            "comments if it has suggestions, and posts a summary when the review finishes.",
            "",
            "</details>",
            "",
            "</details>",
        ]
    )
    return "\n".join(lines) + "\n"


def render_finding(finding: ReviewFinding, marker: str) -> str:
    title = " ".join(sanitize_text(finding.title, 300).split())
    explanation = sanitize_text(finding.explanation, 6_000).strip()
    lines = [f"**[{finding.priority}] {title}**", "", explanation]

    metadata = []
    if finding.severity:
        metadata.append(f"Severity: {finding.severity}")
    if finding.cwe:
        metadata.append(f"CWE: {' '.join(sanitize_text(finding.cwe, 80).split())}")
    if metadata:
        lines.extend(["", " | ".join(metadata)])

    if finding.suggestion:
        suggestion = sanitize_text(
            finding.suggestion,
            2_000,
            escape_html=False,
        ).strip()
        if "```" not in suggestion and len(suggestion.splitlines()) <= 3:
            lines.extend(["", "```suggestion", suggestion, "```"])
        else:
            plain = " ".join(sanitize_text(finding.suggestion, 2_000).split())
            lines.extend(["", f"Suggested fix: {plain}"])
    lines.extend(["", marker])
    return "\n".join(lines)


def render_summary(
    plan: ReviewPlan,
    head_sha: str,
    analysis: ReviewAnalysis,
    notes: list[str],
) -> str:
    target = plan.target
    label = "Security Review" if target.mode == "security" else "Code Review"
    verdict = {
        "patch_correct": "OK",
        "patch_incorrect": "CHANGES REQUESTED",
        "inconclusive": "INCONCLUSIVE",
    }[analysis.verdict]
    short_sha = _inline_code(head_sha[:10], 10)
    lines = [
        summary_marker(target.mode),
        "",
        f"### Mistral {label}",
        "",
        f"**Verdict: {verdict}** | **Findings: {len(analysis.findings)}** "
        f"| **Commit:** `{short_sha}`",
    ]

    coverage_limits = list(analysis.coverage_limits)
    limits = coverage_limits + list(notes)
    if coverage_limits:
        first_limit = " ".join(
            sanitize_text(coverage_limits[0], 1_000).split()
        )
        lines.extend(
            [
                "",
                f"> **Coverage limited:** {first_limit or 'Review context was truncated.'}",
            ]
        )

    lines.extend(
        [
            "",
            "<details>",
            "<summary>Analysis and coverage details</summary>",
            "",
            sanitize_text(analysis.summary, 6_000).strip(),
        ]
    )

    if analysis.findings:
        lines.extend(["", "#### Findings", ""])
        for finding in analysis.findings:
            title = " ".join(sanitize_text(finding.title, 300).split())
            path = _inline_code(finding.path, 4_096)
            lines.append(f"- [{finding.priority}] `{path}:{finding.line}` {title}")
    else:
        lines.extend(["", "No findings reported."])

    if limits:
        lines.extend(["", "#### Coverage and validation notes", ""])
        lines.extend(f"- {sanitize_text(item, 1_000).strip()}" for item in limits[:50])

    delivery = _inline_code(target.delivery_id, 128)
    repository = _inline_code(target.repository, 200)
    lines.extend(
        [
            "",
            "This review was generated from the diff and file excerpts supplied to the model. "
            "It does not replace running the project tests.",
            "",
            f"Delivery: `{delivery}`. Repository: `{repository}`.",
            "",
            "</details>",
        ]
    )
    return "\n".join(lines)
