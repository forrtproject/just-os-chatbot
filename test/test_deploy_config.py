"""compose.yaml's web-prod and deploy/kubernetes/just-os.yaml describe the same public bot: their production settings
must not drift, web-prod must not pick up the dev .env or the dev assets, and the Kubernetes deployment must stay
within uniGPT's 4 parallel requests per key at every moment (rollouts and autoscaling included)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
# Settings that shape the public bot; both files must set each of them, to the same value
CORE = ("PROD_MODE", "RATE_LIMIT", "GLOBAL_CHAT_LIMIT", "REQUIRE_RELEASE_INPUTS", "CHECK_LIBRARY_ANSWERS", "BASE_URL", "CITATION_MODEL", "GENERAL_MODEL", "ROUTER", "SEARCH_MODE", "RERANK", "AUTO_DEFAULTS",
        "PROXY_FIX_X_FOR", "HF_HUB_OFFLINE", "OMP_NUM_THREADS", "MAX_CONCURRENT_LLM_CALLS", "FLASK_DEBUG", "WEB_RELOAD",
        "WEB_CONCURRENCY", "WEB_TIMEOUT", "LLAMA_INDEX_CACHE_DIR")
UNIGPT_PARALLEL_REQUESTS = 4  # per key


def web_prod() -> dict:
    return yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["web-prod"]


def kubernetes() -> list:
    return [doc for doc in yaml.safe_load_all((ROOT / "deploy/kubernetes/just-os.yaml").read_text()) if doc]


def kind(name: str) -> list:
    return [doc for doc in kubernetes() if doc["kind"] == name]


def normal(value) -> str:
    return str(value).strip().lower()  # compose has ints and bools, Kubernetes strings


def test_compose_web_prod_and_kubernetes_set_the_same_production_settings():
    compose = web_prod()["environment"]
    config = kind("ConfigMap")[0]["data"]
    missing = {"compose web-prod": [k for k in CORE if k not in compose], "ConfigMap": [k for k in CORE if k not in config]}
    assert missing == {"compose web-prod": [], "ConfigMap": []}
    drift = {k: (compose[k], config[k]) for k in CORE if normal(compose[k]) != normal(config[k])}
    assert drift == {}, f"compose.yaml web-prod and deploy/kubernetes/just-os.yaml differ: {drift}"
    assert normal(config["PROD_MODE"]) == "true" and normal(config["AUTO_DEFAULTS"]) == "false"
    assert normal(config["REQUIRE_RELEASE_INPUTS"]) == normal(config["CHECK_LIBRARY_ANSWERS"]) == "true"
    assert config["RATE_LIMIT"] == "20/minute;60/hour;100/day"
    assert config["GLOBAL_CHAT_LIMIT"] == "2000/day"
    assert normal(config["FLASK_DEBUG"]) == normal(config["WEB_RELOAD"]) == "false"


def test_both_pass_the_same_keys_and_never_the_unigpt_key_to_openrouter():
    compose = web_prod()["environment"]
    container = kind("Deployment")[0]["spec"]["template"]["spec"]["containers"][0]
    secrets = {e["name"]: e["valueFrom"]["secretKeyRef"]["key"] for e in container["env"] if "valueFrom" in e}
    assert secrets == {"LLM_API_KEY": "UNIGPT_API_KEY", "DECISION_API_KEY": "OPENROUTER_API_KEY",
                       "OPENROUTER_API_KEY": "OPENROUTER_API_KEY"}
    # compose: the same keys, with placeholders (an empty key would fall back to another provider's key)
    assert compose["LLM_API_KEY"] == "${UNIGPT_API_KEY:-missing-UNIGPT_API_KEY}"
    assert compose["DECISION_API_KEY"] == compose["OPENROUTER_API_KEY"] == "${OPENROUTER_API_KEY:-missing-OPENROUTER_API_KEY}"


def test_web_prod_reads_neither_the_dev_env_file_nor_the_dev_assets():
    service = web_prod()
    env_files = [f["path"] if isinstance(f, dict) else f for f in service.get("env_file", [])]
    assert ".env" not in env_files and env_files == [".env.prod"]
    assert all(not f.get("required", True) for f in service["env_file"] if isinstance(f, dict))
    # its own volumes: never the host ./public that web mounts (an older web image would overwrite web-prod's assets)
    assert service["volumes"] and not any("public" in volume for volume in service["volumes"])
    assert all(volume.endswith(":ro") or volume.startswith("hf-cache:") for volume in service["volumes"])


def test_the_kubernetes_deployment_stays_within_unigpts_parallel_requests():
    deployment = kind("Deployment")[0]
    assert deployment["metadata"]["name"] == "just-os-web"
    slots = int(kind("ConfigMap")[0]["data"]["MAX_CONCURRENT_LLM_CALLS"])
    replicas = deployment["spec"]["replicas"]
    surge = deployment["spec"]["strategy"]["rollingUpdate"]["maxSurge"]
    grace = deployment["spec"]["template"]["spec"].get("terminationGracePeriodSeconds")
    assert isinstance(surge, int) and surge == 0  # no extra surge pod during rollout
    assert isinstance(grace, int) and 0 < grace <= 30  # terminating pod exits before new pod loads (~60 s)
    assert slots >= 1 and (replicas + surge) * slots <= UNIGPT_PARALLEL_REQUESTS
    for hpa in kind("HorizontalPodAutoscaler"):
        assert hpa["spec"]["maxReplicas"] * slots <= UNIGPT_PARALLEL_REQUESTS
    readme = (ROOT / "deploy/kubernetes/README.md").read_text()
    assert "delete hpa just-os-web" in readme


def test_the_probes_wait_longer_than_one_redis_timeout():
    from config.settings import DEFAULT_CONFIG

    container = kind("Deployment")[0]["spec"]["template"]["spec"]["containers"][0]
    for probe in ("startupProbe", "readinessProbe"):
        assert container[probe]["httpGet"]["path"] == "/ready"
        assert container[probe]["timeoutSeconds"] > DEFAULT_CONFIG["REDIS_TIMEOUT"], probe


def test_compose_isolates_production_memory_and_checks_readiness():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    services = compose["services"]
    web = services["web-prod"]
    host = web["environment"]["REDIS_HOST"]
    assert "FLASK_DEBUG=false" in web["build"]["args"]
    assert int(web["stop_grace_period"].removesuffix("s")) > 30
    assert host != "redis" and set(web["depends_on"]) == {host}
    memory = services[host]
    assert memory["profiles"] == web["profiles"] == ["prod"]
    assert memory["tmpfs"] == ["/data"] and not memory.get("volumes")
    assert memory["networks"] == ["prod-memory"] and "prod-memory" in web["networks"]
    assert compose["networks"]["prod-memory"]["internal"]
    redis = next(d for d in kind("Deployment") if d["metadata"]["name"] == "just-os-redis")
    assert memory["command"] == ["redis-server", *redis["spec"]["template"]["spec"]["containers"][0]["args"]]
    assert memory["command"][1:5] == ["--save", "", "--appendonly", "no"]
    assert web["healthcheck"]["test"] == "curl -fsS localhost:8000/ready"


def test_release_data_rejects_incomplete_and_changed_copies(tmp_path, monkeypatch, capsys):
    import json
    import sys

    import pytest

    from scripts import release_data

    for folder, names in release_data.REQUIRED.items():
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        for name in names:
            (directory / name).write_text('{"embedding_model":"BAAI/bge-m3","dimension":1024,"vector_count":1}')
    monkeypatch.setattr(sys, "argv", ["release_data", "--data", str(tmp_path)])
    release_data.main()
    manifest = tmp_path / "expected.json"
    manifest.write_text(capsys.readouterr().out)
    assert "indexes/forrt_content/atlas.npy" in json.loads(manifest.read_text())
    sys.argv.extend(["--check", str(manifest)])
    release_data.main()
    target = tmp_path / "indexes/forrt_content/atlas.npy"
    target.write_bytes(b"changed")
    with pytest.raises(SystemExit, match="2"):
        release_data.main()
    assert "atlas.npy" in capsys.readouterr().err
    target.unlink()
    with pytest.raises(ValueError, match="Missing or empty"):
        release_data.fingerprint(tmp_path)


def test_production_access_log_omits_visitor_fields(monkeypatch):
    import runpy

    monkeypatch.setenv("PROD_MODE", "true")
    fmt = runpy.run_path(str(ROOT / "config/gunicorn.py"))["access_log_format"]
    assert "%(s)s" in fmt and all(f"%({field})s" not in fmt for field in ("h", "r", "f", "a", "q", "U"))


def test_contabo_keeps_gemma_and_its_provider_rules():
    import json

    override = yaml.safe_load((ROOT / "compose.contabo.yaml").read_text())["services"]["web-prod"]["environment"]
    env = web_prod()["environment"] | override
    assert env["OPENROUTER_DAILY_LIMIT_USD"] == "${OPENROUTER_DAILY_LIMIT_USD:-1}"
    assert env["BASE_URL"] == "https://openrouter.ai/api/v1"
    assert env["LLM_API_KEY"] == env["DECISION_API_KEY"] == env["OPENROUTER_API_KEY"]
    assert env["CITATION_MODEL"] == env["GENERAL_MODEL"] == "google/gemma-4-31b-it"
    rules = json.loads(env["LLM_PROVIDER_ROUTING"])
    assert rules["zdr"] is True and rules["data_collection"] == "deny"
    assert rules["max_price"] == {"prompt": 0.2, "completion": 0.5}
    assert env["TEST_CHAT_SECRET"] == "${TEST_CHAT_SECRET:-}"  # unset: no test page on the public bot


def test_contabo_waits_for_a_slow_load():
    override = yaml.safe_load((ROOT / "compose.contabo.yaml").read_text())["services"]["web-prod"]
    assert override["healthcheck"] == {"start_period": "600s"}


def test_serving_page_index_matches_its_manifest():
    import json

    import numpy as np

    from just_os.manifest import read_manifest

    directory = ROOT / "data/indexes/forrt_pages"
    manifest = read_manifest(directory)
    assert manifest["embedding_model"] == "BAAI/bge-m3"
    assert manifest["vector_count"] == len(json.loads((directory / "index.json").read_text()))
    assert np.load(directory / "vectors.npy").shape == (manifest["vector_count"], manifest["dimension"])
