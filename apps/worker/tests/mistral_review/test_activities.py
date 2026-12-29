import base64
from types import SimpleNamespace

from mistralai.client.chat import Chat
from mistralai.client.models import (
    AssistantMessage,
    ChatCompletionChoice,
    ChatCompletionResponse,
    TextChunk,
    ThinkChunk,
    UsageInfo,
)
import mistralai.workflows as workflows
import mistralai.workflows.plugins.mistralai as mistral_plugin
import pytest

from worker.workflows.mistral_review import activities
from worker.workflows.mistral_review.github import GitHubSession

fetch_context_logic = activities.fetch_review_context.__original_func__
analyze_logic = activities.analyze_review.__original_func__
review_status_logic = activities.review_status.__original_func__
publish_logic = activities.publish_review.__original_func__
from worker.workflows.mistral_review.models import (
    AnalyzeReviewInput,
    ChangedFile,
    LineRange,
    PublishReviewInput,
    ReviewAnalysis,
    ReviewConfig,
    ReviewContext,
    ReviewFinding,
    ReviewPlan,
    ReviewStatusInput,
    ReviewStatusState,
    ReviewTarget,
)


def make_plan(**overrides):
    values = {"github_app_id": 123}
    values.update(overrides)
    return ReviewPlan(
        target=ReviewTarget(
            delivery_id="delivery-1",
            event_name="pull_request",
            action="opened",
            installation_id=456,
            repository="acme/widgets",
            pr_number=42,
            mode="general",
            trigger_author="alice",
        ),
        config=ReviewConfig(**values),
    )


def status_plan(event_name="issue_comment"):
    plan = make_plan()
    target = plan.target.model_copy(
        update={
            "event_name": event_name,
            "trigger_comment_id": 789 if event_name == "issue_comment" else None,
        }
    )
    return plan.model_copy(update={"target": target})


def changed_file():
    return ChangedFile(
        path="src/app.py",
        new_line_ranges=[LineRange(start=10, end=11)],
        patch_available=True,
        context_included=True,
        content_included=True,
    )


def finding(**overrides):
    values = {
        "title": "Handle empty input",
        "priority": "P1",
        "path": "src/app.py",
        "line": 10,
        "explanation": "Empty input raises an exception. Return early instead.",
    }
    values.update(overrides)
    return ReviewFinding(**values)


def chat_response(content):
    return ChatCompletionResponse(
        id="chat-1",
        object="chat.completion",
        created=0,
        model="test-model",
        usage=UsageInfo(),
        choices=[
            ChatCompletionChoice(
                index=0,
                finish_reason="stop",
                message=AssistantMessage(content=content),
            )
        ],
    )


class FakeChat:
    parse_async = Chat.parse_async

    def __init__(self, response):
        self.response = response
        self.requests = []

    async def complete_async(self, **kwargs):
        self.requests.append(kwargs)
        return self.response


def content_payload(text):
    return {
        "type": "file",
        "encoding": "base64",
        "content": base64.b64encode(text.encode()).decode(),
    }


