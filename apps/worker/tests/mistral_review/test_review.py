import json
from datetime import UTC, datetime

import pytest

from worker.workflows.mistral_review.models import (
    ChangedFile,
    LineRange,
    ReviewAnalysis,
    ReviewConfig,
    ReviewFinding,
    ReviewPlan,
    ReviewTarget,
)
from worker.workflows.mistral_review.review import (
    finding_location_error,
    finding_marker,
    parse_new_line_ranges,
    render_finding,
    render_prompt,
    render_status_comment,
    render_summary,
    sanitize_text,
    status_marker,
    summary_marker,
    validate_analysis,
)


def changed_file(**overrides):
    values = {
        "path": "src/app.py",
        "new_line_ranges": [LineRange(start=10, end=20)],
        "patch_available": True,
        "context_included": True,
    }
    values.update(overrides)
    return ChangedFile(**values)


def finding(**overrides):
    values = {
        "title": "Handle empty input",
        "priority": "P1",
        "path": "src/app.py",
        "line": 12,
        "explanation": "Empty input raises an exception. Return early instead.",
        "suggestion": "if not value:\n    return",
    }
    values.update(overrides)
    return ReviewFinding(**values)


def analysis(findings):
    return ReviewAnalysis(
        verdict="patch_incorrect",
        summary="The patch needs changes.",
        findings=findings,
    )


STATUS_TIME = datetime(2026, 12, 26, 21, 30, 56, tzinfo=UTC)
STATUS_SHA = "a36b3f6c1354641d9d54a5a534dfa19125dbd2a2"


def status_plan(mode="general", event_name="issue_comment"):
    return ReviewPlan(
        target=ReviewTarget(
            delivery_id="delivery-1",
            event_name=event_name,
            action="created",
            installation_id=456,
            repository="acme/widgets",
            pr_number=42,
            mode=mode,
            trigger_author="alice",
            trigger_comment_id=789 if event_name == "issue_comment" else None,
        ),
        config=ReviewConfig(github_app_id=123),
    )


def test_parse_new_line_ranges():
    patch = "@@ -1,2 +10,3 @@\n a\n+b\n@@ -20,0 +30,0 @@\n@@ -30 +40,2 @@\n"

    ranges = parse_new_line_ranges(patch)

    assert [(item.start, item.end) for item in ranges] == [(10, 12), (40, 41)]


def test_location_must_be_in_included_diff():
    assert finding_location_error(finding(), [changed_file()]) is None
    assert "outside" in finding_location_error(finding(line=99), [changed_file()])
    assert "not present" in finding_location_error(finding(path="other.py"), [changed_file()])
    assert "not included" in finding_location_error(
        finding(),
        [changed_file(context_included=False)],
    )


def test_validate_analysis_rejects_invalid_and_duplicate_findings():
    result = validate_analysis(
        analysis(
            [
                finding(),
                finding(explanation="Same location and title."),
                finding(line=99),
                finding(path="missing.py"),
            ]
        ),
        [changed_file()],
        max_findings=20,
    )

    assert len(result.findings) == 1
    assert len(result.coverage_limits) == 2


def test_validate_analysis_applies_priority_and_limit():
    result = validate_analysis(
        analysis(
            [
                finding(title="Low", priority="P3"),
                finding(title="High", priority="P0", line=13),
            ]
        ),
        [changed_file()],
        max_findings=1,
    )

    assert [item.title for item in result.findings] == ["High"]
    assert any("limit reached" in item for item in result.coverage_limits)


def test_prompt_rendering_is_single_pass_and_rejects_unknown_names():
    assert render_prompt("{{VALUE}}", {"VALUE": "{{OTHER}}"}) == "{{OTHER}}"
    with pytest.raises(ValueError, match="unknown prompt placeholder"):
        render_prompt("{{MISSING}}", {})


def test_sanitize_text_removes_comments_controls_and_mentions():
    result = sanitize_text("hello @user<!-- hidden -->\x00", 100)

    assert "hidden" not in result
    assert "@\u200buser" in result
    assert "\x00" not in result


def test_sanitize_text_escapes_html_but_preserves_code_when_requested():
    assert sanitize_text("<img src=x> & @user", 100) == "&lt;img src=x&gt; &amp; @\u200buser"
    assert sanitize_text("if a < b && b > c:", 100, escape_html=False) == "if a < b && b > c:"


def test_finding_rendering_uses_generated_marker_and_bounded_suggestion():
    item = finding(explanation="Bad @user <!-- injected -->")
    marker = finding_marker("delivery-1", item)

    body = render_finding(item, marker)

    assert marker in body
    assert "```suggestion" in body
    assert "injected" not in body
    assert "@\u200buser" in body


def test_markers_are_stable_for_retry_reconciliation():
    item = finding()

    assert finding_marker("delivery-1", item) == finding_marker("delivery-1", item)
    assert summary_marker("general") == summary_marker("general")
    assert summary_marker("general") != summary_marker("security")
    assert status_marker("delivery-1", "general") == status_marker("delivery-1", "general")
    assert status_marker("delivery-1", "general") != status_marker("delivery-2", "general")


def test_summary_marker_rejects_invalid_mode():
    with pytest.raises(ValueError, match="mode"):
        summary_marker("other")


