"""Decision models (TypeSafe Jev, Cloudflare Clef / Clef-flash) through OpenRouter's decisions API.

A decision model reads a `state` and typed `questions` and returns calibrated probabilities instead
of text: a `choice` question picks one of the given options, a `noul` question gives the probability
of yes. It cannot invent an option, takes about 0.3-2 s and costs under 0.001 USD per call.
JUST-OS uses it twice (see docs/architecture.md):
  - classify a question: open_science / forrt / both / neither   (DECISION_ROUTER_MODEL)
  - pick the FORRT pages worth reading                           (FORRT_SELECT_MODEL)
Requests use OpenRouter's `/api/v1/decisions` by default. Callers fall back if a request fails.
"""

import logging
import math
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import httpx

from config.settings import DEFAULT_CONFIG
from just_os import trace

logger = logging.getLogger(__name__)

# Topic check per request (chat and arena dropdowns, eval/classify.py --routers): see Qualle.route.
# Here, not in qualle.py, so the Flask app can check a request without importing torch.
DECISION_ROUTERS = {"clef-flash": "cloudflare/clef-flash", "clef": "cloudflare/clef", "jev": "typesafe/jev-1.14"}
ROUTERS = {
    "": "Default (DECISION_ROUTER setting)",
    "clef-flash": "Clef-flash (decision model)",
    "clef": "Clef (decision model)",
    "jev": "Jev (decision model)",
    "llm": "LLM classifier (GENERAL_MODEL)",
    "cosine": "Cosine similarity (no model call)",
    "banded": "Similarity bands, a decision model in between",
    "none": "No check (papers and FORRT pages)",
}

ROUTES = {
    "open_science": "a general question about open science concepts, research practice, methods, tools (such as "
                    "data-management, DMP, statistical-checking, or sharing platforms), or scholarly communication "
                    "answered from the scientific literature alone (not about FORRT itself and not asking whether "
                    "a specific study/effect has been replicated)",
    "forrt": "a question specifically about FORRT itself or its named projects/pages: the organisation, its "
             "teams, events, news, newsletters, how to get involved or contribute, contacts, where something "
             "is on forrt.org, or how to use or submit to a named FORRT tool or resource (such as FLoRA, "
             "Replication Atlas, Zotero Replication Checker, or FORRT's glossary/syllabi)",
    "both": "a question that benefits from both the scientific literature and FORRT's own pages or tools: "
            "checking whether a specific study, effect, paper, or DOI has been replicated or where to check "
            "replications (when not asking only how to use a named FORRT tool), finding replication-checking "
            "tools or FORRT teaching/learning materials, or learning more about an open-science topic with FORRT",
    "neither": "anything else: not about open science, research practice, or FORRT",
}


def evidence_routing(config):
    return config.get("EVIDENCE_ROUTING", DEFAULT_CONFIG["EVIDENCE_ROUTING"])


def routes_for(config):
    """One set of instructions for the decision model and the fallback classifier."""
    if not evidence_routing(config):
        return ROUTES
    return {
        "open_science": "Questions answered by research, methods, replication findings, handbook guidance or "
                        "definitions, including how the FORRT glossary defines a term. A useful further reading "
                        "link alone does not require website evidence.",
        "forrt": "Questions about FORRT itself, its teams, events, news, joining, using its tools or finding "
                 "a resource such as the glossary or replication handbook on its website.",
        "both": "The answer needs both library evidence and FORRT website facts, for example explaining a "
                "method AND locating FORRT teaching materials, or interpreting a study AND using a FORRT tool.",
        "neither": ROUTES["neither"],
    }


DEFAULT_DECISION_URL = "https://openrouter.ai/api/v1/decisions"
# Price caps and endpoint preferences for the answer model do not apply to the decision models.
PUBLIC_OPENROUTER_RULES = {"zdr": True, "data_collection": "deny"}
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"


# uniGPT Münster's API ids (GET /v1/models), which differ from OpenRouter's (deepseek/deepseek-v4-flash); add a model
# here when it is run on uniGPT
UNIGPT_MODELS = {"DeepSeek-V4-Flash", "Qwen3.8-27B", "gemma-4-31B-it"}


def is_unigpt_model(model: str) -> bool:
    return model in UNIGPT_MODELS


def origin(url: Optional[str]) -> Optional[Tuple[str, str, int]]:
    """(scheme, host, port) of a URL, the default port filled in (http 80, https 443); None when it has no http(s)
    scheme or host, or a bad port."""
    try:
        parts = urlparse(url or "")
        scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
        port = parts.port or {"http": 80, "https": 443}.get(scheme)
    except ValueError:
        return None
    return (scheme, host, port) if scheme in ("http", "https") and host and port else None


