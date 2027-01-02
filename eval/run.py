"""Run the full chat pipeline on the eval questions and write one CSV per run.

Runs in the web container (it needs the index, the models and Redis):

    docker compose exec web python eval/run.py --model openai/gpt-oss-20b
    docker compose exec web python eval/run.py --model openai/gpt-oss-20b --limit 5

--no-retrieval asks the answer model the question directly, with no sources and no
classifier, to measure what the model knows without the library. --skip-classifier
treats every question as open science, so items about research methods are answered
while the classifier is being changed; use it only for questions that all expect an answer.

--model changes the answer model (CITATION_MODEL). The classify/rephrase model
(GENERAL_MODEL) stays as configured unless --general-model is given, so a run
compares answer models only. Output: eval/results/run_<YYMMDD-HHMMSS>_<model>[_noretrieval | __route-<route>].csv
(--skip-classifier is --route open_science), the names eval/pairs.py and the eval page read as forced-route runs.
The answer cache is off (ANSWER_CACHE_TTL=0): a warm cache would skip the topic check, the search and the answer.

What a row records comes from the turn itself (Qualle.get_response(evidence=...)): the exact sources the
answer model saw (paper chunks, a named paper's chunks, then FORRT_IN_PAPERS pages), its answer and the
outcome of the final message. Answers and passages are kept whole, so eval/judge.py and
eval/rubric_judge.py judge what the model wrote; --truncate keeps the first 2000 / 800 characters.
"""

import argparse
import csv
import hashlib
import json
import os
import pickle
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_grading_page import shown_answer  # noqa: E402  same folder
from config.settings import get_config  # noqa: E402
from just_os.chat_manager import ChatManager  # noqa: E402
from just_os.citation_math import SOURCE_MARK  # noqa: E402
from just_os import questions as bank  # noqa: E402
from just_os.messages import all_texts  # noqa: E402
from just_os.rag_service import create_rag_service  # noqa: E402
from just_os.answer_cache import file_hash  # noqa: E402
from just_os.references import _doi, normalize_doi, normalize_url, plain_metadata  # noqa: E402

FIELDS = [
    "id", "answer_model", "lang", "cluster", "type", "route", "expect", "outcome", "answered_from", "correct", "hit", "n_citations",
    "citations_valid", "seconds", "classify_s", "search_s", "rerank_s", "answer_s",
    "prompt_tokens", "completion_tokens", "cost_usd", "retrieval",
    "retrieved_dois", "question", "answer", "passages", "sources",
    "prediction", "planned_route", "effective_route", "matched_by", "reference_lookup",
    "doi_hit", "url_hit", "joint_hit", "cited_doi_hit", "cited_url_hit", "cited_joint_hit",
    "page_numbers", "cited_numbers", "suggestions", "task_review", "missing_evidence", "inherited_sources",
]


def retrieval_label(config):
    """The search and ranking a run used, such as "hybrid+rerank" or "vector, cos>=0.55"."""
    mode = config.get("SEARCH_MODE", "vector")
    if config.get("RERANK", True):
        return f"{mode}+rerank"
    gate = config.get("MIN_VECTOR_SIMILARITY", 0) if mode != "bm25" else 0
    return f"{mode}, cos>={gate}" if gate else mode


# The final message's "outcome" (Qualle._respond) as a run row's outcome; the FORRT routes and papers + pages
# are answers too
OUTCOMES = {"answered": "answered", "both": "answered", "forrt": "answered", "forrt_lookup": "answered",
            "off_topic": "refused", "small_talk": "small_talk", "no_sources": "no_sources", "error": "error"}


def outcome_of(final):
    if final.get("status") == "error":
        return "error"
    if final.get("outcome") in OUTCOMES:
        return OUTCOMES[final["outcome"]]
    # No outcome (answer_directly, runs of older code): the refusals are in the language of the question
    # (config/refusals.csv)
    text = final.get("message", "")
    if any(t in text for t in all_texts("off_topic")):
        return "refused"
    if any(t in text for t in all_texts("about")):  # the self-introduction for small talk
        return "small_talk"
    if any(t in text for t in all_texts("no_sources")):
        return "no_sources"
    if any(t in text for t in all_texts("generation_error") + all_texts("unexpected_error")):
        return "error"  # the answer model returned nothing: was counted as answered
    return "answered"


# Follow-ups that use citations from chat history have no fresh retrieval to score.
INHERITED_ROUTES = {"transform_only": "edit", "prior_sources": "prior sources", "discuss_sources": "source discussion"}


