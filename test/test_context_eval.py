"""eval/context_eval.py (#14): the question file, the judge parsing and the tables; offline."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
import context_eval  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from just_os import questions  # noqa: E402


def test_every_chat_has_turns_a_gold_question_and_labels():
    chats = questions.read("context", use=None)
    assert len({c["id"] for c in chats}) == len(chats) >= 100
    for c in chats:
        assert c["history"] and c["question"] and c["gold"] and c["expect"] in ("answer", "refuse"), c["id"]
        assert c["use"] in ("tune", "report") and (c["expect"] == "refuse") == (c["accepted_routes"] == ["off_topic"]), c["id"]
        assert set(c["accepted_routes"]) <= {"open_science", "forrt", "both", "off_topic"}, c["id"]


def test_judge_prompt_and_score():
    chat = {"history": ["What is preregistration?"], "question": "What are its criticisms?",
            "gold": "What are the criticisms of preregistration?", "expect": "answer", "must_keep": ["preregistration"]}
    prompt = context_eval.judge_prompt(chat, "It is rigid [0].")
    assert "What are the criticisms of preregistration?" in prompt and "Must keep: preregistration" in prompt
    assert "declines" in context_eval.judge_prompt({**chat, "expect": "refuse"}, "Sorry, open science only.")
    assert context_eval.parse_score('Sure: {"score": 2, "reason": "answers it"}') == (2, "answers it")
    assert context_eval.parse_score("no json")[0] is None


def test_source_recall_and_tables():
    assert context_eval.source_recall(["a", "b"], ["b", "c"]) == 0.5
    assert context_eval.source_recall(["a"], []) is None
    rows = [{"run": run, "method": m, "id": "a01", "group": "needs_context", "score": s, "route_ok": 1,
             "recall": 0.5 if m != "oracle" else "", "seconds": 2.0, "cost_usd": 0.0001}
            for run, m, s in [(1, "none", 0), (1, "oracle", 2), (2, "none", 1), (2, "oracle", 2)]]
    table = context_eval.summary(rows, ["none", "oracle"])
    assert "| none | 0.50 | 0% | 100% | 50% | 2.0 | 0.10 |" in table
    assert "| needs_context | 1 | 0.50 | 2.00 |" in table and "| none | 0.00 | 1.00 |" in table


def test_the_judge_reads_the_shown_answer_not_echoed_passages():
    raw = "[Response_Start]Preregister the plan [0].[Response_End]\n[0] Title: echoed passage [3]"
    assert context_eval.answer_text(raw, {"message": "<p>html</p>"}) == "Preregister the plan [0]."
    assert context_eval.answer_text("Plain answer [1].", {}) == "Plain answer [1]."
    assert context_eval.answer_text(None, {"message": "<p>FORRT pages answer</p>"}) == "FORRT pages answer"
