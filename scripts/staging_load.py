"""Run one fixed ten-user batch against an isolated staging server. May incur provider charges."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from threading import Barrier
import time
from uuid import uuid4

import httpx

QUESTIONS = (
    "What is preregistration?",
    "What are registered reports?",
    "How does publication bias affect meta-analysis?",
    "What is a replication study?",
    "What is p-hacking?",
    "What are the FAIR data principles?",
    "How can researchers share sensitive data responsibly?",
    "What is a reproducible analysis?",
    "Why does statistical power matter for replication?",
    "How can journals encourage open science?",
)


def failure(response):
    """The widget receives newline-delimited events. HTTP 200 alone can still be a failed chat."""
    if response.status_code != 200:
        return f"HTTP {response.status_code}"
    lines = response.text.strip().splitlines()
    if not lines:
        return "empty response"
    try:
        final = json.loads(lines[-1])
    except ValueError:
        return "invalid response"
    if not isinstance(final, dict) or final.get("status") != "complete" or not final.get("message"):
        return "incomplete response"
    if final.get("outcome") not in ("answered", "both"):
        return "unexpected outcome"
    metadata = final.get("metadata")
    if not isinstance(metadata, dict) or not metadata.get("references"):
        return "missing sources"
    return None


def run_batch(client):
    start = Barrier(len(QUESTIONS), timeout=15)

    def ask(question):
        payload = {"message": question, "chat_id": str(uuid4())}
        start.wait()
        before = time.monotonic()
        try:
            error = failure(client.post("chat", json=payload))
        except httpx.HTTPError as exc:
            error = type(exc).__name__
        return {"seconds": time.monotonic() - before, "error": error}

    with ThreadPoolExecutor(max_workers=len(QUESTIONS)) as pool:
        results = list(pool.map(ask, QUESTIONS))
    durations = sorted(row["seconds"] for row in results)
    p95 = durations[math.ceil(0.95 * len(results)) - 1]
    errors = sum(row["error"] is not None for row in results)
    return {"requests": len(results), "errors": errors, "p95_seconds": p95,
            "passed": errors == 0 and p95 <= 15, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging-url", required=True, help="Base URL of the staging app, without /chat")
    args = parser.parse_args()
    with httpx.Client(base_url=args.staging_url, timeout=120, trust_env=False) as client:
        ready = client.get("ready")
        if ready.status_code != 200 or ready.json().get("status") != "ready":
            parser.error("Staging is not ready. No chat requests sent.")
        report = run_batch(client)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
