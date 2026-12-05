"""Merge question files into the bank, eval/questions.jsonl (#61), and list what was merged.

    python eval/merge_questions.py FILE=TAG [FILE=TAG ...] [--arena eval/arena_test_questions.csv]

The bank's questions come first. Each file's questions get its TAG; a question whose text and earlier turns
equal one already merged is the same question: it gets the tag and the fields it lacks (a field both have with
different values is listed, and the first value stays). A new question whose ID is taken gets a new one, and
the old ID goes to `aliases`. Every question gets `tests` (filled from its fields), `use` and `reviewed`.
--arena tags the arena sheet's questions and adds those written only there, with drafted labels.

The merge of 5 Dec 2026 (eval/merge_report.md):
    python eval/merge_questions.py eval/refusal_questions.jsonl=refusal eval/forrt_questions.jsonl=forrt \
        eval/forrt_handbook_questions.jsonl=handbook eval/context_questions.jsonl=context \
        eval/human_review_questions.jsonl=human_review --arena eval/arena_test_questions.csv
(the bank was then the 140 questions of eval/questions.jsonl, tagged main).
"""

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from just_os import questions as bank  # noqa: E402

# Fields given by the set a question comes from, never copied between merged questions
OWN = {"tags", "tests", "use", "reviewed", "aliases", "id"}
# Context chats (#14) listed the routes the topic check may take as `route`; the bank's `route` is one label
CONTEXT_ROUTE = {"open_science": "open_science", "forrt": "forrt", "both": "both", "off_topic": "neither"}
SOURCES = {"forrt": "written for the FORRT router (#43)", "handbook": "written for the Replication Handbook (#53)"}
LANGS = {"m01": "de", "m02": "es"}  # the two non-English FORRT questions


def tests_of(q):
    """The behaviours a question checks, from its fields; people correct them afterwards."""
    out = []
    route = q.get("route")
    if route == "small_talk":
        out.append("small_talk")
    elif q.get("expect") == "refuse":
        out.append("refuse")
        if q.get("kind") == "decline_task":
            out.append("decline_task")
    else:
        if route in ("open_science", "both"):
            out.append("answer_papers")
        if route in ("forrt", "both"):
            out.append("answer_forrt")
    # a context chat that may take more than one route (accepted_routes) tests the topic check too
    if route == "both" or len(q.get("accepted_routes") or []) > 1 or q.get("kind") == "near_miss" or \
            q.get("group") in ("route_switch", "topic_switch"):
        out.append("routing")
    if q.get("expected_dois") or q.get("expected_urls"):
        out.append("citations")
    if q.get("rubric"):
        out.append("rubric")
    if q.get("history"):
        out.append("context")
    if q.get("lang", "en") != "en":
        out.append("multilingual")
    return out


def normalize(q, tag):
    """One file's question in the bank's shared fields."""
    q = dict(q)
    if tag in ("forrt", "handbook"):
        q.setdefault("lang", LANGS.get(q["id"], "en"))
        q.setdefault("expect", "answer")
        q.setdefault("route", "forrt")
        q.setdefault("source", SOURCES[tag])
    if tag == "context":
        q["accepted_routes"] = q.pop("route")
        q["route"] = CONTEXT_ROUTE[q["accepted_routes"][0]]
        q["source"] = {"written": "written for the context eval (#14)", "chat log": "the chat log (#14)"}[q["source"]]
        q["use"] = q.pop("split")
    if tag == "human_review":
        q["review_category"] = q.pop("category")
    if q.get("reviewed") is False:
        q["reviewed"] = []
    return q


def arena_questions(path):
    """(id, question, history, category) per row of the arena sheet (the follow-up is the question asked)."""
    for r in csv.DictReader(open(path, encoding="utf-8")):
        if r["follow_up"]:
            yield r["id"], r["follow_up"], [r["question"]], r["category"]
        else:
            yield r["id"], r["question"], [], r["category"]