class FakeSession:
    def __init__(self):
        self.pr = {
            "title": "Test PR",
            "user": {"login": "alice"},
            "body": "PR body",
            "base": {"ref": "main", "sha": "def456"},
            "head": {"ref": "feature", "sha": "abc123"},
            "changed_files": 1,
        }
        self.files = [
            {
                "filename": "src/app.py",
                "status": "modified",
                "additions": 2,
                "deletions": 1,
                "patch": "@@ -1 +10,2 @@\n-old\n+new\n+next",
            }
        ]
        self.contents = {"src/app.py": content_payload("new\nnext\n")}
        self.review_comments = []
        self.issue_comments = []
        self.posts = []
        self.patches = []
        self.content_refs = {}
        self.fail_inline_paths = set()
        self.reactions = {}
        self.added_reactions = []
        self.deleted_reactions = []
        self.next_reaction_id = 1
        self.closed = False

    async def get_json(self, path, *, expected=(200,), params=None):
        if path.endswith("/pulls/42/files"):
            return self.files
        if path.endswith("/pulls/42/comments"):
            return self.review_comments
        if path.endswith("/issues/42/comments"):
            return self.issue_comments
        if path.endswith("/pulls/42"):
            return self.pr
        if "/contents/" in path:
            name = path.split("/contents/", 1)[1]
            self.content_refs[name] = params.get("ref") if params else None
            return self.contents.get(name)
        raise AssertionError(f"unexpected GET {path}")

    async def post_json(self, path, payload):
        self.posts.append((path, payload))
        if path.endswith("/pulls/42/comments"):
            if payload.get("path") in self.fail_inline_paths:
                raise workflows.WorkflowError("github_http_422", non_retryable=True)
            comment = {
                "id": len(self.review_comments) + 1,
                "body": payload["body"],
                "user": {"login": "mistral-review[bot]"},
                "performed_via_github_app": {"id": 123},
            }
            self.review_comments.append(comment)
            return comment
        if path.endswith("/issues/42/comments"):
            comment = {
                "id": len(self.issue_comments) + 1,
                "body": payload["body"],
                "user": {"login": "mistral-review[bot]"},
                "performed_via_github_app": {"id": 123},
            }
            self.issue_comments.append(comment)
            return comment
        raise AssertionError(f"unexpected POST {path}")

    async def patch_json(self, path, payload):
        self.patches.append((path, payload))
        comment_id = int(path.rsplit("/", 1)[1])
        for comment in self.issue_comments:
            if comment["id"] == comment_id:
                comment["body"] = payload["body"]
                return comment
        raise AssertionError(f"unexpected PATCH {path}")

    async def get_reactions(self, repository, comment_id, *, page):
        if page != 1:
            return []
        return self.reactions.get(comment_id, [])

    async def add_reaction(self, repository, comment_id, content):
        reaction = {
            "id": self.next_reaction_id,
            "content": content,
            "user": {"login": "mistral-review[bot]"},
            "performed_via_github_app": {"id": 123},
        }
        self.next_reaction_id += 1
        self.reactions.setdefault(comment_id, []).append(reaction)
        self.added_reactions.append((comment_id, content))
        return reaction

    async def delete_reaction(self, repository, comment_id, reaction_id):
        self.deleted_reactions.append((comment_id, reaction_id))
        self.reactions[comment_id] = [
            reaction
            for reaction in self.reactions.get(comment_id, [])
            if reaction["id"] != reaction_id
        ]

    async def close(self):
        self.closed = True


@pytest.fixture
def fake_session(monkeypatch):
    session = FakeSession()

    async def connect(config, private_key, installation_id):
        return session

    monkeypatch.setattr(GitHubSession, "connect", connect)
    monkeypatch.setattr(
        activities,
        "_load_env",
        lambda: SimpleNamespace(
            github_app_private_key="-----BEGIN TEST-----\nabc\n-----END TEST-----",
            github_app_private_key_path=None,
        ),
    )
    return session


async def test_fetch_context_collects_diff_and_current_content(fake_session):
    context = await fetch_context_logic(make_plan())

    assert context.head_sha == "abc123"
    assert context.base_branch == "main"
    assert fake_session.content_refs["AGENTS.md"] == "def456"
    assert fake_session.content_refs["src/app.py"] == "abc123"
    assert context.files[0].context_included is True
    assert context.files[0].content_included is True
    assert "@@ -1 +10,2 @@" in context.context_text
    assert "Current file content at head SHA" in context.context_text
    assert fake_session.closed is True


async def test_fetch_context_marks_files_outside_budget_as_not_included(fake_session):
    fake_session.files[0]["patch"] = "x" * 5_000
    plan = make_plan(max_diff_chars=4_000, max_file_chars=1_000)

    context = await fetch_context_logic(plan)

    assert context.files[0].context_included is False
    assert any("Total context budget" in item for item in context.coverage_limits)


def test_analyze_activity_allows_fifteen_minutes_per_attempt():
    params = activities.analyze_review.__wf_activity_params__

    assert params["start_to_close_timeout_seconds"] == 900.0


@pytest.mark.parametrize("chunked", [False, True], ids=["text", "thinking-chunks"])
async def test_analyze_uses_structured_output_and_validates_locations(
    monkeypatch, chunked
):
    analysis = ReviewAnalysis(
        verdict="patch_incorrect",
        summary="One issue was found.",
        findings=[finding(), finding(path="missing.py")],
    )
    payload = analysis.model_dump_json()
    content = payload
    if chunked:
        midpoint = len(payload) // 2
        content = [
            ThinkChunk(thinking=[TextChunk(text="Internal reasoning")]),
            TextChunk(text=payload[:midpoint]),
            TextChunk(text=payload[midpoint:]),
        ]
    fake_chat = FakeChat(chat_response(content))
    monkeypatch.setattr(
        mistral_plugin,
        "get_mistral_client",
        lambda: SimpleNamespace(chat=fake_chat),
    )
    context = ReviewContext(
        title="Test PR",
        author="alice",
        base_branch="main",
        head_ref="feature",
        head_sha="abc123",
        files=[changed_file()],
        context_text="diff context",
    )

    result = await analyze_logic(
        AnalyzeReviewInput(plan=make_plan(mistral_model="test-model"), context=context)
    )

    assert len(result.findings) == 1
    assert any("missing.py" in item for item in result.coverage_limits)
    request = fake_chat.requests[0]
    assert request["model"] == "test-model"
    assert request["temperature"] == 1.0
    assert request["reasoning_effort"] == "max"
    assert request["timeout_ms"] == 900_000
    assert request["response_format"]["type"] == "json_schema"
    assert request["response_format"]["json_schema"]["name"] == "ReviewAnalysis"
    assert request["response_format"]["json_schema"]["strict"] is True
    assert "Test PR" not in request["messages"][0]["content"]
    assert "diff context" not in request["messages"][0]["content"]
    assert request["messages"][1]["content"] == "diff context"