def answer_source(seen, refs):
    """Where the answer came from ("forrt pages", "papers" or "") and whether every [n] in it
    points to one of its sources: forrt.org pages are numbered from 1, while the answer model
    sees the papers numbered 0..len-1."""
    if seen.get("forrt") is not None:
        return "forrt pages", all(1 <= r <= len(seen["forrt"]["sources"]) for r in refs)
    if seen.get("route") in INHERITED_ROUTES:
        return INHERITED_ROUTES[seen["route"]], not refs
    if seen.get("route") == "forrt_lookup":
        return "forrt lookup", not refs
    return ("papers" if seen["ranked"] else ""), all(0 <= r < len(seen["ranked"]) for r in refs)


def source_hits(q, dois, urls):
    """Blank means no target of this kind. Joint coverage requires both kinds of target."""
    expected = {normalize_doi(d) or d.lower() for d in q.get("expected_dois", []) if d}
    targets = {normalize_url(u) for u in q.get("expected_urls", []) if u}
    found_dois = {normalize_doi(d) or d.lower() for d in dois if d}
    doi = int(bool(expected & found_dois)) if expected else ""
    # A section satisfies a chapter target. A chapter alone cannot satisfy a specific section target.
    found = {normalize_url(u) for u in urls if u}
    found.update(u.split("#", 1)[0].rstrip("/") for u in list(found) if "#" in u)
    url = int(bool(found & targets)) if targets else ""
    return {"doi_hit": doi, "url_hit": url, "joint_hit": min(doi, url) if "" not in (doi, url) else ""}


def hit_of(q, ranked_dois, forrt, ranked=()):
    """Legacy any-source hit, retained for comparisons with saved runs."""
    urls = [s["url"] for s in (forrt or {}).get("sources", [])]
    urls.extend(plain_metadata(n.metadata).get("link_to_resource") for n in ranked)
    hits = source_hits(q, ranked_dois, urls)
    return max((v for v in hits.values() if v != ""), default="")


def turn_record(evidence):
    """Keep the actual turn, including the final list after named papers and pages were merged."""
    return {**evidence, "ranked": list(evidence.get("nodes") or []),
            "raw": evidence.get("raw") or evidence.get("answer"), "forrt": evidence.get("forrt")}


def evidence_columns(q, seen, sources, refs, final):
    """Numbers use the writer's prompt numbering, before the client groups passages by document."""
    page_ids = {id(n) for n in seen.get("page_sources", [])}
    pages = ([s["n"] for s in sources] if seen.get("forrt") is not None else
             [i for i, n in enumerate(seen["ranked"]) if id(n) in page_ids])
    cited = [s for s in sources if s["n"] in refs]
    columns = {k: seen.get(k) or "" for k in ("prediction", "planned_route", "matched_by")}
    metadata = final.get("metadata") or {}
    columns.update(effective_route=seen.get("route") or "", reference_lookup=int(bool(seen.get("reference_lookup"))),
                   page_numbers=json.dumps(pages), cited_numbers=json.dumps([s["n"] for s in cited]),
                   suggestions=json.dumps(metadata.get("suggestions") or seen.get("suggestions") or []),
                   missing_evidence=json.dumps(metadata.get("missing_evidence") or seen.get("missing_evidence") or []),
                   inherited_sources=json.dumps(seen.get("inherited_sources") or []),
                   task_review=int(q.get("kind") == "decline_task"))
    for prefix, items in (("", sources), ("cited_", cited)):
        hits = source_hits(q, [s.get("doi") for s in items], [s.get("url") for s in items])
        columns.update({prefix + name: value for name, value in hits.items()})
    if seen.get("route") in INHERITED_ROUTES:
        for key in columns:
            if key.endswith("_hit"):
                columns[key] = ""
    return columns


def passages_of(seen, limit=800):
    """The text each [n] of the answer points to: the paper chunks (numbered from 0) or, for an answer
    from the FORRT pages, the page excerpts (numbered from 1). limit 0 keeps the whole text."""
    if seen.get("forrt") is not None:
        texts = [s.get("excerpt", "") for s in seen["forrt"]["sources"]]
    else:
        texts = [n.text for n in seen["ranked"]]
    return [" ".join(t.split())[: limit or None] for t in texts]


def sources_of(seen):
    if seen.get("forrt") is not None:
        return [{"n": s["n"], "title": s["title"], "url": s["url"]} for s in seen["forrt"]["sources"]]
    out = []
    for i, node in enumerate(seen["ranked"]):
        meta = plain_metadata(node.metadata)
        out.append({"n": i, "title": meta.get("title", ""), "doi": doi_of(node), "url": meta.get("link_to_resource", "")})
    return out


