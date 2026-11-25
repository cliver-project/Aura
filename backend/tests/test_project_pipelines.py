"""Project-level pipeline registry tests.

Project pipelines describe how a project is built. They are deliberately
separate from requirement-level skill pipelines: harness builder steps are
contract/form steps, not skill invocations.
"""

from __future__ import annotations

import pytest

from aura.services.project_pipelines import (
    DEFAULT_PROJECT_PIPELINES,
    ProjectPipelineError,
    default_pipeline_for_kind,
    get_project_pipeline,
    list_project_pipelines,
)


def test_registry_has_a_pipeline_for_each_project_kind() -> None:
    assert default_pipeline_for_kind("code") == "code-default"
    assert default_pipeline_for_kind("harness") == "harness-builder"
    assert set(DEFAULT_PROJECT_PIPELINES) == {"code-default", "harness-builder"}


def test_harness_pipeline_exposes_the_builder_steps() -> None:
    pipeline = get_project_pipeline("harness-builder")
    assert pipeline is not None
    assert pipeline.kind == "harness"
    assert [step.id for step in pipeline.steps] == [
        "basics",
        "input",
        "output",
        "skill",
        "pipeline",
        "server",
        "evals",
        "review",
    ]


def test_list_can_filter_by_kind() -> None:
    all_pipelines = list_project_pipelines()
    assert {item["name"] for item in all_pipelines} == {
        "code-default",
        "harness-builder",
    }

    harness = list_project_pipelines("harness")
    assert [item["name"] for item in harness] == ["harness-builder"]

    code = list_project_pipelines("code")
    assert [item["name"] for item in code] == ["code-default"]


def test_unknown_kind_and_pipeline_are_rejected() -> None:
    with pytest.raises(ProjectPipelineError):
        default_pipeline_for_kind("agent")
    with pytest.raises(ProjectPipelineError):
        list_project_pipelines("agent")
    assert get_project_pipeline("missing") is None
