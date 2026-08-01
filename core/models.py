"""Canonical model aliases for provider-specific model IDs."""

from typing import Mapping

MODEL_ID_MAP: Mapping[str, Mapping[str, str]] = {
    "kimi-k3": {
        "openrouter": "moonshotai/kimi-k3",
        "moonshot": "kimi-k3",
    },
    "deepseek-v4-flash": {
        "openrouter": "deepseek/deepseek-v4-flash-0731",
        "deepseek": "deepseek-v4-flash",
    },
}


def resolve_model_id(model_id: str, provider: str) -> str:
    """Resolve a portable model alias for a specific provider."""
    return MODEL_ID_MAP.get(model_id, {}).get(provider, model_id)
