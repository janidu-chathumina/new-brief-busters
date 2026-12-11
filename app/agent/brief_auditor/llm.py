"""LLM strategy: one place that builds the Strands model, chosen by the LLM_PROVIDER env var.

- bedrock (default): Amazon Bedrock through Strands' BedrockModel. Uses the AWS role.
- tr: Thomson Reuters hosted Anthropic models (AI platform). A token API exchanges the
  workspace ID for an Anthropic key; Strands' AnthropicModel then calls Anthropic with it.
  Same flow as pagero-workflow-core's AnthropicProvider.

judge.py and chat.py call build_model(); nothing else knows which provider is in use.
"""
from __future__ import annotations

import threading
import time

from . import config

# Keys from the token API expire. Pagero renews at 45 min; we do the same.
_TR_KEY_MAX_AGE = 2700.0
_tr_lock = threading.Lock()
_tr_key: tuple[str, float] | None = None  # (api key, time.monotonic() when fetched)


def _bedrock(model_id: str, max_tokens: int, temperature: float):
    """Bedrock model, sending `temperature` only to models that still accept it.

    Why: Anthropic removed temperature/top_p/top_k from Sonnet 5 and Opus 4.7 onwards;
    those models answer a request carrying any of them with ValidationException, which
    is caught per call and silently drops the judgement. Sending temperature=0 to
    ESCALATE_MODEL_ID=global.anthropic.claude-sonnet-5-5 failed every escalation that
    way. Strands leaves a field out of inferenceConfig when its value is None, so None
    is how the parameter is dropped. Those models are steered by prompt instead; our
    judge prompt already pins the answer to a fixed JSON shape.
    """
    from strands.models import BedrockModel
    if not config.model_takes_temperature(model_id):
        temperature = None
    extra = {}
    if config.PROMPT_CACHE:
        from strands.models.model import CacheConfig
        extra["cache_config"] = CacheConfig(strategy="anthropic", system_prompt_ttl=True, messages_ttl=False)
    return BedrockModel(model_id=model_id, temperature=temperature, max_tokens=max_tokens,
                        region_name=config.AWS_REGION, **extra)


def _tr_api_key() -> str:
    """Return a cached TR Anthropic key, fetching a new one when missing or older than 45 min.

    shortcut: no renewal after a 401 mid-window (pagero does it), and WORKSPACE_ID comes
    from the env only, not Secrets Manager; add both if a run outlives the key.
    """
    global _tr_key
    with _tr_lock:
        if _tr_key and time.monotonic() - _tr_key[1] < _TR_KEY_MAX_AGE:
            return _tr_key[0]
        if not config.TR_TOKEN_API or not config.TR_WORKSPACE_ID:
            raise RuntimeError("LLM_PROVIDER=tr needs TR_TOKEN_API and WORKSPACE_ID")
        import httpx
        r = httpx.post(config.TR_TOKEN_API, json={"workspace_id": config.TR_WORKSPACE_ID}, timeout=30)
        r.raise_for_status()
        key = r.json().get("anthropic_api_key")
        if not key:
            raise RuntimeError("TR token response has no 'anthropic_api_key'")  # never log the body
        _tr_key = (key, time.monotonic())
        return key


def _tr(model_id: str, max_tokens: int, temperature: float):
    from strands.models.anthropic import AnthropicModel
    # Pin the API version: Strands' newer default refuses the temperature param (Claude 4.7+ only).
    args = {"api_key": _tr_api_key(), "default_headers": {"anthropic-version": "2023-06-01"}}
    return AnthropicModel(client_args=args, model_id=model_id,
                          max_tokens=max_tokens, params={"temperature": temperature})


STRATEGIES = {"bedrock": _bedrock, "tr": _tr}


def build_model(model_id: str | None = None, max_tokens: int = 400, temperature: float = 0,
                *, provider: str | None = None):
    """Build the Strands model for the provider in config.LLM_PROVIDER.

    Takes an optional model ID (default config.MODEL_ID), max output tokens and temperature.
    Why: a new model object per call picks up a renewed TR key and keeps calls independent.
    """
    return STRATEGIES[provider or config.LLM_PROVIDER](model_id or config.MODEL_ID, max_tokens, temperature)
