"""Tests for the cliver CLI environment builder."""

from __future__ import annotations

from aura.services.cliver_env import (
    MASK,
    build_cliver_env,
    is_secret_env_key,
    mask_env,
    restore_masked_env,
)


def test_build_env_exports_cliver_variables() -> None:
    env = build_cliver_env(
        {
            "cliver_model": "test-model",
            "cliver_base_url": "https://api.example.test",
            "cliver_api_key": "key",
            "cliver_protocol": "anthropic",
        }
    )
    assert env == {
        "CLIVER_MODEL": "test-model",
        "CLIVER_BASE_URL": "https://api.example.test",
        "CLIVER_API_KEY": "key",
        "CLIVER_PROTOCOL": "anthropic",
    }


def test_named_preset_exports_provider_but_auto_and_custom_do_not() -> None:
    deepseek = build_cliver_env({"cliver_provider": "deepseek"})
    assert deepseek["CLIVER_PROVIDER"] == "deepseek"
    auto = build_cliver_env({"cliver_provider": "auto", "cliver_base_url": "https://x"})
    assert "CLIVER_PROVIDER" not in auto
    custom = build_cliver_env({"cliver_provider": "custom"})
    assert "CLIVER_PROVIDER" not in custom


def test_empty_values_are_omitted_and_overrides_win() -> None:
    env = build_cliver_env(
        {"cliver_model": "", "cliver_api_key": "global"},
        {"CLIVER_API_KEY": "per-agent", "CLIVER_TIMEOUT": "10"},
    )
    assert "CLIVER_MODEL" not in env
    assert env["CLIVER_API_KEY"] == "per-agent"
    assert env["CLIVER_TIMEOUT"] == "10"


def test_mask_and_roundtrip_secrets() -> None:
    assert is_secret_env_key("CLIVER_API_KEY")
    assert not is_secret_env_key("CLIVER_MODEL")
    masked = mask_env({"CLIVER_API_KEY": "secret", "CLIVER_MODEL": "m"})
    assert masked == {"CLIVER_API_KEY": MASK, "CLIVER_MODEL": "m"}
    restored = restore_masked_env(
        {"CLIVER_API_KEY": "secret", "CLIVER_MODEL": "m"},
        {"CLIVER_API_KEY": MASK, "CLIVER_MODEL": "m2"},
    )
    assert restored == {"CLIVER_API_KEY": "secret", "CLIVER_MODEL": "m2"}