async def test_status_activity_reconciles_comment_and_reactions(fake_session):
    plan = status_plan()
    starting = await review_status_logic(
        ReviewStatusInput(plan=plan, status="starting")
    )
    comment_id = starting.status_comment_id

    assert starting.head_sha == "abc123"
    assert comment_id is not None
    assert fake_session.added_reactions == [(789, "eyes")]
    assert "🚀 **Starting**" in fake_session.issue_comments[0]["body"]

    running = await review_status_logic(
        ReviewStatusInput(plan=plan, status="running", state=starting)
    )

    assert running.status_comment_id == comment_id
    assert "⚙️ **Running**" in fake_session.issue_comments[0]["body"]

    completed = await review_status_logic(
        ReviewStatusInput(plan=plan, status="completed", state=running)
    )

    assert completed.status_comment_id == comment_id
    assert "✅ **Completed**" in fake_session.issue_comments[0]["body"]
    assert fake_session.added_reactions == [(789, "eyes"), (789, "+1")]
    assert [
        reaction["content"] for reaction in fake_session.reactions[789]
    ] == ["+1"]

    await review_status_logic(
        ReviewStatusInput(plan=plan, status="completed", state=completed)
    )

    assert len(fake_session.issue_comments) == 1
    assert fake_session.added_reactions == [(789, "eyes"), (789, "+1")]


async def test_status_activity_failure_recovers_comment_and_uses_minus_one(
    fake_session
):
    plan = status_plan()
    starting = await review_status_logic(
        ReviewStatusInput(plan=plan, status="starting")
    )

    failed = await review_status_logic(
        ReviewStatusInput(
            plan=plan,
            status="failed",
            state=ReviewStatusState(),
            error="Review step failed: analyzing review",
        )
    )

    assert failed.head_sha == "abc123"
    assert failed.status_comment_id == starting.status_comment_id
    assert len(fake_session.issue_comments) == 1
    body = fake_session.issue_comments[0]["body"]
    assert "❌ **Failed**" in body
    assert "**Error**: Review step failed: analyzing review" in body
    assert fake_session.added_reactions == [(789, "eyes"), (789, "-1")]
    assert [
        reaction["content"] for reaction in fake_session.reactions[789]
    ] == ["-1"]


async def test_status_activity_does_not_reuse_foreign_marker(fake_session):
    plan = status_plan()
    await review_status_logic(ReviewStatusInput(plan=plan, status="starting"))
    foreign_body = fake_session.issue_comments[0]["body"]
    fake_session.issue_comments[:] = [
        {
            "id": 999,
            "body": foreign_body,
            "user": {"login": "attacker"},
        }
    ]

    recovered = await review_status_logic(
        ReviewStatusInput(
            plan=plan,
            status="running",
            state=ReviewStatusState(),
        )
    )

    assert recovered.status_comment_id != 999
    assert len(fake_session.issue_comments) == 2
    assert fake_session.issue_comments[0]["body"] == foreign_body
    assert "⚙️ **Running**" in fake_session.issue_comments[1]["body"]


async def test_status_activity_skips_reactions_without_trigger_comment(fake_session):
    plan = status_plan(event_name="pull_request")
    starting = await review_status_logic(
        ReviewStatusInput(plan=plan, status="starting")
    )

    await review_status_logic(
        ReviewStatusInput(plan=plan, status="completed", state=starting)
    )

    assert fake_session.added_reactions == []
    assert "Pull request by @alice" in fake_session.issue_comments[0]["body"]


async def test_status_reaction_survives_comment_failure(fake_session, monkeypatch):
    async def fail_post(path, payload):
        raise RuntimeError("comment unavailable")

    monkeypatch.setattr(fake_session, "post_json", fail_post)

    result = await review_status_logic(
        ReviewStatusInput(plan=status_plan(), status="starting")
    )

    assert result.head_sha == "abc123"
    assert result.status_comment_id is None
    assert fake_session.added_reactions == [(789, "eyes")]


