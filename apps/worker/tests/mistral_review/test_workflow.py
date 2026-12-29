import asyncio
from datetime import timedelta

import mistralai.workflows as workflows
from mistralai.workflows.plugins.triggers import github
from mistralai.workflows.testing import create_test_worker
from mistralai.workflows.core.rate_limiting.rate_limit import get_rate_limit
import pytest
from temporalio.worker import Worker

from worker.workflows.mistral_review import activities as real_activities
from worker.workflows.mistral_review.models import (
    AnalyzeReviewInput,
    ChangedFile,
    LineRange,
    PublicationResult,
    PublishReviewInput,
    ReviewAnalysis,
    ReviewConfig,
    ReviewContext,
    ReviewDecision,
    ReviewFinding,
    ReviewPlan,
    ReviewStatusInput,
    ReviewStatusState,
    ReviewTarget,
)
from worker.workflows.mistral_review.workflow import MistralReviewWorkflow

PLAN = ReviewPlan(
    target=ReviewTarget(
        delivery_id="delivery-1",
        event_name="custom",
        action="created",
        installation_id=456,
        repository="acme/widgets",
        pr_number=42,
        mode="general",
        trigger_author="alice",
    ),
    config=ReviewConfig(github_app_id=123),
)
CONTEXT = ReviewContext(
    title="Test PR",
    author="alice",
    base_branch="main",
    head_ref="feature",
    head_sha="abc123",
    files=[
        ChangedFile(
            path="src/app.py",
            new_line_ranges=[LineRange(start=10, end=11)],
            patch_available=True,
            context_included=True,
        )
    ],
    context_text="diff context",
)
ANALYSIS = ReviewAnalysis(
    verdict="patch_incorrect",
    summary="One issue was found.",
    findings=[
        ReviewFinding(
            title="Handle empty input",
            priority="P1",
            path="src/app.py",
            line=10,
            explanation="Empty input raises an exception.",
        )
    ],
)


STATUS_CALLS: list[ReviewStatusInput] = []
FETCH_ERROR: Exception | None = None


@workflows.activity(name="mistral_review-filter_event")
async def fake_filter(event: github.Event) -> ReviewDecision:
    return ReviewDecision(status="ready", plan=PLAN)


@workflows.activity(name="mistral_review-fetch_context")
async def fake_fetch(plan: ReviewPlan) -> ReviewContext:
    if FETCH_ERROR is not None:
        raise FETCH_ERROR
    return CONTEXT


@workflows.activity(name="mistral_review-status")
async def fake_status(input: ReviewStatusInput) -> ReviewStatusState:
    STATUS_CALLS.append(input)
    if input.status == "starting":
        return ReviewStatusState(
            head_sha=CONTEXT.head_sha,
            status_comment_id=999,
        )
    assert input.state is not None
    return input.state


@workflows.activity(name="mistral_review-analyze")
async def fake_analyze(input: AnalyzeReviewInput) -> ReviewAnalysis:
    return ANALYSIS


@workflows.activity(name="mistral_review-publish")
async def fake_publish(input: PublishReviewInput) -> PublicationResult:
    return PublicationResult(inline_created=1, summary_status="created")


async def test_workflow_orchestrates_review_and_publication(temporal_env):
    global FETCH_ERROR
    STATUS_CALLS.clear()
    FETCH_ERROR = None
    rate_limit = get_rate_limit(real_activities.fetch_review_context)
    assert rate_limit is not None
    rate_queue = f"test-task-queue-{rate_limit.task_queue_suffix}"
    fakes = [fake_filter, fake_fetch, fake_status, fake_analyze, fake_publish]

    async with create_test_worker(
        temporal_env,
        workflows=[MistralReviewWorkflow],
        activities=fakes,
    ):
        async with Worker(
            temporal_env.client,
            task_queue=rate_queue,
            workflows=[],
            activities=[fake_fetch, fake_status, fake_publish],
        ):
            handle = await temporal_env.client.start_workflow(
                "mistral-review",
                {
                    "method": "POST",
                    "headers": {
                        "x-github-event": "custom",
                        "x-github-delivery": "delivery-1",
                    },
                    "body": {"action": "created"},
                },
                id="test-mistral-review",
                task_queue="test-task-queue",
                execution_timeout=timedelta(seconds=10),
            )
            result = await asyncio.wait_for(handle.result(), timeout=15)

    assert result["status"] == "completed"
    assert result["delivery_id"] == "delivery-1"
    assert result["findings"] == 1
    assert result["publication"]["inline_created"] == 1
    assert result["publication"]["summary_status"] == "created"
    assert [call.status for call in STATUS_CALLS] == [
        "starting",
        "running",
        "completed",
    ]


async def test_workflow_marks_failed_status_when_fetch_fails(temporal_env):
    global FETCH_ERROR
    STATUS_CALLS.clear()
    FETCH_ERROR = RuntimeError("fetch failed")
    rate_limit = get_rate_limit(real_activities.fetch_review_context)
    assert rate_limit is not None
    rate_queue = f"test-task-queue-{rate_limit.task_queue_suffix}"
    fakes = [fake_filter, fake_fetch, fake_status, fake_analyze, fake_publish]

    try:
        async with create_test_worker(
            temporal_env,
            workflows=[MistralReviewWorkflow],
            activities=fakes,
        ):
            async with Worker(
                temporal_env.client,
                task_queue=rate_queue,
                workflows=[],
                activities=[fake_fetch, fake_status, fake_publish],
            ):
                handle = await temporal_env.client.start_workflow(
                    "mistral-review",
                    {
                        "method": "POST",
                        "headers": {
                            "x-github-event": "custom",
                            "x-github-delivery": "delivery-1",
                        },
                        "body": {"action": "created"},
                    },
                    id="test-mistral-review-failure",
                    task_queue="test-task-queue",
                    execution_timeout=timedelta(seconds=10),
                )
                with pytest.raises(Exception):
                    await asyncio.wait_for(handle.result(), timeout=15)
    finally:
        FETCH_ERROR = None

    assert [call.status for call in STATUS_CALLS] == ["starting", "failed"]
    assert STATUS_CALLS[-1].error == "Review step failed: fetching context"
