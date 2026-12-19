"""The question bank, eval/questions.jsonl (#61): every eval question once, with its sets, what it tests and who
checked it; the loader just_os/questions.py and the merge eval/merge_questions.py."""

import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
from just_os import questions  # noqa: E402
import merge_questions  # noqa: E402

BANK = questions.load(use=None)
MAIN = questions.read("main")
CLASSES = [r["Question type"] for r in csv.DictReader(open(ROOT / "data/lists/questions/questions_bank_classes_261112.csv", encoding="utf-8"))]
# The Classes sheet lists the 10 question types, then a "FORRT cluster" header row, then the 11 clusters
TYPES = set(CLASSES[: CLASSES.index("FORRT cluster")])
CLUSTERS = set(CLASSES[CLASSES.index("FORRT cluster") + 1:]) | {"FORRT Lookup", ""}
KEYS = ["id", "cluster", "type", "lang", "format", "question", "expect", "route", "expected_dois", "expected_urls", "source"]
# A question with a rubric (the FORRT glossary items, eval/rubric_judge.py) carries all three
RUBRIC_KEYS = {"term", "reference_answer", "rubric"}
OWN = ["tags", "tests", "use", "reviewed"]
CONTEXT_KEYS = {"group", "gold", "must_keep", "accepted_routes"}


def test_every_question_once_with_its_sets_tests_use_and_reviews():
    assert len({q["id"] for q in BANK}) == len(BANK) == 393
    assert len({merge_questions.key(q) for q in BANK}) == len(BANK)  # the same text and earlier turns: one question
    for q in BANK:
        assert [k for k in q if k in OWN] == OWN and set(q["tags"]) <= set(questions.TAGS) and q["tags"], q["id"]
        assert set(q["tests"]) <= set(questions.TESTS) and q["use"] in ("report", "tune"), q["id"]
        assert q["question"].strip() and q["expect"] in ("answer", "refuse") and q["lang"], q["id"]
        for review in q["reviewed"]:
            assert review["by"] and review["date"] and set(review["checked"]) <= set(questions.CHECKS), q["id"]


def test_main_questions_keep_the_agreed_fields_and_labels():
    assert len(MAIN) == 140
    for q in MAIN:
        assert list(q)[: len(KEYS)] == KEYS, q["id"]
        assert set(q) <= set(KEYS) | {"history", "note", "review_category", "aliases"} | RUBRIC_KEYS | CONTEXT_KEYS | set(OWN), q["id"]
        assert q["type"] in TYPES and q["cluster"] in CLUSTERS, q["id"]
        assert q["route"] in ("open_science", "forrt", "both", "neither"), q["id"]
        assert (q["route"] == "neither") == (q["expect"] == "refuse"), q["id"]
        assert ("history" in q) == (q["format"] == "Multi-turn"), q["id"]
        assert all(isinstance(t, str) and t for t in q.get("history", [])), q["id"]


def test_old_questions_are_kept():
    ids = {q["id"] for q in MAIN}
    assert {f"pr0{i}" for i in range(1, 8)} | {f"off{i:02d}" for i in range(1, 18)} | {f"ml{i:02d}" for i in range(1, 14)} <= ids


def test_sets_have_the_sizes_of_their_old_files():
    sizes = {tag: len(questions.load(tags=[tag], use=None)) for tag in questions.TAGS}
    assert sizes == {"main": 140, "refusal": 60, "forrt": 32, "handbook": 10, "context": 138, "human_review": 20, "arena": 100}
    assert len(questions.read("context")) == 87  # the 51 tune chats are never reported


def test_generated_refusals_follow_the_same_structure():
    refusals = questions.read("refusal")
    for q in refusals:
        assert list(q)[: len(KEYS)] == KEYS and set(q) - {"aliases", "review_category"} == set(KEYS) | {"kind"} | set(OWN), q["id"]
        assert q["type"] in TYPES and q["cluster"] == "", q["id"]
        assert (q["expect"], q["route"]) == ("refuse", "neither") and "refuse" in q["tests"], q["id"]
        assert q["kind"] in ("general", "academic", "decline_task", "near_miss"), q["id"]
        assert ("decline_task" in q["tests"]) == (q["kind"] == "decline_task"), q["id"]
        assert q["lang"] == "en" or q["source"].startswith("translation of rf"), q["id"]


