"""The eval question bank (#61): every eval question once, in eval/questions.jsonl.

Each question has its own fields (id, question, history, lang, expect, route, ...) and:
- tags: the sets it belongs to: main (the 140 answer-eval questions), refusal, forrt, handbook, context,
  human_review (the /review list), arena (the arena sheet)
- tests: which behaviours it checks, from config/question_tests.json
- use: "report" or "tune" (chats used to change a method); tools never report on "tune" questions
- reviewed: [{"by", "date", "checked"}], empty while nobody has checked it
- aliases: IDs it had before, so older run files still join to it

    read("main")                    the 140 questions of the answer eval
    read("main,forrt")              two sets
    read("eval/x.jsonl")            a file outside the bank (forrt_sim, retrieval, a batch file)
    load(tests=["refuse"])          every question that tests a behaviour
"""

import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
BANK = ROOT / "eval/questions.jsonl"
TESTS = json.loads((ROOT / "config/question_tests.json").read_text(encoding="utf-8"))
TAGS = ("main", "refusal", "forrt", "handbook", "context", "human_review", "arena")
CHECKS = ("question", "labels", "sources", "translation", "rubric")


def expected_outcome(question):
    """Response type, separate from whether the selected sources support the answer."""
    if question.get("route") == "small_talk":
        return "small_talk"
    return "answered" if question["expect"] == "answer" else "refused"


def _lines(path) -> List[Dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load(tags: Optional[Iterable[str]] = None, tests: Optional[Iterable[str]] = None, use: Optional[str] = "report",
         reviewed: Optional[bool] = None, path=BANK) -> List[Dict]:
    """The bank's questions in any of `tags`, testing any of `tests`, of `use` (None: report and tune), and with
    reviewed True: checked by someone, False: by nobody, None: either."""
    tags, tests = set(tags or ()), set(tests or ())
    unknown = (tags - set(TAGS)) | (tests - set(TESTS))
    if unknown:
        raise ValueError(f"unknown tag or test: {', '.join(sorted(unknown))}")
    return [q for q in _lines(path)
            if (not tags or tags & set(q["tags"])) and (not tests or tests & set(q["tests"]))
            and (use is None or q["use"] == use) and (reviewed is None or bool(q["reviewed"]) == reviewed)]


def read(spec: str, tests: Optional[Iterable[str]] = None, use: Optional[str] = "report") -> List[Dict]:
    """The questions of a comma-separated spec: tags of the bank, or .jsonl files outside it (read as they are),
    in the order given, each question once."""
    out, seen = [], set()
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        found = _lines(ROOT / part if not Path(part).is_absolute() else part) if part.endswith(".jsonl") \
            else load(tags=[part], tests=tests, use=use)
        for q in found:
            if q["id"] not in seen:
                seen.add(q["id"])
                out.append(q)
    return out


def by_id(path=BANK) -> Dict[str, Dict]:
    """Every question by its ID and by its aliases (older run files use those)."""
    out = {}
    for q in _lines(path):
        out.update({alias: q for alias in q.get("aliases", [])})
    for q in _lines(path):  # an ID wins over another question's alias
        out[q["id"]] = q
    return out
