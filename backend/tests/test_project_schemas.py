import pytest

from aura.schemas import ProjectCreate, ProjectOut, ProjectUpdate


def test_project_dataset_binding_schema() -> None:
    update = ProjectUpdate(ragflow_dataset_ids=["ds-1", "ds-2"])
    assert update.ragflow_dataset_ids == ["ds-1", "ds-2"]
    assert "ragflow_dataset_ids" in ProjectOut.model_fields


def test_project_kind_selects_the_default_pipeline() -> None:
    code = ProjectCreate(name="Content site", template="python-web")
    assert code.kind == "code"
    assert code.pipeline_template == "code-default"

    harness = ProjectCreate(
        name="Image cutout",
        kind="harness",
        template="image-cutout-white-background",
        pipeline_template="harness-builder",
    )
    assert harness.pipeline_template == "harness-builder"
    assert "kind" in ProjectOut.model_fields
    assert "pipeline_template" in ProjectOut.model_fields


def test_project_rejects_a_pipeline_from_the_wrong_kind() -> None:
    with pytest.raises(ValueError):
        ProjectCreate(
            name="Content site",
            kind="code",
            pipeline_template="harness-builder",
        )
