"""Project-level pipelines.

A project pipeline describes how a project is built and which UI owns it. It is
separate from requirement-level skill pipelines: a harness project is guided by
the deterministic builder steps, while a code project follows the coding
pipeline. Keeping the registry here lets project creation choose a pipeline
without adding a generic workflow engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PROJECT_KINDS = ("code", "harness")
CODE_PIPELINE = "code-default"
HARNESS_PIPELINE = "harness-builder"


class ProjectPipelineError(ValueError):
    """A project kind or pipeline is unknown or incompatible."""


@dataclass(frozen=True)
class ProjectPipelineStep:
    id: str
    title: str
    description: str = ""


@dataclass(frozen=True)
class ProjectPipeline:
    name: str
    title: str
    kind: str
    description: str
    steps: tuple[ProjectPipelineStep, ...]


_CODE_STEPS = (
    ProjectPipelineStep("refine", "Refine", "Turn the idea into a working requirement."),
    ProjectPipelineStep("spec", "Specify", "Write the technical specification."),
    ProjectPipelineStep("challenge", "Challenge", "Review the spec from three adversarial angles."),
    ProjectPipelineStep("consolidate", "Consolidate", "Merge the reviews into one plan."),
    ProjectPipelineStep("implement", "Implement", "Implement the change and open a pull request."),
    ProjectPipelineStep("verify", "Verify", "Run the verification suite and publish the result."),
    ProjectPipelineStep("code_review", "Code review", "Review the pull request."),
    ProjectPipelineStep("awaiting_merge", "Awaiting merge", "Stop until the human owner merges."),
)

_HARNESS_STEPS = (
    ProjectPipelineStep("basics", "Basics", "Name the harness and state its promise."),
    ProjectPipelineStep("input", "Input contract", "Define the fields the user must provide."),
    ProjectPipelineStep("output", "Output contract", "Define the result the harness returns."),
    ProjectPipelineStep("skill", "Skill instructions", "Tell the agent what to ask and how to verify."),
    ProjectPipelineStep("pipeline", "Pipeline", "Map capabilities to MCP servers and tools."),
    ProjectPipelineStep("server", "MCP server", "Edit the bundled standalone server."),
    ProjectPipelineStep("evals", "Eval cases", "Keep the golden inputs and expected results."),
    ProjectPipelineStep("review", "Review", "Validate, run evals, and export a stable commit."),
)

DEFAULT_PROJECT_PIPELINES: dict[str, ProjectPipeline] = {
    CODE_PIPELINE: ProjectPipeline(
        name=CODE_PIPELINE,
        title="Code delivery",
        kind="code",
        description="The requirement pipeline that refines, implements, verifies, and reviews code.",
        steps=_CODE_STEPS,
    ),
    HARNESS_PIPELINE: ProjectPipeline(
        name=HARNESS_PIPELINE,
        title="Harness builder",
        kind="harness",
        description="The deterministic builder that turns a skill and contracts into an exported harness.",
        steps=_HARNESS_STEPS,
    ),
}


def _view(pipeline: ProjectPipeline) -> dict[str, Any]:
    return {
        "name": pipeline.name,
        "title": pipeline.title,
        "kind": pipeline.kind,
        "description": pipeline.description,
        "steps": [
            {"id": step.id, "title": step.title, "description": step.description}
            for step in pipeline.steps
        ],
    }


def list_project_pipelines(kind: str | None = None) -> list[dict[str, Any]]:
    """List pipelines, optionally restricted to one project kind."""
    if kind is not None and kind not in PROJECT_KINDS:
        raise ProjectPipelineError(f"unknown project kind: {kind}")
    return [
        _view(pipeline)
        for pipeline in DEFAULT_PROJECT_PIPELINES.values()
        if kind is None or pipeline.kind == kind
    ]


def get_project_pipeline(name: str) -> ProjectPipeline | None:
    return DEFAULT_PROJECT_PIPELINES.get(name)


def default_pipeline_for_kind(kind: str) -> str:
    if kind == "code":
        return CODE_PIPELINE
    if kind == "harness":
        return HARNESS_PIPELINE
    raise ProjectPipelineError(f"unknown project kind: {kind}")


def validate_project_pipeline(kind: str, name: str) -> ProjectPipeline:
    """Return the pipeline when it exists and belongs to ``kind``."""
    pipeline = get_project_pipeline(name)
    if pipeline is None:
        raise ProjectPipelineError(f"unknown project pipeline: {name}")
    if pipeline.kind != kind:
        raise ProjectPipelineError(
            f"project pipeline '{name}' is for {pipeline.kind} projects, not {kind}"
        )
    return pipeline


__all__ = [
    "CODE_PIPELINE",
    "DEFAULT_PROJECT_PIPELINES",
    "HARNESS_PIPELINE",
    "PROJECT_KINDS",
    "ProjectPipeline",
    "ProjectPipelineError",
    "ProjectPipelineStep",
    "default_pipeline_for_kind",
    "get_project_pipeline",
    "list_project_pipelines",
    "validate_project_pipeline",
]
