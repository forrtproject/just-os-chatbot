"""eval/answers.py (#54): eval runs, arena rounds and chat turns in one answer record format."""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
import answers  # noqa: E402

FIELDS = ["id", "question", "outcome", "answered_from", "retrieval", "seconds", "cost_usd", "answer", "passages", "sources"]


def test_run_records_carry_sources_with_passages_and_the_model_from_the_file_name(tmp_path):
    run = tmp_path / "run_261113-0800_openai__gpt-oss-20b__route-forrt.csv"
    with open(run, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerow({"id": "pr01", "question": "What?", "outcome": "answered", "answered_from": "papers",
                    "retrieval": "hybrid+rerank", "seconds": "3.5", "cost_usd": "0.0001", "answer": "It is [0].",
                    "passages": json.dumps(["the passage"]), "sources": json.dumps([{"n": 0, "title": "T", "doi": "10.1/a"}])})
        w.writerow({"id": "rf01", "question": "Cook?", "outcome": "refused", "answer": "x" * 2000, "passages": "[]",
                    "sources": "[]"})
    first, second = answers.from_run(run)
    assert first["answer_id"] == "run_261113-0800_openai__gpt-oss-20b__route-forrt#pr01" and first["question_id"] == "pr01"
    assert first["config"]["answer_model"] == "openai/gpt-oss-20b" and first["config"]["route"] == "forrt"
    assert first["sources"] == [{"n": 0, "title": "T", "doi": "10.1/a", "passage": "the passage"}]
    assert first["seconds"] == 3.5 and first["complete"] and not second["complete"]  # 2,000 characters: cut


def test_arena_and_chat_records(tmp_path):
    rounds = tmp_path / "rounds.jsonl"
    rounds.write_text(json.dumps({"time": "t", "battle_id": "b1", "question": "Q", "answers": {
        "A": {"model": "m1", "seconds": 2.0, "answer": "<p>a</p>", "sources": "[1] Paper one. [2] Paper two."}}}) + "\n")
    (record,) = answers.from_rounds(str(rounds))
    assert record["answer_id"] == "arena:b1:m1" and record["question_id"] == ""
    assert [s["title"] for s in record["sources"]] == ["Paper one.", "Paper two."]
    chats = tmp_path / "chats.jsonl"
    chats.write_text("".join(json.dumps({"turn_id": t, "question": "Q", "model": "m", "outcome": o, "answer": "a",
                                          "references": [{"number": 1, "title": "T", "url": "u", "snippet": "s"}]}) + "\n"
                             for t, o in [("t1", "forrt_lookup"), ("t2", "off_topic"), ("t3", "error")]))
    got = [(r["answer_id"], r["outcome"], r["answered_from"]) for r in answers.from_chats(str(chats))]
    assert got == [("chat:t1", "answered", "forrt pages"), ("chat:t2", "refused", ""), ("chat:t3", "error", "")]
    assert answers.from_rounds(str(tmp_path / "none.jsonl")) == [] == answers.from_chats(str(tmp_path / "none.jsonl"))


def test_load_reads_every_store_file(tmp_path):
    answers.write([answers.record("x#1", "run", "Q", {}, "a")], tmp_path / "answers_x.jsonl")
    answers.write([answers.record("chat:t", "chat", "Q", {}, "b")], tmp_path / "answers_chat.jsonl")
    assert set(answers.load(tmp_path)) == {"x#1", "chat:t"}


def test_a_missing_rounds_or_chat_file_leaves_the_stored_answers_alone(tmp_path, monkeypatch):
    out = tmp_path / "answers"
    out.mkdir()
    (out / "answers_arena.jsonl").write_text('{"answer_id": "kept"}\n', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["answers.py", "--rounds", str(tmp_path / "none.jsonl"),
                                      "--chats", str(tmp_path / "none2.jsonl"), "--out", str(out)])
    answers.main()
    assert (out / "answers_arena.jsonl").read_text(encoding="utf-8") == '{"answer_id": "kept"}\n'
    assert not (out / "answers_chat.jsonl").exists()


def test_html_answers_are_stored_as_markdown_with_citation_numbers():
    # #68: the chat and the arena store the page's HTML, eval runs Markdown; the judges should read one form
    html = ('<p>A <strong>preprint</strong> is shared early <a class="reference-link" '
            'data-reference=\'{"title":"a > b"}\' href="#">[1]</a>. p &lt; 0.05</p><ul><li>one [2]</li><li>two</li></ul>')
    assert answers.markdown_of(html) == "A **preprint** is shared early [1]. p < 0.05\n\n- one [2]\n- two"
    assert answers.markdown_of("It is [0].") == "It is [0]."  # a run's Markdown stays as it is


def test_old_runs_without_a_sources_column_keep_their_passages(tmp_path):
    # #68: /review showed "No sources" for runs written before the sources column
    run = tmp_path / "run_261105-2059_m.csv"
    with open(run, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["id", "question", "outcome", "answered_from", "answer", "passages"])
        w.writeheader()
        w.writerow({"id": "q1", "question": "Q", "outcome": "answered", "answered_from": "papers", "answer": "a [1]",
                    "passages": json.dumps(["p0", "p1"])})
        w.writerow({"id": "q2", "question": "Q", "outcome": "answered", "answered_from": "forrt pages", "answer": "b [1]",
                    "passages": json.dumps(["page one"])})
    papers, pages = answers.from_run(run)
    assert papers["sources"] == [{"n": 0, "passage": "p0"}, {"n": 1, "passage": "p1"}]
    assert pages["sources"] == [{"n": 1, "passage": "page one"}]  # forrt.org pages are numbered from 1


def test_arena_answers_have_a_status_and_both_chat_answers_come_from_the_papers(tmp_path):
    # #68: arena answers had an empty "The bot:" status; chat answers routed to "both" had no answered_from
    rounds = tmp_path / "rounds.jsonl"
    rounds.write_text(json.dumps({"time": "t", "battle_id": "b1", "question": "Q", "answers": {
        "A": {"model": "m1", "seconds": 1, "answer": "<p>a [1]</p>", "sources": "[1] P."},
        "B": {"model": "m2", "seconds": 1, "answer": "<p>This model did not answer (API error).</p>", "sources": ""},
        "C": {"model": "m3", "seconds": 1, "answer": "", "sources": "", "error": True}}}) + "\n")
    got = [(r["outcome"], r["answered_from"], r["answer"]) for r in answers.from_rounds(str(rounds))]
    assert got == [("answered", "papers", "a [1]"), ("error", "", "This model did not answer (API error)."),
                   ("error", "", "")]
    chats = tmp_path / "chats.jsonl"
    chats.write_text(json.dumps({"turn_id": "t", "question": "Q", "outcome": "both", "answer": "<p>x</p>"}) + "\n")
    (chat,) = answers.from_chats(str(chats))
    assert (chat["outcome"], chat["answered_from"], chat["answer"]) == ("answered", "papers", "x")
