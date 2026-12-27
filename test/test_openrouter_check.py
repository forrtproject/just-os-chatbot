import httpx
import pytest

from config.settings import get_config
from just_os.openrouter_check import check_key


@pytest.fixture
def deployment(monkeypatch):
    config = dict(get_config(), PROD_MODE=True, LLM_API_KEY="synthetic", OPENROUTER_API_KEY="synthetic",
                  DECISION_API_KEY="synthetic", CITATION_MODEL="google/gemma-4-31b-it", UNIGPT_API_KEY=None)
    data = {"limit": 1, "limit_reset": "daily", "is_management_key": False,
            "data_policy": {"paid_model_training_disabled": True, "free_model_training_disabled": True,
                            "zdr_required": {"google": True, "other": True}}}

    def get(url, **kwargs):
        assert url == "https://openrouter.ai/api/v1/key"
        assert kwargs["headers"]["Authorization"] == "Bearer synthetic" and not kwargs["follow_redirects"]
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
