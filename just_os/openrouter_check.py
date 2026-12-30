"""Check the Contabo key. Only --test-models sends billable example requests."""

import argparse
import math
import os

import httpx

from config.settings import get_config
from just_os.decisions import DECISION_ROUTERS, DEFAULT_BASE_URL, DEFAULT_DECISION_URL, DecisionClient


def check_key(config, daily_usd):
    if not math.isfinite(daily_usd) or daily_usd <= 0:
        raise ValueError("Set a positive daily OpenRouter budget.")
    key = config.get("OPENROUTER_API_KEY")
    if not key or key.startswith("missing-") or key != config["LLM_API_KEY"] or key != config["DECISION_API_KEY"]:
        raise ValueError("Use one dedicated OpenRouter key for chat and decisions.")
    if (not config["PROD_MODE"] or config["BASE_URL"] != DEFAULT_BASE_URL
            or config["DECISION_URL"] != DEFAULT_DECISION_URL or config["OPENSCHOLAR_BASE_URL"]
            or config["CITATION_MODEL"] != "google/gemma-4-31b-it" or config["GENERAL_MODEL"] != config["CITATION_MODEL"]
            or config["BAND_MIDDLE_ROUTER"] != "jev" or config["FORRT_SELECT_MODEL"] != "cloudflare/clef"
            or config["UNIGPT_API_KEY"] or config["FORRT_ANSWER_MODEL"]
            or config["EMBEDDING_MODEL"] != "BAAI/bge-m3" or config["AUTO_DEFAULTS"]):
        raise ValueError("Use the Contabo production routes with local embeddings and no provider overrides.")
    if config["ANSWER_CACHE_TTL"] or not 0 < config["MESSAGE_TTL"] <= 3600 or not 0 < config["MAX_HISTORY_MESSAGES"] <= 20:
        raise ValueError("Disable answer caching and limit chat memory to 20 messages for one hour.")

    try:
        response = httpx.get(DEFAULT_BASE_URL + "/key", headers={"Authorization": "Bearer " + key},
                             timeout=10, follow_redirects=False, trust_env=False)
        response.raise_for_status()
        data = response.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        # Never log headers, exception details or the response body (includes a partial key).
        raise ValueError(f"OpenRouter key check failed ({type(exc).__name__}).") from None
    if not isinstance(data, dict) or data.get("is_management_key") is not False:
        raise ValueError("Use a regular inference key with readable account settings.")
    policy = data.get("data_policy")
    if not isinstance(policy, dict) or any(policy.get(k) is not True for k in (
            "free_model_training_disabled", "paid_model_training_disabled")):
        raise ValueError("Disable training for paid and free models on the OpenRouter account.")
    zdr = policy.get("zdr_required")
    if not isinstance(zdr, dict) or any(zdr.get(lab) is not True for lab in ("google", "other")):
        raise ValueError("Require zero data retention for Google and other models (Jev and Clef).")
    limit = data.get("limit")
    if (data.get("limit_reset") != "daily" or type(limit) not in (float, int) or not 0 < limit <= daily_usd):
        raise ValueError(f"Set a daily key limit of at most USD {daily_usd:g}.")


def check_models(config):
    """Use the production clients directly so fallback answers cannot hide an unavailable model."""
    from just_os.qualle import OpenAIClientManager

    chat = OpenAIClientManager({**config, "LLM_RETRIES": 0})
    decisions = DecisionClient(config)
    question = "Where can I find the FORRT glossary?"
    route, _, _ = decisions.route(DECISION_ROUTERS[config["BAND_MIDDLE_ROUTER"]], question)
    scores, _ = decisions.decide(config["FORRT_SELECT_MODEL"], question, {
        "page_1": {"type": "noul", "instructions": "Would the FORRT glossary of open science terms help answer this question?"}
    })
    reply = chat.create_chat_completion(config["CITATION_MODEL"], [
        {"role": "user", "content": "Define preregistration in one short sentence."}
    ], max_tokens=128)
    checks = {
        "Jev — topic label": route is not None,
        "Clef — page relevance score": scores is not None,
        "Gemma — complete text response": reply is not None and reply.choices[0].finish_reason == "stop",
    }
    for label, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {label}")
    if not all(checks.values()):
        raise ValueError("Model check failed. Check endpoint availability, credits and routing without relaxing privacy.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--test-models", action="store_true", help="Send one paid test each to Jev, Clef and Gemma.")
    args = parser.parse_args(argv)

    try:
        budget = float(os.environ["OPENROUTER_DAILY_LIMIT_USD"])
    except (ValueError, KeyError):
        raise SystemExit("Set OPENROUTER_DAILY_LIMIT_USD to a positive number.") from None
    try:
        config = get_config()
        check_key(config, budget)
        print("OpenRouter key passed training, retention and daily limit checks.")
        if args.test_models:
            check_models(config)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