async def test_status_activity_does_not_block_review_on_github_failure(
    fake_session,
    monkeypatch,
):
    async def fail_connect(config, private_key, installation_id):
        raise RuntimeError("sensitive connection detail")

    monkeypatch.setattr(GitHubSession, "connect", fail_connect)

    result = await review_status_logic(
        ReviewStatusInput(plan=status_plan(), status="starting")
    )

    assert result == ReviewStatusState()


async def test_publish_is_idempotent_and_rejects_invalid_locations(fake_session):
    input = PublishReviewInput(
        plan=make_plan(),
        head_sha="abc123",
        files=[changed_file()],
        analysis=ReviewAnalysis(
            verdict="patch_incorrect",
            summary="One issue was found.",
            findings=[finding(), finding(path="missing.py")],
        ),
    )

    first = await publish_logic(input)
    foreign_inline = {
        "id": 999,
        "body": fake_session.review_comments[0]["body"],
        "user": {"login": "attacker"},
    }
    foreign_summary = {
        "id": 1000,
        "body": fake_session.issue_comments[0]["body"],
        "user": {"login": "attacker"},
    }
    fake_session.review_comments.append(foreign_inline)
    fake_session.issue_comments.append(foreign_summary)
    second = await publish_logic(input)

    assert first.inline_created == 1
    assert first.inline_rejected == 1
    assert first.summary_status == "created"
    assert second.inline_existing == 1
    assert second.summary_status == "existing"
    assert len(fake_session.review_comments) == 2
    assert len(fake_session.issue_comments) == 2
    assert len(fake_session.posts) == 2
    assert fake_session.patches == []
    assert foreign_inline["body"] == fake_session.review_comments[0]["body"]
    assert foreign_summary["body"] == fake_session.issue_comments[0]["body"]
    inline_payload = fake_session.posts[0][1]
    assert inline_payload["side"] == "RIGHT"
    assert inline_payload["commit_id"] == "abc123"
    assert inline_payload["path"] == "src/app.py"


async def test_publish_isolates_inline_422_and_posts_summary(fake_session):
    fake_session.fail_inline_paths.add("src/app.py")
    input = PublishReviewInput(
        plan=make_plan(),
        head_sha="abc123",
        files=[changed_file()],
        analysis=ReviewAnalysis(
            verdict="patch_incorrect",
            summary="One issue was found.",
            findings=[finding()],
        ),
    )

    result = await publish_logic(input)

    assert result.inline_created == 0
    assert result.inline_rejected == 1
    assert result.summary_status == "created"
    assert len(fake_session.issue_comments) == 1
    assert any("HTTP 422" in note for note in result.notes)


class PaginationSession:
    def __init__(self, count):
        self.items = [
            {
                "filename": f"src/file-{index}.py",
                "status": "modified",
                "additions": 0,
                "deletions": 0,
                "patch": "",
            }
            for index in range(count)
        ]
        self.pages = []

    async def get_json(self, path, *, expected=(200,), params=None):
        page = params["page"]
        per_page = params["per_page"]
        self.pages.append((page, per_page))
        start = (page - 1) * per_page
        return self.items[start : start + per_page]


async def test_changed_file_pagination_keeps_page_size_constant():
    session = PaginationSession(120)

    files, _ = await activities._list_changed_files(
        session,
        make_plan(max_changed_files=150),
    )

    assert len(files) == 120
    assert len({file.path for file in files}) == 120
    assert session.pages == [(1, 100), (2, 100)]


async def test_summary_is_updated_across_deliveries(fake_session):
    plan = make_plan(post_inline_comments=False)
    analysis = ReviewAnalysis(
        verdict="patch_correct",
        summary="No major issue found.",
        findings=[],
    )
    first = await publish_logic(
        PublishReviewInput(
            plan=plan,
            head_sha="abc123",
            files=[changed_file()],
            analysis=analysis,
        )
    )
    next_plan = plan.model_copy(
        update={
            "target": plan.target.model_copy(update={"delivery_id": "delivery-2"})
        }
    )
    second = await publish_logic(
        PublishReviewInput(
            plan=next_plan,
            head_sha="def456",
            files=[changed_file()],
            analysis=analysis,
        )
    )

    assert first.summary_status == "created"
    assert second.summary_status == "updated"
    assert len(fake_session.issue_comments) == 1
    assert len(fake_session.patches) == 1


async def test_fetch_context_reports_omitted_content_even_with_patch(fake_session):
    fake_session.contents = {}

    context = await fetch_context_logic(make_plan())

    assert context.files[0].context_included is True
    assert context.files[0].content_included is False
    assert any("omitted because" in item for item in context.coverage_limits)