def test_removed_file_has_no_right_lines():
    error = finding_location_error(finding(), [changed_file(status="removed")])

    assert error is not None
    assert "removed files" in error


def test_hunk_ranges_are_capped():
    patch = "".join(f"@@ -{index} +{index} @@\n" for index in range(1, 1_002))

    assert len(parse_new_line_ranges(patch)) == 1_000


def status_state(body):
    prefix = "<!-- mistral-review-state:v1 "
    return json.loads(body.split(prefix, 1)[1].split(" -->", 1)[0])


def test_status_comment_general_completed():
    body = render_status_comment(
        status_plan(),
        "completed",
        STATUS_SHA,
        now=STATUS_TIME,
    )

    assert "<!-- mistral-review-pull-request-review-summary -->" in body
    assert status_marker("delivery-1", "general") in body
    assert status_state(body) == {
        "code_review": {
            "commit_sha": STATUS_SHA,
            "has_any_findings": None,
            "has_unresolved_findings": None,
            "status": "completed",
        },
        "security_review": {
            "commit_sha": None,
            "has_any_findings": None,
            "has_unresolved_findings": None,
            "status": None,
        },
    }
    assert "<summary><strong>Mistral Review Summary</strong>: ✅ Completed</summary>" in body
    assert "| Review | Status | Commit | Review trigger |" in body
    assert '<relative-time datetime="2026-12-26T21:30:56Z">2026-12-26T21:30:56Z</relative-time>' in body
    assert "`a36b3f6`" in body
    assert "Comment by @alice" in body
    assert "📝 **Code Review**" in body
    assert "**Security Review**" not in body
    assert 'Comment "@mistral-review" on a pull request (code review)' in body
    assert 'Comment "@mistral-review security" on a pull request (security review).' in body


def test_status_comment_security_running():
    body = render_status_comment(
        status_plan(mode="security"),
        "running",
        STATUS_SHA,
        now=STATUS_TIME,
    )

    assert "🛡️ **Security Review**" in body
    assert "**Code Review**" not in body
    assert "⚙️ **Running**" in body
    state = status_state(body)
    assert state["security_review"]["commit_sha"] == STATUS_SHA
    assert state["security_review"]["status"] == "running"
    assert state["code_review"] == {
        "commit_sha": None,
        "has_any_findings": None,
        "has_unresolved_findings": None,
        "status": None,
    }


def test_status_comment_starting_keeps_short_sha():
    body = render_status_comment(
        status_plan(),
        "starting",
        "abc123",
        now=STATUS_TIME,
    )

    assert "🚀 **Starting**" in body
    assert "`abc123`" in body
    assert status_state(body)["code_review"]["status"] == "starting"


def test_status_comment_failed_sanitizes_error_and_marks_pull_request():
    body = render_status_comment(
        status_plan(event_name="pull_request"),
        "failed",
        STATUS_SHA,
        "bad <value> @alice",
        now=STATUS_TIME,
    )

    assert "❌ **Failed**" in body
    assert "**Error**: bad &lt;value&gt; @\u200balice" in body
    assert "Pull request by @alice" in body
    assert status_state(body)["code_review"]["status"] == "failed"


def test_summary_leads_with_verdict_findings_and_commit():
    body = render_summary(status_plan(), STATUS_SHA, analysis([finding()]), [])

    assert body.startswith(summary_marker("general"))
    assert (
        "**Verdict: CHANGES REQUESTED** | **Findings: 1** | "
        "**Commit:** `a36b3f6c13`"
    ) in body
    assert body.index("**Verdict:") < body.index("<details>")
    assert "<summary>Analysis and coverage details</summary>" in body
    assert "- [P1] `src/app.py:12` Handle empty input" in body
    assert body.rstrip().endswith("</details>")


def test_summary_ok_flags_coverage_and_sanitizes_details():
    result = ReviewAnalysis(
        verdict="patch_correct",
        summary="The patch looks good.",
        coverage_limits=["Changed-file limit <reached>\ncontinued @alice"],
    )

    body = render_summary(status_plan(), STATUS_SHA, result, ["Validation <note>"])

    assert "**Verdict: OK** | **Findings: 0**" in body
    assert (
        "> **Coverage limited:** Changed-file limit &lt;reached&gt; "
        "continued @\u200balice"
    ) in body
    assert body.index("> **Coverage limited:**") < body.index("<details>")
    assert "No major issues found" not in body
    assert "<reached>" not in body
    details = body.split("<details>", 1)[1]
    assert "The patch looks good." in details
    assert "No findings reported." in details
    assert "- Validation &lt;note&gt;" in details


def test_summary_publication_note_is_not_a_coverage_limit():
    result = ReviewAnalysis(
        verdict="patch_correct",
        summary="The patch looks good.",
    )

    body = render_summary(
        status_plan(),
        STATUS_SHA,
        result,
        ["GitHub rejected an inline finding."],
    )

    assert "Coverage limited" not in body
    assert "- GitHub rejected an inline finding." in body


def test_summary_inconclusive_is_not_presented_as_ok():
    result = ReviewAnalysis(
        verdict="inconclusive",
        summary="Context was insufficient.",
    )

    body = render_summary(status_plan(), STATUS_SHA, result, [])

    assert "**Verdict: INCONCLUSIVE** | **Findings: 0**" in body
    assert "**Verdict: OK**" not in body
    assert "No major issues found" not in body
