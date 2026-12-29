import mistralai.workflows as workflows
from mistralai.workflows.core.activity import get_all_temporal_activities

from worker.workflows.mistral_review import MistralReviewWorkflow


def test_mistral_review_workflow_is_discovered():
    discovered = workflows.discover_all_workflows_in_package("worker.workflows")

    assert MistralReviewWorkflow in discovered
    definitions = [workflows.get_workflow_definition(cls) for cls in discovered]
    assert "mistral-review" in {definition.name for definition in definitions}


def test_mistral_review_activities_are_registered():
    names = {activity.__name__ for activity in get_all_temporal_activities()}

    assert {
        "mistral_review-filter_event",
        "mistral_review-fetch_context",
        "mistral_review-analyze",
        "mistral_review-status",
        "mistral_review-publish",
    } <= names
