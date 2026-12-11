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


# One bedrock-runtime client per region for the whole process (boto3 clients are thread-safe).
_clients: dict[str, object] = {}
_clients_lock = threading.Lock()


def _bedrock_client(region: str, client_config=None):
    """The shared bedrock-runtime client for `region`, created on first use.

    Why: BedrockModel builds a new boto3 Session and client in its constructor, and the
    judge builds a model for every call (up to 8 at once). Each new client loads the
    service model again and opens a new TLS connection. One shared client keeps its
    connections open between calls, so a call starts sooner. It does not change any
    request we send.
    """
    with _clients_lock:
        client = _clients.get(region)
        if client is None:
            import boto3
            from botocore.config import Config
            pool = Config(max_pool_connections=config.BEDROCK_MAX_POOL_CONNECTIONS)
            cfg = client_config.merge(pool) if client_config is not None else pool
            client = _clients[region] = boto3.Session().client("bedrock-runtime", config=cfg, region_name=region)
        return client


def reset_clients() -> None:
    """Forget the shared clients (tests; a later call creates a fresh one)."""
    with _clients_lock:
        _clients.clear()


class _SharedClientSession:
    """Stands in for boto3.Session when BedrockModel is built: hands it the shared client.

    BedrockModel only reads `region_name` and calls `client(...)` on the session it gets.
    Each model keeps its own config and state; only the HTTP client is shared.
    """

    def __init__(self, region: str):
        self.region_name = region

    def client(self, service_name: str, config=None, endpoint_url=None, region_name=None):
        if service_name != "bedrock-runtime" or endpoint_url:
            raise ValueError("the shared session only serves the default bedrock-runtime endpoint")
        return _bedrock_client(region_name or self.region_name, config)


def _bedrock(model_id: str, max_tokens: int, temperature: float, effort: str = ""):
    """Bedrock model, sending `temperature` only to models that still accept it.

    Why: Anthropic removed temperature/top_p/top_k from Sonnet 5 and Opus 4.7 onwards;
    those models answer a request carrying any of them with ValidationException, which
    is caught per call and silently drops the judgement. Sending temperature=0 to
    ESCALATE_MODEL_ID=global.anthropic.claude-sonnet-5-5 failed every escalation that
    way. Strands leaves a field out of inferenceConfig when its value is None, so None
    is how the parameter is dropped. Those models are steered by prompt instead; our
    judge prompt already pins the answer to a fixed JSON shape.
    `effort` (config.EFFORT_LEVELS) goes to thinking models only, as Anthropic's
    output_config in the request's additional fields; "" sends nothing (model default).
    """
    from strands.models import BedrockModel
    if not config.model_takes_temperature(model_id):
        temperature = None
    extra = {}
    if config.PROMPT_CACHE:
        from strands.models.model import CacheConfig
        extra["cache_config"] = CacheConfig(strategy="anthropic", system_prompt_ttl=True, messages_ttl=False)
    if effort and config.model_takes_effort(model_id):
        extra["additional_request_fields"] = {"output_config": {"effort": effort}}
    return BedrockModel(model_id=model_id, temperature=temperature, max_tokens=max_tokens,
                        boto_session=_SharedClientSession(config.AWS_REGION), **extra)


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


def _tr(model_id: str, max_tokens: int, temperature: float, effort: str = ""):
    from strands.models.anthropic import AnthropicModel
    # Pin the API version: Strands' newer default refuses the temperature param (Claude 4.7+ only).
    args = {"api_key": _tr_api_key(), "default_headers": {"anthropic-version": "2023-06-01"}}
    params = {"temperature": temperature}
    if effort and config.model_takes_effort(model_id):
        params["output_config"] = {"effort": effort}
    return AnthropicModel(client_args=args, model_id=model_id, max_tokens=max_tokens, params=params)


STRATEGIES = {"bedrock": _bedrock, "tr": _tr}


def build_model(model_id: str | None = None, max_tokens: int = 400, temperature: float = 0,
                *, provider: str | None = None, effort: str = ""):
    """Build the Strands model for the provider in config.LLM_PROVIDER.

    Takes an optional model ID (default config.MODEL_ID), max output tokens, temperature and
    effort (thinking models only; "" = the model's default).
    Why: a new model object per call picks up a renewed TR key and keeps calls independent.
    On Bedrock the models share one HTTP client (_bedrock_client), so building one is cheap.
    """
    model_id = model_id or config.MODEL_ID
    strategy = STRATEGIES[provider or config.LLM_PROVIDER]
    return strategy(model_id, max_tokens, temperature, effort) if effort else strategy(model_id, max_tokens, temperature)
