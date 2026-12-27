"""scripts/rechunk.py and eval/compare_chunking.py: the chunk size test (#36)."""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import compare_chunking  # noqa: E402
from scripts.rechunk import document_texts, parse_args  # noqa: E402


def test_rechunk_defaults_to_a_sibling_of_the_input_index(tmp_path):
    import pytest

    argv = [str(tmp_path / "papers"), "512", "--overlap", "0", "--openrouter"]
    args = parse_args(argv)
    assert Path(args.out).parent == tmp_path
    Path(args.out).mkdir()
    with pytest.raises(SystemExit, match="2"):
        parse_args([*argv, "--limit", "2"])
    assert Path(args.out).name.startswith("vs_chunk512_o0_openrouter_")
    assert parse_args(["papers", "512", "--out", "other"]).out == "other"


def node(doc, start, text):
    return SimpleNamespace(ref_doc_id=doc, node_id=f"{doc}-{start}", start_char_idx=start, text=text)


def test_document_texts_puts_overlapping_chunks_back_together():
    text = "One sentence here. Two sentences there. Three at the end."
    nodes = [node("b", 0, "other"), node("a", 19, text[19:]), node("a", 0, text[:30])]  # out of order, overlapping
    out = document_texts(nodes)
    assert out["a"][0] == text and out["a"][2] == 0
    assert out["a"][1].start_char_idx == 0  # the first chunk carries the metadata
    assert out["b"][0] == "other"


def test_document_texts_fills_gaps_and_counts_mismatches():
    out = document_texts([node("a", 0, "abc"), node("a", 5, "def"), node("a", 4, "Yz")])
    assert out["a"][0] == "abc Ydef"  # a space in the gap at 3
    assert out["a"][2] == 1  # "def" at 5 disagrees with the "z" already there


def test_pick_skips_reference_lists_and_caps_chunks_per_paper(monkeypatch):
    monkeypatch.setattr(compare_chunking, "is_reference_chunk", lambda text: text == "refs")
    chunks = [("d1", "t1", "p1", "a"), ("d1", "t1", "p1", "refs"), ("d1", "t1", "p1", "b"),
              ("d1", "t1", "p1", "c"), ("d2", "t2", "p2", "d")]
    assert compare_chunking.pick([-1, 0, 1, 2, 3, 4], chunks, k=3, per_doc=2) == [0, 2, 4]
    assert compare_chunking.pick([0, 2, 4], chunks, k=2, per_doc=2) == [0, 2]


def test_score_gives_hit_reciprocal_rank_and_characters():
    chunks = [("10.1/x", "paper x", "p1", "aaaa"), ("10.1/y", "paper y", "p2", "bb")]
    assert compare_chunking.score([1, 0], chunks, {"10.1/x"}, 0) == (1, 0.5, 6)
    assert compare_chunking.score([1, 0], chunks, {"paper y"}, 1) == (1, 1.0, 6)
    assert compare_chunking.score([1], chunks, {"10.1/x"}, 0) == (0, 0.0, 2)
    assert compare_chunking.title_key("Open Science: A Primer!") == "open science a primer"