def doi_of(node) -> str:
    """The node's bare DOI, or "". Unwraps the dict values of the 10 documents from #24,
    which would otherwise never match an expected DOI and contain a space."""
    return _doi(plain_metadata(node.metadata)) or ""


DIRECT_PROMPT = (
    "You answer questions about open science and research methods. Answer in about "
    "150-250 words, in the language of the question."
)


def answer_directly(qualle, config, question, seen):
    """The answer model alone, with no sources: the baseline for what the library adds."""
    response = qualle.client_manager.create_chat_completion(
        model=config["CITATION_MODEL"],
        messages=[{"role": "system", "content": DIRECT_PROMPT}, {"role": "user", "content": question}],
        temperature=config["TEMPERATURE"],
    )
    if response is None:
        return {"status": "error", "message": ""}
    seen["raw"] = response.choices[0].message.content or ""
    return {"message": seen["raw"]}


def split_provider(model):
    """"openai/gpt-oss-120b@deepinfra/bf16" -> ("openai/gpt-oss-120b", OpenRouter provider routing that
    allows only that provider); a model without "@" -> (model, None)."""
    base, _, provider = model.partition("@")
    return base, ({"order": [provider], "allow_fallbacks": False} if provider else None)


def pin_provider(qualle, model, provider):
    """Send every call for `model` (answers and FORRT-page answers) to one OpenRouter provider only."""
    completions = qualle.client_manager.client.chat.completions
    create = completions.create

    def pinned(*args, **kwargs):
        if kwargs.get("model") == model:
            kwargs["extra_body"] = {**(kwargs.get("extra_body") or {}), "provider": provider}
        return create(*args, **kwargs)

    completions.create = pinned


def skip_classifier(qualle, route="open_science"):
    """Send every question one way (the papers, or with route="forrt" the FORRT pages), with no
    call to the decision model or the classifier. eval/pairs.py combines one run per way with each
    topic check's decisions (eval/classify.py), so every topic check x answer model pair is scored.
    A question naming a library paper (REFERENCE_LOOKUP) would go to the papers without the topic check, so
    any other forced route turns the reference lookup off: every question really goes the forced way."""
    if route == "forrt" and not getattr(qualle, "forrt_pages", None) and not getattr(qualle, "forrt_lookup", None):
        raise RuntimeError("Forced --route forrt requested, but neither FORRT_PAGES nor FORRT_LOOKUP is loaded")
    qualle.route = lambda query, router=None, **kwargs: route  # kwargs: the turn's query_vector, not needed
    if route != "open_science":
        qualle.references = None

        # A forced website baseline must also bypass chat's definition override.
        def website_only(query, user_query, router, vectors, found, matched_by, turn):
            turn["prediction"] = route
            return route, [], []

        qualle.decide_turn = website_only


def index_stamp(config):
    """Size and mtime of the index's docstore: an index changed in place (add_to_index) gets new cache keys."""
    try:
        stat = (Path(config.get("VECTOR_STORE") or "") / "docstore.json").stat()
        return [stat.st_size, int(stat.st_mtime)]
    except OSError:
        return None


def retrieval_settings(config):
    """Everything that changes the ranked chunks of a question: the cache key of cache_retrieval."""
    return json.dumps([retrieval_label(config), config.get("VECTOR_STORE"), config.get("RETRIEVER_TOP_K"),
                       config.get("GLOSSARY_BY_CONCEPT"), config.get("GLOSSARY_MAX_CONCEPTS"),
                       config.get("MAX_CHUNKS"), config.get("MIN_RELEVANCE"), config.get("MAX_CHUNKS_PER_DOC"),
                       config.get("ADAPTIVE_TOP_K"), config.get("EMBEDDING_MODEL"),
                       config.get("ADAPTIVE_TOP_K_RATIO"), config.get("ADAPTIVE_TOP_K_MIN"),
                       config.get("CLUSTER_BOOST"), config.get("CLUSTER_BOOST_MARGIN"), config.get("SKIP_REFERENCE_CHUNKS"),
                       config.get("RERANK_MODEL"), config.get("FORRT_IN_PAPERS"),
                       file_hash(config.get("INDEX_CORRECTIONS_FILE")), file_hash(config.get("CLUSTERS_FILE")),
                       index_stamp(config)])


