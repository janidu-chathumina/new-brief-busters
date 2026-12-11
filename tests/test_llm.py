"""LLM strategy: LLM_PROVIDER picks the backend; the TR key is cached and renewed."""
import pytest

from brief_auditor import config, llm


def test_bedrock_is_default_and_keeps_its_settings(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "bedrock")
    m = llm.build_model("global.anthropic.claude-haiku-4-5-20251001-v1:0", 123)
    assert type(m).__name__ == "BedrockModel"
    cfg = m.get_config()
    assert cfg["model_id"].endswith("haiku-4-5-20251001-v1:0") and cfg["max_tokens"] == 123
    assert cfg["temperature"] == 0


def test_bedrock_drops_temperature_for_models_that_reject_it(monkeypatch):
    """Sonnet 5 and Opus 4.7+ removed temperature: sending it is a ValidationException.

    Strands leaves a field out of inferenceConfig when it is None, so dropping the
    parameter is how those models are called. An unknown ID is treated as new (drop it):
    leaving temperature out works everywhere, sending it fails the whole call. Escalation
    to claude-sonnet-5-5 failed on every item before this.
    """
    monkeypatch.setattr(config, "LLM_PROVIDER", "bedrock")
    for model_id in ("global.anthropic.claude-sonnet-5-5", "global.anthropic.claude-opus-4-7",
                     "some-model-we-have-never-seen"):
        assert llm.build_model(model_id, 123).get_config()["temperature"] is None, model_id
    # Models that still take it keep it: temperature=0 is what makes the judge stable.
    for model_id in ("global.anthropic.claude-haiku-4-5-20251001-v1:0",
                     "global.anthropic.claude-sonnet-4-6"):
        assert llm.build_model(model_id, 123).get_config()["temperature"] == 0, model_id


def test_tr_builds_anthropic_model_with_fetched_key(monkeypatch):
    pytest.importorskip("anthropic")
    monkeypatch.setattr(config, "LLM_PROVIDER", "tr")
    monkeypatch.setattr(llm, "_tr_api_key", lambda: "k-test")
    m = llm.build_model("claude-haiku-4-5", 99)
    assert type(m).__name__ == "AnthropicModel"
    cfg = m.get_config()
    assert cfg["model_id"] == "claude-haiku-4-5" and cfg["max_tokens"] == 99
    assert cfg["params"] == {"temperature": 0}


def test_tr_key_is_cached_then_renewed(monkeypatch):
    monkeypatch.setattr(config, "TR_TOKEN_API", "https://tokens.test/v1/anthropic/token")
    monkeypatch.setattr(config, "TR_WORKSPACE_ID", "ws-1")
    monkeypatch.setattr(llm, "_tr_key", None)
    calls = []

    class Resp:
        def raise_for_status(self): pass
        def json(self): return {"anthropic_api_key": f"key{len(calls)}"}

    def post(url, json, timeout):
        calls.append((url, json))
        return Resp()

    import httpx
    monkeypatch.setattr(httpx, "post", post)
    assert llm._tr_api_key() == "key1" and llm._tr_api_key() == "key1"
    assert calls == [("https://tokens.test/v1/anthropic/token", {"workspace_id": "ws-1"})]
    t = llm._tr_key[1]
    monkeypatch.setattr(llm, "_tr_key", (llm._tr_key[0], t - llm._TR_KEY_MAX_AGE - 1))
    assert llm._tr_api_key() == "key2"


def test_tr_without_config_fails_clearly(monkeypatch):
    monkeypatch.setattr(config, "TR_TOKEN_API", "")
    monkeypatch.setattr(llm, "_tr_key", None)
    with pytest.raises(RuntimeError, match="TR_TOKEN_API"):
        llm._tr_api_key()