def test_rubric_questions_carry_a_reference_answer_and_numbered_rubric_items():
    rubric = questions.load(tests=["rubric"])
    assert len(rubric) == 25
    for q in rubric:
        assert RUBRIC_KEYS <= set(q) and q["expect"] == "answer" and q["reference_answer"].strip(), q["id"]
        assert [r["id"] for r in q["rubric"]] == [f"r{i}" for i in range(1, len(q["rubric"]) + 1)], q["id"]
        assert 3 <= len(q["rubric"]) <= 5 and all(r["type"] in ("core", "detail") and r["criterion"] for r in q["rubric"]), q["id"]


def test_old_ids_still_find_their_question():
    found = questions.by_id()
    assert found["d01"]["id"] == "new07" and "context" in found["d01"]["tags"]  # a context chat equal to a main question
    assert "forrt" in found["g01"]["tags"] and "context" not in found["g01"]["tags"]  # an ID beats another's alias
    assert found["g01x1"]["aliases"] == ["g01"] and found["tp04"]["id"] == "a02" and {"context", "arena"} <= set(found["tp04"]["tags"])


def test_read_takes_sets_and_files_in_order_each_question_once(tmp_path):
    extra = tmp_path / "extra.jsonl"
    extra.write_text(json.dumps({"id": "x1", "question": "Q"}) + "\n" + json.dumps({"id": "pr01", "question": "dup"}) + "\n")
    got = questions.read(f"forrt,{extra},main")
    assert [q["id"] for q in got[:34]] == [q["id"] for q in questions.read("forrt")] + ["x1", "pr01"]
    assert got[33]["question"] == "dup" and len(got) == 32 + 2 + 139  # pr01 came with the file: main's is left out
    assert len(questions.read("main", tests=["refuse"])) == 28
    with pytest.raises(ValueError, match="unknown tag"):
        questions.read("mian")


def test_merge_joins_equal_questions_renames_taken_ids_and_fills_tests(tmp_path):
    bank = tmp_path / "bank.jsonl"
    bank.write_text(json.dumps({"id": "a1", "question": "What is FORRT?", "lang": "en", "expect": "answer",
                                "route": "forrt"}) + "\n")
    new = tmp_path / "new.jsonl"
    new.write_text("".join(json.dumps(q) + "\n" for q in [
        {"id": "o9", "question": "What  is FORRT?", "kind": "org"},  # the same question, other spacing
        {"id": "a1", "question": "Wie kann ich mitmachen?", "kind": "org"}]))  # a taken ID
    merged, report = merge_questions.merge([(new, "forrt")], path=bank)
    first, second = merged
    assert first["tags"] == ["main", "forrt"] and first["aliases"] == ["o9"] and first["kind"] == "org"
    assert second["id"] == "a1x1" and second["aliases"] == ["a1"] and second["tags"] == ["forrt"]
    assert second["expect"] == "answer" and second["tests"] == ["answer_forrt"] and second["reviewed"] == []
    assert any("a1x1" in line for line in report)


def test_tests_are_filled_from_the_fields():
    assert merge_questions.tests_of({"expect": "refuse", "route": "neither", "kind": "decline_task"}) == ["refuse", "decline_task"]
    assert merge_questions.tests_of({"expect": "answer", "route": "both", "expected_dois": ["10.1/a"], "lang": "de",
                                     "history": ["x"]}) == ["answer_papers", "answer_forrt", "routing", "citations",
                                                            "context", "multilingual"]
    assert merge_questions.tests_of({"expect": "answer", "route": "forrt", "accepted_routes": ["forrt", "both"]}) == \
        ["answer_forrt", "routing"]


def test_refusal_generator_stops_before_writing_a_short_set(tmp_path, monkeypatch):
    import make_refusal_questions as gen
    monkeypatch.setattr(gen, "OUTPUT", tmp_path / "refusal_questions.jsonl")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setattr(gen, "chat", lambda *a, **k: "")
    monkeypatch.setattr(gen, "json_list", lambda text: ["Only one question this time?"])  # every try: one new question
    monkeypatch.setattr(sys, "argv", ["make_refusal_questions.py"])
    with pytest.raises(SystemExit, match="unchanged"):
        gen.main()
    assert not (tmp_path / "refusal_questions.jsonl").exists()
