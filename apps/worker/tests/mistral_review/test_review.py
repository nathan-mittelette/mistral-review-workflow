import pytest

from worker.workflows.mistral_review.models import (
    ChangedFile,
    LineRange,
    ReviewAnalysis,
    ReviewFinding,
)
from worker.workflows.mistral_review.review import (
    finding_location_error,
    finding_marker,
    parse_new_line_ranges,
    render_finding,
    render_prompt,
    sanitize_text,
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