def test_dotenv_fills_unset_vars_only(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nLLM_X_NEW=from-file\nexport LLM_X_QUOTED='q v'\nLLM_X_SET=file\nbad line\n")
    monkeypatch.delenv("LLM_X_NEW", raising=False)
    monkeypatch.delenv("LLM_X_QUOTED", raising=False)
    monkeypatch.setenv("LLM_X_SET", "shell")
    config.load_dotenv(env)
    import os
    assert (os.environ["LLM_X_NEW"], os.environ["LLM_X_QUOTED"], os.environ["LLM_X_SET"]) == ("from-file", "q v", "shell")
    monkeypatch.delenv("LLM_X_NEW"); monkeypatch.delenv("LLM_X_QUOTED")
    config.load_dotenv(tmp_path / "missing.env")  # no file: no error


def test_unknown_provider_fails_at_import(monkeypatch):
    import importlib
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        importlib.reload(config)
    monkeypatch.setenv("LLM_PROVIDER", "bedrock")  # not delenv: a local .env would fill in "tr"
    importlib.reload(config)


def test_thinking_models_get_room_to_think(monkeypatch):
    """Sonnet 5.5 thinks before it answers; 1200 tokens cut the forced call off
    (MaxTokensReachedException, exam brief 31). Haiku 4.5 keeps the small cap."""
    from brief_auditor import judge
    monkeypatch.setattr(config, "LLM_PROVIDER", "bedrock")
    big = judge._new_agent("s", "global.anthropic.claude-sonnet-5-5").model.get_config()["max_tokens"]
    small = judge._new_agent("s", "global.anthropic.claude-haiku-4-5-20251001-v1:0").model.get_config()["max_tokens"]
    assert big == config.THINKING_MAX_TOKENS and small == config.JUDGE_MAX_TOKENS


def test_bedrock_models_share_one_client(monkeypatch):
    """Every model reuses one bedrock-runtime client (no new session and connection per call)."""
    monkeypatch.setattr(config, "LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    llm.reset_clients()
    a = llm.build_model("global.anthropic.claude-haiku-4-5-20251001-v1:0", 100)
    b = llm.build_model("global.anthropic.claude-sonnet-5-5", 200)
    assert a is not b and a.client is b.client
    assert a.client.meta.region_name == config.AWS_REGION
    assert a.client.meta.config.max_pool_connections == config.BEDROCK_MAX_POOL_CONNECTIONS
    llm.reset_clients()


def test_effort_goes_only_to_thinking_models(monkeypatch):
    """Haiku 4.5 rejects `effort`, so it is sent only to models without temperature."""
    monkeypatch.setattr(config, "LLM_PROVIDER", "bedrock")
    sonnet = llm.build_model("global.anthropic.claude-sonnet-5-5", 100, effort="low").get_config()
    assert sonnet["additional_request_fields"] == {"output_config": {"effort": "low"}}
    haiku = llm.build_model("global.anthropic.claude-haiku-4-5-20251001-v1:0", 100, effort="low").get_config()
    assert not haiku.get("additional_request_fields")
    assert not llm.build_model("global.anthropic.claude-sonnet-5-5", 100).get_config().get("additional_request_fields")


def test_prompt_cache_sets_cache_config_for_bedrock(monkeypatch):
    """PROMPT_CACHE=1 turns on Strands' Anthropic cache strategy on the system prompt; off by
    default, nothing is set (no behavior or cost change until an eval run turns it on)."""
    monkeypatch.setattr(config, "LLM_PROVIDER", "bedrock")
    monkeypatch.setattr(config, "PROMPT_CACHE", False)
    assert llm.build_model("global.anthropic.claude-sonnet-5-5", 100).get_config().get("cache_config") is None
    monkeypatch.setattr(config, "PROMPT_CACHE", True)
    cache_config = llm.build_model("global.anthropic.claude-sonnet-5-5", 100).get_config()["cache_config"]
    assert cache_config.strategy == "anthropic" and cache_config.system_prompt_ttl is True


def test_eval_prices_each_model_and_the_cache():
    from tools.eval.run import model_usd
    stats = {"tokens_by_model": {
        "global.anthropic.claude-haiku-4-5-20251001-v1:0": {"input": 1_000_000, "output": 0, "cache_read": 0, "cache_write": 0},
        "global.anthropic.claude-sonnet-5-5": {"input": 1_000_000, "output": 100_000, "cache_read": 500_000, "cache_write": 0}}}
    # Haiku 4.5: 1.00; Sonnet 5.5: 0.5M x 2.00 + 0.1M x 10.00 + 0.5M x 0.10 = 1.00 + 1.00 + 0.05
    assert model_usd(stats) == pytest.approx(3.05)
    assert model_usd({"tokens_by_model": {"unknown-model": {"input": 1, "output": 1, "cache_read": 0, "cache_write": 0}}}) is None
    assert model_usd({}) == 0.0