def cache_retrieval(qualle, config, folder=Path("eval/.retrieval_cache")):
    """Keep the ranked chunks per question and retrieval settings on disk, so the re-ranker
    (4-15 s per question on CPU) runs once for all answer models. Cached questions have no
    search_s/rerank_s, so their seconds are answer time only. FORRT_IN_PAPERS pages are not cached
    (they are added after this step), but the setting is in the key."""
    from just_os.qualle import LazyQueryVector

    retrieve = qualle.document_retriever.retrieve_and_rerank
    settings = "vector-v1:" + retrieval_settings(config)
    folder.mkdir(parents=True, exist_ok=True)

    def cached(query, *args, **kwargs):
        # a hit calls nothing: a lazy query_vector (QueryEmbeddings.lazy) in kwargs is never made
        path = folder / f"{hashlib.sha1((settings + query).encode('utf-8')).hexdigest()}.pkl"
        lazy = kwargs.get("query_vector")
        if path.exists():
            result, vector = pickle.loads(path.read_bytes())
            if isinstance(lazy, LazyQueryVector):
                lazy.restore(vector)
            return result
        result = retrieve(query, *args, **kwargs)
        vector = lazy.existing() if isinstance(lazy, LazyQueryVector) else None
        write_atomic(path, pickle.dumps((result, vector)))
        return result

    qualle.document_retriever.retrieve_and_rerank = cached


