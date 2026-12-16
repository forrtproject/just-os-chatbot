"""Which forrt.org pages each page selector picks (#69): Clef (OpenRouter's decisions API), the LLM
(GENERAL_MODEL, which production runs on uniGPT) or the search order alone, on the same candidate pages.

    docker compose run --rm --no-deps -T web python eval/forrt_select.py [--selectors cloudflare/clef,llm,search,search@2,search@1]

- forrt route (questions with expected_urls, route forrt): select() as the FORRT route calls it;
  hit = an expected page is among the chosen, precision = expected pages / chosen pages.
- both route (expected_urls, route both): strict select() on all candidates, as `both` does.
- papers route (main questions routed to open_science, no expected pages): strict select() on the
  candidates with a search score >= FORRT_IN_PAPERS_MIN_SCORE, as FORRT_IN_PAPERS does; pages added
  to a papers answer (fewer is better, there is no label to check them against).
`search@k` is the search order with FORRT_MAX_PAGES=k. Writes eval/results/forrt_select_<stamp>.csv.
"""

import argparse
import csv
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import get_config  # noqa: E402
from just_os import questions as bank  # noqa: E402
from just_os.forrt_pages import ForrtPages  # noqa: E402
from just_os.qualle import OpenAIClientManager  # noqa: E402
from just_os.rag_service import create_embedding_model  # noqa: E402


def norm(url):
    return url.rstrip("/").lower()


def selector_config(config, selector):
    model, _, k = selector.partition("@")
    return {**config, "FORRT_SELECT_MODEL": model, **({"FORRT_MAX_PAGES": int(k)} if k else {})}


def score(chosen, expected):
    got = {norm(r["url"]) for r in chosen}
    return {"hit": int(bool(got & expected)) if expected else "",
            "precision": round(len(got & expected) / len(got), 3) if expected and got else "",
            "pages": len(got)}


def summary(rows):
    groups = {}
    for r in rows:
        groups.setdefault((r["selector"], r["case"]), []).append(r)
    out = []
    for (selector, case), group in groups.items():
        hits = [r["hit"] for r in group if r["hit"] != ""]
        prec = [r["precision"] for r in group if r["precision"] != ""]
        ms = sorted(r["ms"] for r in group)
        out.append({"selector": selector, "case": case, "n": len(group),
                    "hit": round(sum(hits) / len(hits), 3) if hits else "",
                    "precision": round(statistics.mean(prec), 3) if prec else "",
                    "pages": round(statistics.mean(r["pages"] for r in group), 2),
                    "no_page": sum(r["pages"] == 0 for r in group),
                    "mean_ms": round(statistics.mean(ms)), "p95_ms": ms[int(0.95 * (len(ms) - 1))]})
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--selectors", default="cloudflare/clef,llm,search,search@2,search@1")
    args = parser.parse_args()
    config = get_config()
    embed = create_embedding_model(config)
    clients = OpenAIClientManager(config)
    labelled = [q for q in bank.read("main,forrt,handbook")
                if q.get("expected_urls") and q.get("route") in ("forrt", "both")]
    papers = [q for q in bank.read("main") if q.get("route") == "open_science" and not q.get("expected_urls")]
    base = ForrtPages(config, embed, clients)
    floor = config.get("FORRT_IN_PAPERS_MIN_SCORE", 0.6)
    cases = []  # (question, case, candidates, strict, expected)
    for q in labelled:
        case = "both" if q.get("route") == "both" else "forrt"
        cases.append((q, case, base.retrieve(q["question"]), case == "both", {norm(u) for u in q["expected_urls"]}))
    for q in papers:
        cases.append((q, "papers", [c for c in base.retrieve(q["question"]) if c["score"] >= floor], True, set()))
    ceiling = [bool({norm(c["rec"]["url"]) for c in cand} & exp) for _, _, cand, _, exp in cases if exp]
    print(f"{len(labelled)} labelled questions, {len(papers)} papers-route questions; an expected page is among the "
          f"{config.get('FORRT_TOP_K', 12)} candidates for {sum(ceiling)} of {len(ceiling)}")
    rows = []
    for selector in args.selectors.split(","):
        pages = ForrtPages(selector_config(config, selector), embed, clients, base.decisions)
        for q, case, candidates, strict, expected in cases:
            start = time.perf_counter()
            chosen = pages.select(q["question"], candidates, strict=strict) if candidates else []
            if strict:
                chosen = chosen[: config.get("FORRT_IN_PAPERS_MAX_PAGES", 2)]
            rows.append({"selector": selector, "case": case, "id": q["id"], "question": q["question"],
                         **score(chosen, expected), "ms": round((time.perf_counter() - start) * 1000),
                         "chosen": " ".join(r["url"] for r in chosen), "expected": " ".join(sorted(expected))})
        print(f"{selector}: done")
    out = Path("eval/results") / f"forrt_select_{datetime.now():%y%m%d-%H%M}.csv"
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n{'selector':<18}{'case':<8}{'n':>4}{'hit':>7}{'prec':>7}{'pages':>7}{'none':>6}{'mean ms':>9}{'p95 ms':>8}")
    for s in summary(rows):
        print(f"{s['selector']:<18}{s['case']:<8}{s['n']:>4}{s['hit']!s:>7}{s['precision']!s:>7}{s['pages']:>7}"
              f"{s['no_page']:>6}{s['mean_ms']:>9}{s['p95_ms']:>8}")
    print(f"\n{out}")


if __name__ == "__main__":
    main()