def model_host(config: Dict[str, Any], model: str) -> str:
    """Host configured for this model, mirroring OpenAIClientManager._client_for without loading the model."""
    url = config.get("BASE_URL")
    if model and model == config.get("OPENSCHOLAR_MODEL") and config.get("OPENSCHOLAR_BASE_URL"):
        url = config["OPENSCHOLAR_BASE_URL"]
    elif is_unigpt_model(model) and config.get("UNIGPT_API_KEY") and config.get("UNIGPT_BASE_URL"):
        url = config["UNIGPT_BASE_URL"]
    target = origin(url)
    return target[1] if target else "?"


def decision_api_key(config: Dict[str, Any], url: str) -> str:
    """The key sent to DECISION_URL (url). DECISION_API_KEY when it is set, even empty. Unset (None or missing): a key
    only for the origin it belongs to: LLM_API_KEY when BASE_URL has the same origin (scheme, host, port) as url, the
    auto-sourced OPENROUTER_API_KEY when url is on OpenRouter's origin, else none. So a uniGPT key never goes to
    OpenRouter, and no key goes to another DECISION_URL (another host, port or plain http) unless DECISION_API_KEY says so."""
    key = config.get("DECISION_API_KEY")
    if key is not None:
        return key
    target = origin(url)
    if target is None:
        return ""
    if origin(config.get("BASE_URL") or DEFAULT_BASE_URL) == target and config.get("LLM_API_KEY"):
        return config["LLM_API_KEY"]
    # without LLM_API_KEY the answer model on OpenRouter uses OPENROUTER_API_KEY too (OpenAIClientManager); until
    # 5 Dec 2026 the decision models got no key then, and every Jev/Clef call fell back to the LLM classifier
    if target == origin(DEFAULT_DECISION_URL):
        return config.get("OPENROUTER_API_KEY") or ""
    return ""


class DecisionClient:
    def __init__(self, config: Dict[str, Any]):
        self.prod_mode = config.get("PROD_MODE", False)
        self.criteria = routes_for(config)
        self.url = config.get("DECISION_URL", DEFAULT_DECISION_URL)
        # its own key: with BASE_URL on another provider (uniGPT), the decision models stay on OpenRouter
        self.api_key = decision_api_key(config, self.url)
        self.private_routing = self.prod_mode and origin(self.url) == origin(DEFAULT_DECISION_URL)
        self.timeout = config.get("DECISION_TIMEOUT", 8)

    def decide(self, model: str, state: str, questions: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        """(answers by question id, info with ms/cost/error); answers is None when the call fails."""
        start = time.perf_counter()
        info: Dict[str, Any] = {"model": model}
        try:
            payload = {"model": model, "state": state, "questions": questions}
            if self.private_routing:
                payload["provider"] = PUBLIC_OPENROUTER_RULES.copy()
            resp = httpx.post(self.url, timeout=self.timeout,
                              headers={"Authorization": f"Bearer {self.api_key}"},
                              json=payload)
            resp.raise_for_status()
            out = resp.json()
            if not isinstance(out, dict) or not isinstance(out.get("answers", out), dict):
                raise ValueError("invalid decision response")
            answers = out.get("answers", out)
            for key, question in questions.items():
                answer = answers[key]  # partial replies take the same fallback as a failed request
                if question.get("type") == "noul":
                    score = answer.get("noul") if isinstance(answer, dict) else answer
                    if type(score) not in (int, float) or not 0 <= score <= 1:
                        raise ValueError("invalid decision probability")
        except Exception as exc:
            detail = type(exc).__name__ if self.prod_mode else f"{type(exc).__name__}: {str(exc)[:200]}"
            info.update(ms=round((time.perf_counter() - start) * 1000), error=detail)
            logger.error(f"Decision model {model} failed: {info['error']}")
            trace.decision_call(model, start, info, questions, None)
            return None, info
        usage = out["usage"] if isinstance(out.get("usage"), dict) else {}
        info.update(ms=round((time.perf_counter() - start) * 1000), cost=usage.get("cost"))
        trace.decision_call(model, start, info, questions, answers)
        return answers, info

    def route(self, model: str, question: str) -> Tuple[Optional[str], float, Dict[str, Any]]:
        """(route, probability of that route, info). Route is None when the call fails."""
        answers, info = self.decide(model, f"Question typed into the chat assistant on forrt.org: {question}",
                                    {"route": {"type": "choice",
                                               "instructions": "Which kind of question is this?",
                                               "criteria": self.criteria}})
        best = (answers or {}).get("route") or {}
        route = best.get("choice") if isinstance(best, dict) else None
        if not isinstance(route, str) or route not in ROUTES:
            info.setdefault("error", "no valid choice")
            return None, 0.0, info
        probs = best.get("probabilities") or {}
        try:
            confidence = float(probs.get(route, best.get("confidence", 0.0)))
            if not math.isfinite(confidence) or not 0 <= confidence <= 1:
                raise ValueError
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None, 0.0, {**info, "error": "invalid decision confidence"}
        info["probabilities"] = probs
        return route, confidence, info
