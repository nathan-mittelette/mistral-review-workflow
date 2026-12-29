from datetime import timedelta

import mistralai.workflows as workflows
from mistralai.workflows.plugins.triggers import github

from .activities import (
    analyze_review,
    fetch_review_context,
    filter_github_event,
    publish_review,
    review_status,
)
from .models import (
    AnalyzeReviewInput,
    PublishReviewInput,
    ReviewOutcome,
    ReviewStatusInput,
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
        status = await review_status(
            ReviewStatusInput(plan=plan, status="starting")
        )
        step = "fetching context"
        try:
            context = await fetch_review_context(plan)
            step = "analyzing review"
            status = await review_status(
                ReviewStatusInput(
                    plan=plan,
                    status="running",
                    state=status,
                )
            )
            analysis = await analyze_review(
                AnalyzeReviewInput(plan=plan, context=context)
            )

            step = "publishing review"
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
        except Exception:
            await review_status(
                ReviewStatusInput(
                    plan=plan,
                    status="failed",
                    state=status,
                    error=f"Review step failed: {step}",
                )
            )
            raise

        await review_status(
            ReviewStatusInput(
                plan=plan,
                status="completed",
                state=status,
            )
        )
        return ReviewOutcome(
            status="completed",
            delivery_id=plan.target.delivery_id,
            findings=len(analysis.findings),
            publication=publication,
        )
