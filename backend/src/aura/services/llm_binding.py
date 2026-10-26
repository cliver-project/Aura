"""Resolve Aura's cliver settings into a cliver-core LLM binding.

The binding is constructed only; cliver builds the provider lazily on first
use. No network call happens here, and secrets never appear in error text.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from cliver_core import ModelBinding, presets

PROVIDER_HOSTS = {
    "api.deepseek.com": "deepseek",
    "api.minimax.chat": "minimax",
    "api.minimaxi.com": "minimax",
    "open.bigmodel.cn": "glm",
    "api.anthropic.com": "anthropic",
    "api.openai.com": "openai",
}
PRESETS = {
    "deepseek": presets.deepseek,
    "deepseek-anthropic": presets.deepseek_anthropic,
    "minimax-anthropic": presets.minimax_anthropic,
    "glm": presets.glm,
    "glm-anthropic": presets.glm_anthropic,
}
PROTOCOLS = {"anthropic", "openai"}


class CliverConfigError(ValueError):
    """The cliver model settings are incomplete or invalid."""


def infer_provider_name(base_url: str) -> str | None:
    """Select the cliver brand behavior for a base URL, when known."""
    if not base_url:
        return None
    parsed = urlparse(base_url if "://" in base_url else f"//{base_url}", scheme="https")
    host = (parsed.hostname or "").lower()
    for known, provider in PROVIDER_HOSTS.items():
        if host == known or host.endswith(f".{known}"):
            return provider
    return None


def resolve_cliver_binding(
    runtime: Mapping[str, Any],
    environ: Mapping[str, str] | None = None,
) -> ModelBinding:
    """Build the LLM binding for in-process skill pipelines.

    ``runtime`` must be ``SettingsService.effective_raw()`` (real values).
    Explicit presets and custom mode use only ``cliver_*`` fields. Auto mode is
    the only mode that falls back to the existing Claude Code credentials.
    """
    env = environ if environ is not None else os.environ
    provider = _text(runtime.get("cliver_provider"))
    if not provider:
        return _auto_binding(runtime, env)
    if provider == "custom":
        return _custom_binding(runtime)
    factory = PRESETS.get(provider)
    if factory is None:
        raise CliverConfigError(
            "cliver_provider must be auto, custom, "
            + ", ".join(sorted(PRESETS))
            + "."
        )
    model = _required(runtime, "cliver_model", "cliver_model is required for an explicit provider.")
    api_key = _required(runtime, "cliver_api_key", "cliver_api_key is required for an explicit provider.")
    base_url = _text(runtime.get("cliver_base_url"))
    return factory(api_key=api_key, model=model, base_url=base_url)


def _auto_binding(runtime: Mapping[str, Any], environ: Mapping[str, str]) -> ModelBinding:
    protocol = _text(runtime.get("cliver_protocol")).lower() or "anthropic"
    if protocol not in PROTOCOLS:
        raise CliverConfigError("cliver_protocol must be 'anthropic' or 'openai'.")
    base_url = (
        _text(runtime.get("cliver_base_url"))
        or _text(runtime.get("anthropic_base_url"))
        or _text(environ.get("ANTHROPIC_BASE_URL"))
    )
    model = (
        _text(runtime.get("cliver_model"))
        or _text(runtime.get("anthropic_model"))
        or _text(environ.get("ANTHROPIC_MODEL"))
    )
    api_key = (
        _text(runtime.get("cliver_api_key"))
        or _text(runtime.get("anthropic_auth_token"))
        or _text(environ.get("ANTHROPIC_AUTH_TOKEN"))
        or _text(environ.get("ANTHROPIC_API_KEY"))
    )
    if not model:
        raise CliverConfigError(
            "cliver_model is empty and no Anthropic-compatible model is configured. "
            "Set cliver_model in Settings."
        )
    if not api_key:
        raise CliverConfigError(
            "cliver_api_key is empty and no Anthropic-compatible token is configured. "
            "Set cliver_api_key in Settings."
        )
    provider_name = infer_provider_name(base_url) if base_url else protocol
    return ModelBinding.llm(
        model=model,
        api_key=api_key,
        base_url=base_url,
        protocol=protocol,
        provider_name=provider_name,
    )


def _custom_binding(runtime: Mapping[str, Any]) -> ModelBinding:
    protocol = _text(runtime.get("cliver_protocol")).lower() or "anthropic"
    if protocol not in PROTOCOLS:
        raise CliverConfigError("cliver_protocol must be 'anthropic' or 'openai'.")
    model = _required(runtime, "cliver_model", "cliver_model is required for a custom provider.")
    api_key = _required(runtime, "cliver_api_key", "cliver_api_key is required for a custom provider.")
    base_url = _required(runtime, "cliver_base_url", "cliver_base_url is required for a custom provider.")
    return ModelBinding.llm(
        model=model,
        api_key=api_key,
        base_url=base_url,
        protocol=protocol,
        provider_name=infer_provider_name(base_url),
    )


def _required(runtime: Mapping[str, Any], key: str, message: str) -> str:
    value = _text(runtime.get(key))
    if not value:
        raise CliverConfigError(message)
    return value


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""
