from datetime import timedelta

import mistralai.workflows as workflows
from mistralai.workflows.plugins.triggers import github

from .activities import (
    analyze_review,
    fetch_review_context,
    filter_github_event,
    publish_review,
)
from .models import (
    AnalyzeReviewInput,
    PublishReviewInput,
    ReviewOutcome,
)


@workflows.workflow.define(
    name="mistral-review",
    execution_timeout=timedelta(hours=1),
)
class MistralReviewWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, event: github.Event) -> ReviewOutcome:
        decision = await filter_github_event(event)
        if decision.status == "ignored" or decision.plan is None:
            return ReviewOutcome(status="ignored", reason=decision.reason)

        plan = decision.plan
        context = await fetch_review_context(plan)
        analysis = await analyze_review(
            AnalyzeReviewInput(plan=plan, context=context)
        )

        publication = None
        if plan.config.post_inline_comments or plan.config.post_summary:
            publication = await publish_review(
                PublishReviewInput(
                    plan=plan,
                    head_sha=context.head_sha,
                    files=context.files,
                    analysis=analysis,
                )
            )

        return ReviewOutcome(
            status="completed",
            delivery_id=plan.target.delivery_id,
            findings=len(analysis.findings),
            publication=publication,
        )
