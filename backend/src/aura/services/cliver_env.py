"""cliver CLI environment values.

The cliver CLI reads its model endpoint from ``CLIVER_*`` environment
variables. Global provider settings live in ``app_settings``; each agent may
override individual variables. The merged mapping is passed to the cliver
subprocess on top of a sanitized inherited environment.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MASK = "********"

# Aura settings key -> cliver CLI environment variable. The provider value is
# normalized separately: "auto"/"custom" resolve through the base URL, so only
# a named brand preset is exported as CLIVER_PROVIDER.
PROVIDER_ENV_MAP: dict[str, str] = {
    "cliver_model": "CLIVER_MODEL",
    "cliver_base_url": "CLIVER_BASE_URL",
    "cliver_api_key": "CLIVER_API_KEY",
    "cliver_protocol": "CLIVER_PROTOCOL",
}
SECRET_ENV_MARKERS = ("TOKEN", "SECRET", "PASSWORD", "KEY")


def is_secret_env_key(key: str) -> bool:
    upper = key.upper()
    return any(marker in upper for marker in SECRET_ENV_MARKERS)


def build_cliver_env(
    runtime: Mapping[str, Any],
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Merge database provider settings with per-agent overrides.

    Empty values are omitted rather than exported, so an empty per-agent value
    cannot accidentally erase a working global default.
    """
    env: dict[str, str] = {}
    for setting_key, env_key in PROVIDER_ENV_MAP.items():
        value = runtime.get(setting_key)
        if value is not None and str(value).strip():
            env[env_key] = str(value)

    provider = str(runtime.get("cliver_provider") or "").strip().lower()
    if provider and provider not in ("auto", "custom"):
        env["CLIVER_PROVIDER"] = provider

    if runtime.get("system_one_enabled"):
        model = str(runtime.get("system_one_model") or "").strip()
        if not model:
            raise ValueError("System One is enabled but no model is configured.")
        env["CLIVER_SYSTEM_ONE_PROVIDER"] = "laya"
        env["CLIVER_SYSTEM_ONE_MODEL"] = model
        device = str(runtime.get("system_one_device") or "").strip()
        if device and device != "auto":
            env["CLIVER_SYSTEM_ONE_DEVICE"] = device
        env["CLIVER_SELECTOR"] = "1"

    for key, value in (overrides or {}).items():
        if value is None or str(value) == "":
            continue
        env[str(key)] = str(value)
    return env


def mask_env(values: Mapping[str, str]) -> dict[str, str]:
    return {
        key: (MASK if value and is_secret_env_key(key) else value)
        for key, value in values.items()
    }


def restore_masked_env(current: Mapping[str, str], updates: Mapping[str, str]) -> dict[str, str]:
    """Keep stored secrets when the client sends the mask back unchanged."""
    restored: dict[str, str] = {}
    for key, value in updates.items():
        if value == MASK and is_secret_env_key(key):
            if key in current:
                restored[key] = current[key]
            continue
        restored[key] = value
    return restored
