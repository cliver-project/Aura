"""cliver model-binding resolution from Aura settings."""

from __future__ import annotations

import pytest

from aura.services.llm_binding import (
    CliverConfigError,
    infer_provider_name,
    resolve_cliver_binding,
)


def test_explicit_deepseek_preset() -> None:
    binding = resolve_cliver_binding(
        {
            "cliver_provider": "deepseek-anthropic",
            "cliver_api_key": "key",
            "cliver_model": "deepseek-v4-flash",
            "cliver_base_url": "https://api.deepseek.com/anthropic",
        },
        environ={},
    )

    assert binding.model == "deepseek-v4-flash"
    assert binding.api_key == "key"
    assert binding.protocol == "anthropic"
    assert binding.provider_name == "deepseek"
    assert binding.base_url == "https://api.deepseek.com/anthropic"


def test_explicit_glm_preset() -> None:
    binding = resolve_cliver_binding(
        {
            "cliver_provider": "glm",
            "cliver_api_key": "key",
            "cliver_model": "glm-5.3",
        },
        environ={},
    )
    assert binding.protocol == "openai"
    assert binding.provider_name == "glm"
    assert binding.base_url == ""


def test_preset_does_not_borrow_anthropic_credentials() -> None:
    with pytest.raises(CliverConfigError):
        resolve_cliver_binding(
            {
                "cliver_provider": "deepseek",
                "cliver_model": "m",
                "anthropic_auth_token": "other-key",
            },
            environ={"ANTHROPIC_AUTH_TOKEN": "env-key"},
        )


def test_custom_requires_base_url() -> None:
    with pytest.raises(CliverConfigError, match="cliver_base_url"):
        resolve_cliver_binding(
            {
                "cliver_provider": "custom",
                "cliver_api_key": "key",
                "cliver_model": "m",
            },
            environ={},
        )


def test_custom_infers_provider_and_validates_protocol() -> None:
    binding = resolve_cliver_binding(
        {
            "cliver_provider": "custom",
            "cliver_protocol": "openai",
            "cliver_base_url": "https://api.openai.com/v1",
            "cliver_api_key": "key",
            "cliver_model": "m",
        },
        environ={},
    )
    assert binding.provider_name == "openai"
    assert binding.protocol == "openai"

    with pytest.raises(CliverConfigError, match="cliver_protocol"):
        resolve_cliver_binding(
            {
                "cliver_provider": "custom",
                "cliver_protocol": "grpc",
                "cliver_base_url": "https://example.com",
                "cliver_api_key": "key",
                "cliver_model": "m",
            },
            environ={},
        )


def test_auto_falls_back_to_anthropic_settings() -> None:
    binding = resolve_cliver_binding(
        {
            "anthropic_base_url": "https://api.deepseek.com/anthropic",
            "anthropic_auth_token": "key",
            "anthropic_model": "deepseek-v4-flash",
        },
        environ={},
    )
    assert binding.api_key == "key"
    assert binding.model == "deepseek-v4-flash"
    assert binding.base_url == "https://api.deepseek.com/anthropic"
    assert binding.protocol == "anthropic"
    assert binding.provider_name == "deepseek"
    assert binding.provider is None


def test_auto_falls_back_to_environment() -> None:
    binding = resolve_cliver_binding(
        {},
        environ={
            "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
            "ANTHROPIC_AUTH_TOKEN": "env-key",
            "ANTHROPIC_MODEL": "deepseek-v4-flash",
        },
    )
    assert binding.api_key == "env-key"
    assert binding.model == "deepseek-v4-flash"
    assert binding.provider_name == "deepseek"


def test_auto_missing_model_or_key_never_includes_key() -> None:
    with pytest.raises(CliverConfigError) as caught:
        resolve_cliver_binding(
            {"cliver_api_key": "super-secret", "cliver_model": ""},
            environ={},
        )
    assert "super-secret" not in str(caught.value)


def test_auto_empty_base_url_uses_protocol_provider() -> None:
    binding = resolve_cliver_binding(
        {"cliver_api_key": "key", "cliver_model": "m", "cliver_protocol": "openai"},
        environ={},
    )
    assert binding.base_url == ""
    assert binding.provider_name == "openai"
    assert binding.protocol == "openai"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.deepseek.com/anthropic", "deepseek"),
        ("https://api.minimax.chat/anthropic", "minimax"),
        ("https://api.minimaxi.com/anthropic", "minimax"),
        ("https://open.bigmodel.cn/api/anthropic", "glm"),
        ("https://api.anthropic.com", "anthropic"),
        ("https://api.openai.com/v1", "openai"),
        ("https://example.com", None),
    ],
)
def test_infer_provider_name(url: str, expected: str | None) -> None:
    assert infer_provider_name(url) == expected


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(CliverConfigError, match="cliver_provider"):
        resolve_cliver_binding({"cliver_provider": "unknown"}, environ={})