def write_atomic(path, data: bytes):
    """Write a file whole or not at all: parallel batches share the retrieval cache, and a stopped run must not
    leave half a pickle that every later run fails to read."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def default_out(model, no_retrieval=False, route=None, now=None):
    """eval/results/run_<YYMMDD-HHMMSS>_<model>[__route-<route> | _noretrieval].csv, as eval/pairs.py and
    eval/answers.py read it: a forced route ends the name; a run without retrieval has no topic check, so no route."""
    name = f"run_{(now or datetime.now()):%y%m%d-%H%M%S}_{model.replace('/', '__')}"
    name += "_noretrieval" if no_retrieval else (f"__route-{route}" if route else "")
    return Path("eval/results") / f"{name}.csv"


def run_row(q, final, seen, seconds, config, answer_model, truncate=False):
    """One CSV row: q the question (with "expect"), final the turn's last message, seen what the answer was made
    from (turn_record) and the token counters."""
    outcome = outcome_of(final)
    ranked_dois = [doi_of(n) for n in seen["ranked"]]
    # the answer as the app shows it: [n] the model wrote outside [Response_Start]..[Response_End]
    # (echoed passages) are not citations, and the judges read this text
    answer = shown_answer(seen.get("answer") or seen["raw"] or "")
    if SOURCE_MARK in answer:  # the answer has a dollar sign, so the sources are marked
        refs = [int(n) for n in re.findall(rf"{SOURCE_MARK}\[(\d+)\]", answer)]
        answer = answer.replace(SOURCE_MARK, "")
    else:
        refs = [int(n) for n in re.findall(r"\[(\d+)\](?!\()", answer)]
    answered_from, valid = answer_source(seen, refs)
    sources = sources_of(seen)
    return {
        "id": q["id"],
        "answer_model": answer_model,  # what answered, with an @provider pin (#54)
        "lang": q.get("lang", "en"),
        "cluster": q.get("cluster", ""),
        "type": q.get("type", ""),
        "route": q.get("route", ""),
        "expect": q["expect"],
        "outcome": outcome,
        "answered_from": answered_from if outcome == "answered" else "",
        "correct": int(outcome == bank.expected_outcome(q)),
        "hit": "" if seen.get("route") in INHERITED_ROUTES else hit_of(q, ranked_dois, seen["forrt"], seen["ranked"]),
        "n_citations": len(refs),
        "citations_valid": int(valid) if refs and seen.get("route") not in INHERITED_ROUTES else "",
        "seconds": round(seconds, 1),
        # the bot's own step times (Qualle.get_response "timings"); empty when a step did not run
        **{k: final.get("timings", {}).get(k, "") for k in ("classify_s", "search_s", "rerank_s", "answer_s")},
        "prompt_tokens": seen.get("prompt_tokens", 0),
        "completion_tokens": seen.get("completion_tokens", 0),
        "cost_usd": round(seen.get("cost", 0.0), 6),
        "retrieval": retrieval_label(config),
        "retrieved_dois": " ".join(ranked_dois),
        "question": q["question"],
        "answer": answer[:2000] if truncate else answer,
        # what the answer model saw, for eval/judge.py
        "passages": json.dumps(passages_of(seen, 800 if truncate else 0)),
        # per passage its title and DOI or URL, numbered as the answer cites them (human review)
        "sources": json.dumps(sources),
        **evidence_columns(q, seen, sources, refs, final),
    }


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="answer model (CITATION_MODEL)")
    parser.add_argument("--general-model", help="classify/rephrase model (GENERAL_MODEL)")
    parser.add_argument("--questions", default="main",
                        help="sets of the question bank (main, refusal, forrt, ...) or .jsonl files, comma-separated")
    parser.add_argument("--tests", help="only questions that test one of these behaviours (config/question_tests.json)")
    parser.add_argument("--limit", type=int, help="only the first N questions")
    parser.add_argument("--no-retrieval", action="store_true", help="answer without sources")
    parser.add_argument("--truncate", action="store_true",
                        help="keep the first 2000 characters of each answer and 800 of each passage (default: whole)")
    parser.add_argument("--full-answers", action="store_true", help=argparse.SUPPRESS)  # the default since Nov 2026
    parser.add_argument("--out", help="output CSV (default eval/results/run_<time>_<model>.csv)")
    parser.add_argument("--mixed-only", action="store_true",
                        help="replay questions labelled both through normal chat, including history and overrides")
    parser.add_argument("--skip-classifier", action="store_true", help="treat every question as open science")
    parser.add_argument("--route", choices=["open_science", "forrt"], help="send every question this way (no topic check)")
    parser.add_argument("--cache-retrieval", action="store_true", help="reuse ranked chunks across runs (eval/.retrieval_cache)")
    return parser


def run_config(config, args):
    """The settings of a run and the answer model's provider pin (None): --model, --general-model, and the answer
    cache off (ANSWER_CACHE_TTL=0), so every row is a real turn: a cached answer has no sources or raw answer and
    skips the forced route."""
    config = {**config, "ANSWER_CACHE_TTL": 0}
    provider = None
    if args.model:
        config["CITATION_MODEL"], provider = split_provider(args.model)
    if args.general_model:
        config["GENERAL_MODEL"] = args.general_model
    return config, provider


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.mixed_only and (args.route or args.skip_classifier or args.no_retrieval):
        parser.error("--mixed-only requires normal chat routing")

    config, provider = run_config(get_config(), args)
    qualle = create_rag_service(config, ChatManager())
    if args.model and provider:
        pin_provider(qualle, config["CITATION_MODEL"], provider)
    if args.skip_classifier or args.route:
        skip_classifier(qualle, args.route or "open_science")
    if args.cache_retrieval:
        cache_retrieval(qualle, config)

    # Tokens and cost of every model call; what the answer was made from comes from the turn (evidence)
    seen = {}
    complete = qualle.client_manager.create_chat_completion

    def record_complete(**kw):
        response = complete(**kw)
        usage = getattr(response, "usage", None)
        if usage:
            seen["prompt_tokens"] += usage.prompt_tokens or 0
            seen["completion_tokens"] += usage.completion_tokens or 0
            seen["cost"] += getattr(usage, "cost", 0) or 0
        return response

    qualle.client_manager.create_chat_completion = record_complete

    questions = bank.read(args.questions, tests=args.tests.split(",") if args.tests else None)
    if args.mixed_only:
        questions = [q for q in questions if q.get("route") == "both"]
        if not questions:
            parser.error("no mixed questions in the requested set")
    questions = questions[: args.limit] if args.limit else questions

    forced = args.route or ("open_science" if args.skip_classifier else None)
    out = Path(args.out) if args.out else default_out(args.model or config["CITATION_MODEL"], args.no_retrieval, forced)
    if args.mixed_only and not args.out:
        out = out.with_name("mixed_" + out.name.removeprefix("run_"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for q in questions:
            q.setdefault("expect", "answer")  # a file outside the bank without labels: answer
            chat_id = f"eval-{uuid.uuid4()}"
            # Multi-turn questions: the earlier turns go first in the same chat (not scored). The counters
            # must exist before them: record_complete adds to them (KeyError on the first question before)
            seen.clear()
            seen.update(ranked=[], raw=None, forrt=None, prompt_tokens=0, completion_tokens=0, cost=0.0)
            for turn in q.get("history", []):
                list(qualle.get_response(turn, chat_id))
            seen.clear()
            seen.update(ranked=[], raw=None, forrt=None, prompt_tokens=0, completion_tokens=0, cost=0.0)
            start = time.time()
            if args.no_retrieval:
                final = answer_directly(qualle, config, q["question"], seen)
            else:
                evidence = {}
                final = list(qualle.get_response(q["question"], chat_id, evidence=evidence))[-1]
                seen.update(turn_record(evidence))
            seconds = time.time() - start

            row = run_row(q, final, seen, seconds, config, args.model or config["CITATION_MODEL"], args.truncate)
            writer.writerow(row)
            f.flush()
            print(f"{q['id']:6} {row['outcome']:10} {seconds:5.1f}s")

    print(f"wrote {out}")
    from compare import summarize  # same folder

    print(summarize([out]))


if __name__ == "__main__":
    main()
