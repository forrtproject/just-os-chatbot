import httpx
import pytest

from just_os.openrouter_check import check_key


@pytest.fixture
def deployment(monkeypatch):
    config = {
        "PROD_MODE": True, "AUTO_DEFAULTS": False,
        "BASE_URL": "https://openrouter.ai/api/v1", "DECISION_URL": "https://openrouter.ai/api/v1/decisions",
        "LLM_API_KEY": "synthetic", "OPENROUTER_API_KEY": "synthetic", "DECISION_API_KEY": "synthetic",
        "OPENSCHOLAR_BASE_URL": "", "UNIGPT_API_KEY": None, "FORRT_ANSWER_MODEL": "",
        "CITATION_MODEL": "google/gemma-4-31b-it", "GENERAL_MODEL": "google/gemma-4-31b-it",
        "BAND_MIDDLE_ROUTER": "jev", "FORRT_SELECT_MODEL": "cloudflare/clef", "EMBEDDING_MODEL": "BAAI/bge-m3",
        "ANSWER_CACHE_TTL": 0, "MESSAGE_TTL": 3600, "MAX_HISTORY_MESSAGES": 20,
    }
    data = {"limit": 1, "limit_reset": "daily", "is_management_key": False,
            "data_policy": {"paid_model_training_disabled": True, "free_model_training_disabled": True,
                            "zdr_required": {"google": True, "other": True}}}

    def get(url, **kwargs):
        assert url == "https://openrouter.ai/api/v1/key"
        assert kwargs["headers"]["Authorization"] == "Bearer synthetic"
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return httpx.Response(200, request=httpx.Request("GET", url), json={"data": data})

    monkeypatch.setattr(httpx, "get", get)
    return config, data


def test_key_policy(deployment):
    config, data = deployment
    check_key(config, 1)
    data["limit"] = 0.5
    check_key(config, 1)


@pytest.mark.parametrize("field,value", [
    ("limit", None), ("limit", True), ("limit", 2), ("limit_reset", "monthly"), ("data_policy", None),
    ("is_management_key", True), ("data_policy.paid_model_training_disabled", False),
    ("data_policy.free_model_training_disabled", False), ("data_policy.zdr_required.google", False),
    ("data_policy.zdr_required.other", None),
])
def test_reject_unverified_policy(deployment, field, value):
    config, target = deployment
    *parents, key = field.split(".")
    for name in parents:
        target = target[name]
    target[key] = value
    with pytest.raises(ValueError):
        check_key(config, 1)


@pytest.mark.parametrize("field,value", [
    ("BASE_URL", "https://example.org"), ("DECISION_API_KEY", "different"), ("MESSAGE_TTL", 86400),
    ("ANSWER_CACHE_TTL", 30), ("FORRT_ANSWER_MODEL", "different"), ("PROD_MODE", False),
])
def test_reject_deployment_drift(deployment, field, value, monkeypatch):
    config, _ = deployment
    config[field] = value
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("unexpected key lookup"))
    with pytest.raises(ValueError):
        check_key(config, 1)


def test_unavailable_key_policy_stops_launch_without_logging_secrets(deployment, monkeypatch):
    def failed(*args, **kwargs):
        raise httpx.ReadTimeout("synthetic")

    monkeypatch.setattr(httpx, "get", failed)
    with pytest.raises(ValueError, match="key check failed") as error:
        check_key(deployment[0], 1)
    assert "synthetic" not in str(error.value)


@pytest.fixture
def command(deployment, monkeypatch):
    from just_os import openrouter_check

    config, _ = deployment
    config["LLM_PROVIDER_ROUTING"] = '{"max_price":{"prompt":0.2,"completion":0.5}}'
    monkeypatch.setattr(openrouter_check, "get_config", lambda: config)
    monkeypatch.setenv("OPENROUTER_DAILY_LIMIT_USD", "1")
    return openrouter_check.main


def test_startup_never_probes_and_failed_policy_blocks_probes(command, deployment, monkeypatch):
    monkeypatch.setattr(httpx.Client, "send", lambda *a, **kw: pytest.fail("unexpected inference request"))
    command([])
    deployment[1]["data_policy"] = None
    with pytest.raises(SystemExit, match="Disable training"):
        command(["--test-models"])


@pytest.mark.parametrize("failed", [None, "Jev", "Clef", "Gemma"])
def test_live_check_reports_each_model_without_fallback(command, monkeypatch, capsys, failed):
    import json

    sent = []

    def send(self, request, **kwargs):
        body = json.loads(request.content)
        sent.append((request.url.path, body["model"], body["provider"]))
        if body["model"] == "typesafe/jev-1.14":
            if failed == "Jev":
                return httpx.Response(404, request=request, json={"error": "private error detail"})
            answer = {"answers": {"route": {"choice": "forrt", "confidence": 0.9}}}
        elif body["model"] == "cloudflare/clef":
            answer = {"answers": {"page_1": {"noul": 2 if failed == "Clef" else 0.95}}}
        else:
            answer = {"choices": [{"message": {"role": "assistant", "content": "Example text"},
                                   "finish_reason": "length" if failed == "Gemma" else "stop"}]}
        return httpx.Response(200, request=request, json=answer)

    monkeypatch.setattr(httpx.Client, "send", send)
    if failed:
        with pytest.raises(SystemExit, match="Model check failed"):
            command(["--test-models"])
    else:
        command(["--test-models"])
    out = capsys.readouterr().out
    assert "synthetic" not in out and "private error detail" not in out and "Example text" not in out
    for model in ("Jev", "Clef", "Gemma"):
        assert ("FAIL" if model == failed else "PASS") + "  " + model in out
    rules = {"zdr": True, "data_collection": "deny"}
    assert sent == [
        ("/api/v1/decisions", "typesafe/jev-1.14", rules),
        ("/api/v1/decisions", "cloudflare/clef", rules),
        ("/api/v1/chat/completions", "google/gemma-4-31b-it", {**rules, "max_price": {"prompt": 0.2, "completion": 0.5}}),
    ]