def arena_record(qid, question, history, category):
    """A question written only on the arena sheet, with drafted labels."""
    route = {"open science and FORRT": "both", "greeting / about the bot": "small_talk"}.get(category) or \
        ("forrt" if "FORRT" in " ".join([question, *history]) else "open_science")
    q = {"id": qid, "question": question, "lang": "en", "expect": "answer", "route": route,
         "source": f"written for the arena sheet (eval/make_arena_sheet.py, {category})"}
    if history:
        q["history"] = history
    return q


def key(q):
    return " ".join(q["question"].split()).lower(), tuple(" ".join(t.split()).lower() for t in q.get("history", []))


def merge(sources, arena=None, path=bank.BANK):
    """(questions, report lines). sources: [(file, tag)]."""
    merged = [dict(q, tags=q.get("tags") or ["main"]) for q in bank._lines(path)] if Path(path).exists() else []
    by_key = {key(q): q for q in merged}
    ids = {q["id"] for q in merged}
    report = []

    def add(q, tag, origin):
        same = by_key.get(key(q))
        if same:
            if tag not in same["tags"]:
                same["tags"].append(tag)
            if q["id"] not in [same["id"], *same.get("aliases", [])]:
                same["aliases"] = same.get("aliases", []) + [q["id"]]
            for k, v in q.items():
                if k in OWN:
                    continue
                if k not in same:
                    same[k] = v
                elif same[k] != v and k != "source":
                    report.append(f"- `{q['id']}` ({origin}) = `{same['id']}`: `{k}` was {json.dumps(v)}, kept "
                                  f"{json.dumps(same[k])}")
            return same
        q = dict(q, tags=[tag])
        if q["id"] in ids:
            new = next(f"{q['id']}x{i}" for i in range(1, 100) if f"{q['id']}x{i}" not in ids)
            report.append(f"- `{q['id']}` ({origin}): the ID was taken, now `{new}` (alias `{q['id']}`)")
            q["aliases"], q["id"] = [q["id"]], new
        ids.add(q["id"])
        by_key[key(q)] = q
        merged.append(q)
        return q

    for file, tag in sources:
        rows = bank._lines(file)
        before = len(merged)
        for q in rows:
            add(normalize(q, tag), tag, Path(file).name)
        report.append(f"{Path(file).name}: {len(rows)} questions, {len(merged) - before} new, "
                      f"{len(rows) - len(merged) + before} already in the bank")
    if arena:
        known = {q["id"]: q for q in merged}
        new = 0
        for qid, question, history, category in arena_questions(arena):
            q = known.get(qid)
            # a copy keeps its ID and text; the sheet leaves out the earlier turns of a multi-turn question
            if q and key(q)[0] in (key({"question": question})[0], key({"question": (history or [""])[0]})[0]):
                q["tags"] += [] if "arena" in q["tags"] else ["arena"]
            else:
                add(arena_record(qid, question, history, category), "arena", Path(arena).name)
                new += 1
        report.append(f"{Path(arena).name}: {new} questions written only there, added with drafted labels")
    for q in merged:
        q.setdefault("use", "report")
        q.setdefault("reviewed", [])
        q["tests"] = tests_of(q)
        for k in ("tags", "tests", "use", "reviewed", "aliases"):  # the bank's own fields last
            if k in q:
                q[k] = q.pop(k)
    return merged, report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="FILE=TAG")
    parser.add_argument("--arena", help="the arena sheet CSV")
    parser.add_argument("--report", default="eval/merge_report.md")
    args = parser.parse_args()
    sources = [tuple(f.rsplit("=", 1)) for f in args.files]
    unknown = {t for _, t in sources} - set(bank.TAGS)
    if unknown:
        raise SystemExit(f"unknown tag: {', '.join(sorted(unknown))}")
    merged, report = merge(sources, args.arena)
    bank.BANK.write_text("".join(json.dumps(q, ensure_ascii=False) + "\n" for q in merged), encoding="utf-8")
    Path(args.report).write_text("# Question bank merge (#61)\n\n" + "\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"{len(merged)} questions -> {bank.BANK}")


if __name__ == "__main__":
    main()
