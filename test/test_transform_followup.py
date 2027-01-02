"""Tests for meta/reformatting follow-ups (REPHRASE_PROMPT mode='transform_only')."""

import json
from types import SimpleNamespace

from bs4 import BeautifulSoup
from llama_index.core.schema import NodeWithScore, TextNode

from just_os import messages, qualle
from test_qualle import CONFIG, FakeClient, completion, make_qualle


class MemoryChatManager:
    def __init__(self, initial=None):
        self.messages = list(initial or [])

    def get_history(self, chat_id):
        return list(self.messages)

    def add_message(self, chat_id, message):
        self.messages.append(message)
        return True

    def add_turn(self, chat_id, question, answer, extra=None):  # one transaction in ChatManager
        self.messages += [{"role": "user", "content": question}, {"role": "assistant", "content": answer, **(extra or {})}]
        return True


def _chunk(title, text, doi="10.1234/p1", creator="Smith, A.", licence="CC BY 4.0", score=0.9):
    meta = {
        "title": title,
        "Provider/Creators": creator,
        "DOI": doi,
        "conditions_of_use": licence,
        "Timestamp": "2020-01-01",
    }
    return NodeWithScore(node=TextNode(text=text, metadata=meta), score=score)


def test_rephrase_with_mode_tool_json_fallback_and_malformed():
    history = [
        {"role": "user", "content": "What is preregistration?"},
        {"role": "assistant", "content": "Preregistration locks your plan before data collection [0]."},
    ]
    cm = MemoryChatManager(history)

    # 1. Valid tool call: transform_only keeps user request verbatim
    c1 = FakeClient(completion(tool_arguments=json.dumps({
        "mode": "transform_only",
        "reformulated_query": "ignored rewrite",
    })))
    qp = qualle.QueryProcessor(c1, CONFIG, cm)
    assert qp.rephrase_with_mode("Can you make that shorter?", "c1") == ("Can you make that shorter?", "transform_only")

    # 2. Valid tool call: retrieve rewrites normally
    c2 = FakeClient(completion(tool_arguments=json.dumps({
        "mode": "retrieve",
        "reformulated_query": "What are criticisms of preregistration?",
    })))
    qp2 = qualle.QueryProcessor(c2, CONFIG, cm)
    assert qp2.rephrase_with_mode("What are the criticisms?", "c1") == ("What are criticisms of preregistration?", "retrieve")

    # 3. Malformed mode in tool call falls back to plain JSON
    c3 = FakeClient(
        completion(tool_arguments=json.dumps({"mode": "bogus", "reformulated_query": "shorter"})),
        completion(content='Here you go: {"mode": "transform_only", "reformulated_query": "Translate to German"}'),
    )
    qp3 = qualle.QueryProcessor(c3, CONFIG, cm)
    assert qp3.rephrase_with_mode("Translate to German", "c1") == ("Translate to German", "transform_only")

    # 4. Both malformed -> safe fallback to (original, "retrieve")
    c4 = FakeClient(
        completion(tool_arguments=json.dumps({"mode": "bogus", "reformulated_query": "x"})),
        completion(content='{"mode": "still_bad", "reformulated_query": "x"}'),
    )
    qp4 = qualle.QueryProcessor(c4, CONFIG, cm)
    assert qp4.rephrase_with_mode("Make it shorter", "c1") == ("Make it shorter", "retrieve")


def test_paper_transform_preserves_multi_chunk_tooltips_drops_unused_strips_unknown_and_chains():
    n0 = _chunk("Paper A", "Chunk zero explains hypotheses.", doi="10.1/a", creator="Alice")
    n1 = _chunk("Paper B", "Chunk one explains sample size.", doi="10.1/b", creator="Bob")
    n2 = _chunk("Paper A", "Chunk two explains analysis plans.", doi="10.1/a", creator="Alice")

    q = make_qualle(
        True,
        [n0, n1, n2],
        [n0, n1, n2],
        "Hypotheses come first [0]. Sample size matters [1]. Analysis plans are locked [2].",
    )
    q.config = {**CONFIG, "CONTEXT_METHOD": "hybrid"}
    q.chat_manager = MemoryChatManager()

    # Turn 1: normal paper answer
    t1 = list(q.get_response("Explain preregistration", "chat1"))[-1]
    assert t1["outcome"] == "answered"
    assert len(t1["metadata"]["references"]) == 2  # Paper A ([1]) and Paper B ([2])
    saved = q.chat_manager.messages[-1]
    assert saved["outcome"] == "answered" and saved["citations"]["kind"] == "papers"
    assert set(saved["citations"]["chunks"]) == {"0", "1", "2"}

    # Turn 2: transform_only with stream=True & debug=True — must NOT call router, reference_lookup, or retrieval
    q.references = SimpleNamespace(match=lambda *a: (_ for _ in ()).throw(AssertionError("no ref lookup")))
    q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no router"))
    q.document_retriever.retrieve_and_rerank = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no retrieval"))
    q.query_processor.rephrase_with_mode = lambda query, chat_id, history=None: (query, "transform_only")

    # Edited answer keeps both chunks of Paper A ([0] and [2]), drops Paper B ([1]), hallucinates [9] and a fake URL
    q.response_generator.client_manager = FakeClient(
        completion(content="- Hypotheses [0]\n- Plans [2][9]\n- Combined [0][2] ([fake](https://evil.example/x))")
    )
    evidence = {}
    events = list(q.get_response("Bullet points please", "chat1", stream=True, debug=True, evidence=evidence))
    assert evidence["route"] == "transform_only" and evidence["rewrite"] == "Bullet points please"
    assert [s["n"] for s in evidence["inherited_sources"]] == [0, 2]
    assert "Hypotheses" in evidence["answer"] and "[9]" not in evidence["answer"]
    assert "nodes" not in evidence
    t2 = events[-1]
    assert t2["status"] == "complete" and t2["outcome"] == "answered"
    assert "timings" in t2 and "answer_s" in t2["timings"]
    # Paper B dropped; only Paper A remains as [1]; invented URL stripped
    assert [r["title"] for r in t2["metadata"]["references"]] == ["Paper A"]
    assert "[9]" not in t2["message"] and "evil.example" not in t2["message"]
    soup = BeautifulSoup(t2["message"], "html.parser")
    links = soup.find_all("a", class_="reference-link")
    # Three links: [0] -> [1], [2] -> [1], adjacent [0][2] collapsed to one [1]
    assert [a.text for a in links] == ["[1]", "[1]", "[1]"]
    passages = [json.loads(a["data-reference"])["text"] for a in links]
    assert "Chunk zero explains hypotheses." in passages[0]
    assert "Chunk two explains analysis plans." in passages[1]
    # Debug trace records transform step with inherited_refs
    steps = {s["name"]: s for s in t2["debug"]["steps"]}
    assert "transform" in steps and steps["transform"]["inherited_refs"] == 2

    # Turn 3: chained edit ("Translate to German") sees Turn 2's pruned snapshot (no Paper B)
    q.response_generator.client_manager = FakeClient(
        completion(content="- Hypothesen [0]\n- Ungültig [1]")
    )
    t3 = list(q.get_response("Auf Deutsch bitte", "chat1"))[-1]
    assert t3["outcome"] == "answered"
    assert [r["title"] for r in t3["metadata"]["references"]] == ["Paper A"]
    assert "[1]" not in BeautifulSoup(t3["message"], "html.parser").get_text().split("Ungültig")[1]


def test_forrt_citations_follow_first_use_through_cache_and_edit():
    from test_answer_cache import cache

    pages = [
        {"n": n, "title": title, "url": f"https://forrt.org/{n}/", "excerpt": "Private excerpt"}
        for n, title in enumerate(["Glossary", "Handbook", "Lesson plans", "Other"], 1)
    ]
    answer = "- See **lesson plans** [3, 1].\n    - More 【3】[3]."
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.route = lambda query, router=None: "forrt"
    q.forrt_pages = SimpleNamespace(answer=lambda *a, **kw: {"found": True, "sources": pages, "text": answer})
    q.answer_cache = cache()
    evidence = {}
    first = list(q.get_response("What is preregistration?", "first", evidence=evidence))[-1]
    assert first["outcome"] == "forrt"
    soup = BeautifulSoup(first["message"], "html.parser")
    assert soup.select_one("li li a.reference-link").text == "[1]"
    markers = soup.select("a.reference-link")
    assert [a.text for a in markers] == ["[1]", "[2]", "[1]"]
    assert [json.loads(a["data-reference"])["url"] for a in markers] == [pages[i]["url"] for i in (2, 0, 2)]
    assert "Private excerpt" not in first["message"]
    assert [(r["number"], r["title"]) for r in first["metadata"]["references"]] == [(1, "Lesson plans"), (2, "Glossary")]
    assert first["metadata"]["sources"] == "[1] Lesson plans. https://forrt.org/3/\n[2] Glossary. https://forrt.org/1/"
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == "- See **lesson plans** [1][2].\n    - More [1]."
    assert saved["citations"] == {
        "kind": "forrt",
        "pages": {"1": {"title": "Lesson plans", "url": pages[2]["url"]},
                  "2": {"title": "Glossary", "url": pages[0]["url"]}},
        "allowed_urls": [pages[2]["url"], pages[0]["url"]],
    }
    # The evaluation harness matches the writer's original numbers to all retrieved excerpts.
    assert evidence["answer"] == answer and evidence["forrt"]["sources"] == pages

    q.chat_manager = MemoryChatManager()
    q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no new retrieval"))
    hit = list(q.get_response("what is preregistration", "second"))[-1]
    assert hit["message"] == first["message"] and hit["metadata"] == first["metadata"]
    assert q.chat_manager.messages[-1] == saved

    q.query_processor.rephrase_with_mode = lambda query, chat_id, history=None: (query, "transform_only")
    q.response_generator.client_manager = FakeClient(completion(content="Glossary [2][3]."))
    edit = list(q.get_response("Make it shorter", "second"))[-1]
    links = BeautifulSoup(edit["message"], "html.parser").select("a.reference-link")
    assert [a.text for a in links] == ["[1]"]
    assert json.loads(links[0]["data-reference"])["url"] == pages[0]["url"]
    assert edit["metadata"]["sources"] == "[1] Glossary. https://forrt.org/1/"
    assert q.chat_manager.messages[-1]["content"] == "Glossary [1]."
    assert q.chat_manager.messages[-1]["citations"]["pages"] == {"1": saved["citations"]["pages"]["2"]}


def test_forrt_code_is_neither_cited_nor_renumbered():
    pages = {i: {"title": f"Page {i}", "url": f"https://forrt.org/{i}/"} for i in range(1, 4)}
    code = "Use `data[1]` or\n\n```python\ndata[2] = data[3] + data[7]\n```"
    html, _, refs, saved, _ = qualle.ReferenceProcessor().render_forrt_answer(f"{code}\n\nDetails [3].", pages)
    assert [ref["title"] for ref in refs] == ["Page 3"]
    assert saved == f"{code}\n\nDetails [1]."
    assert not BeautifulSoup(html, "html.parser").select("code a")


def test_forrt_reference_links_are_not_page_markers():
    pages = {i: {"title": f"Page {i}", "url": f"https://forrt.org/{i}/"} for i in range(1, 4)}
    processor = qualle.ReferenceProcessor()
    for text, label in [
        ("See [9] and [1].\n\n[9]: https://forrt.org/3/", "9"),
        ("See [Teams][3] and `foo()`. Details [1].\n\n[3]: https://forrt.org/3/", "Teams"),
        ("[1] explains teams. See [Link][1].\n\n[1]: https://forrt.org/3/", "Link"),
        ("See [2][teams] and [1].\n\n[teams]: https://forrt.org/3/", "2"),
        ("See [2][team   pages] and [1].\n\n[team pages]: https://forrt.org/3/", "2"),
        ("See [1,  2] and [1].\n\n[1, 2]: https://forrt.org/3/", "1,  2"),
        ("See [Teams] [3] and [1].\n\n[3]: https://forrt.org/3/", "Teams"),
        ("See [2][3] and [1].\n\n[3]: https://forrt.org/3/", "2"),
        ("[Items [1, 3]](https://forrt.org/3/) and [1].", "Items [1, 3]"),
    ]:
        html, _, refs, saved, snapshot = processor.render_forrt_answer(text, pages)
        assert [ref["title"] for ref in refs] == ["Page 1"], text
        soup = BeautifulSoup(html, "html.parser")
        assert soup.select_one('a[href="https://forrt.org/3/"]').text == label
        assert processor.render_from_snapshot(saved, snapshot)[0] == html, text


def test_forrt_loose_lists_keep_the_same_pages_after_an_edit():
    pages = {i: {"title": f"Page {i}", "url": f"https://forrt.org/{i}/"} for i in range(1, 4)}
    processor = qualle.ReferenceProcessor()
    for draft in ("- Overview [3].\n\n    - Details [1].", "1. Overview [3].\n\n    Details 【1】."):
        html, _, refs, saved, snapshot = processor.render_forrt_answer(draft, pages)
        assert [ref["title"] for ref in refs] == ["Page 3", "Page 1"]
        assert "Details [2]." in saved
        assert processor.render_from_snapshot(saved, snapshot)[0] == html


def test_forrt_rejected_reference_and_prose_prefix_do_not_become_link_ids():
    pages = {"1": {"title": "Teams", "url": "https://forrt.org/teams/"},
             "2": {"title": "Glossary", "url": "https://forrt.org/glossary/"}}
    processor = qualle.ReferenceProcessor()
    for draft, titles in [
        ("See [Guide][1] and details [2].\n\n[1]: https://example.org/invented", ["Glossary"]),
        ("See [9] and details [2].\n\n[9]: https://example.org/invented", ["Glossary"]),
        ("Summary [2]:\n\n[1]: The glossary defines open science terms.\n\n[other]: https://forrt.org/", ["Glossary", "Teams"]),
    ]:
        html, _, refs, saved, snapshot = processor.render_from_snapshot(draft, {"kind": "forrt", "pages": pages})
        assert "link-" not in saved and "invented" not in saved
        assert [ref["title"] for ref in refs] == titles
        assert processor.render_from_snapshot(saved, snapshot)[0] == html


def test_forrt_code_blocks_never_supply_citations():
    pages = {i: {"title": f"Page {i}", "url": f"https://forrt.org/{i}/"} for i in range(1, 4)}
    processor = qualle.ReferenceProcessor()
    for code in ["   ~~~python\nx[3] = 1\n   ~~~", "Example:\n\n\tdata[2] = 1",
                 "~~~python\ndata[1] = 0\n~~~", "```python\nx = data[2]\n\ny = data[3]\n```",
                 "Example:\n\n    data[2] = data[1]", "- Example:\n\n        data[2] = data[1]"]:
        assert not processor.render_forrt_answer(code, pages)[2]
        html, _, refs, saved, _ = processor.render_forrt_answer(f"{code}\n\nDetails [3].", pages)
        assert [ref["title"] for ref in refs] == ["Page 3"]
        assert saved == f"{code}\n\nDetails [1]."
        assert len(BeautifulSoup(html, "html.parser").select("a.reference-link")) == 1
    text = "Don`t forget [3].\n\nUse `x` and [1]."
    assert processor.render_forrt_answer(text, pages)[3] == "Don`t forget [1].\n\nUse `x` and [2]."


def test_forrt_link_labels_and_definitions_survive_renumbering():
    pages = {1: {"title": "Team", "url": "https://forrt.org/team/"},
             2: {"title": "Broken", "url": ""},
             3: {"title": "Glossary", "url": "https://forrt.org/glossary/"}}
    text = "See [[3]](https://forrt.org/) and [Teams][3]. Read [2][1].\n\n[3]: https://forrt.org/team/"
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, pages)
    assert [ref["title"] for ref in refs] == ["Team"]
    assert [a.text for a in BeautifulSoup(html, "html.parser").select("a")] == ["[3]", "Teams", "[1]"]
    assert processor.render_from_snapshot(saved, snapshot)[0] == html


def test_forrt_without_valid_citations_rewrites_once_then_returns_no_sources(tmp_path):
    from test_answer_cache import cache
    from test_forrt_pages import make_pages

    q = make_qualle(True, [], [], "unused")
    q.route = lambda query, router=None: "forrt"
    q.answer_cache = cache()
    q.forrt_pages, client = make_pages(tmp_path, ["I could not find this."], [0.95, 0.1])
    client.stream_chat_completion = lambda **kw: iter(["Uncited [0][7]. See [1](https://forrt.org/)."])
    question = "What is preregistration?"
    final = list(q.get_response(question, "chat", stream=True))[-1]
    assert len(client.calls) == 1 and "cites no page" in client.calls[0]["messages"][-1]["content"]
    assert final["outcome"] == "no_sources" and final["metadata"]["references"] == []
    assert "Uncited" not in final["message"] and q.answer_cache.lookup(question) is None
    assert "citations" not in q.chat_manager.messages[-1] and "Uncited" not in q.chat_manager.messages[-1]["content"]

    q.forrt_pages, client = make_pages(tmp_path, ["See the team.", "See the team [1]."], [0.95, 0.1])
    final = list(q.get_response(question, "next"))[-1]
    assert len(client.calls) == 2 and client.calls[0]["deadline"] == client.calls[1]["deadline"]
    assert final["outcome"] == "forrt" and final["metadata"]["references"][0]["title"] == "Teams"


def test_forrt_transform_renumbers_and_strips_invented_links():
    q = make_qualle(True, [], [], "unused")
    q.config = {**CONFIG, "CONTEXT_METHOD": "hybrid"}
    q.chat_manager = MemoryChatManager()
    q.route = lambda query, router=None: "forrt"
    q.forrt_pages = SimpleNamespace(
        answer=lambda *a, **k: {
            "text": "Join [Teams](https://forrt.org/about/teams/) [1] or [Slack](https://join.slack.com/t/forrt/x) [2].",
            "sources": [
                {"n": 1, "title": "Teams", "url": "https://forrt.org/about/teams/"},
                {"n": 2, "title": "Get Involved", "url": "https://forrt.org/about/get-involved/"},
            ],
            "found": True,
        }
    )
    t1 = list(q.get_response("How do I join FORRT?", "forrt_chat"))[-1]
    assert t1["outcome"] == "forrt"

    # Turn 2: transform drops [1], keeps [2], hallucinates [5] and a fake URL
    q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no router"))
    q.forrt_pages.answer = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no forrt fetch"))
    q.query_processor.rephrase_with_mode = lambda query, chat_id, history=None: (query, "transform_only")
    q.response_generator.client_manager = FakeClient(
        completion(content="Tritt [Slack](https://join.slack.com/t/forrt/x) bei [2][5] oder [Fake](https://forrt.org/invented/).")
    )
    evidence = {}
    t2 = list(q.get_response("Auf Deutsch kürzer", "forrt_chat", evidence=evidence))[-1]
    assert [(s["n"], s["title"]) for s in evidence["inherited_sources"]] == [(1, "Get Involved")]
    assert t2["outcome"] == "forrt"
    assert "[1]" in t2["message"] and "[2]" not in t2["message"] and "[5]" not in t2["message"]
    assert "https://join.slack.com/t/forrt/x" in t2["message"]
    assert "forrt.org/invented" not in t2["message"]
    assert [(r["number"], r["title"]) for r in t2["metadata"]["references"]] == [(1, "Get Involved")]


def test_transform_after_cache_hit_does_not_write_edit_to_cache():
    n0 = _chunk("Cached Paper", "Cached passage text.", doi="10.1/c", creator="Carol")
    q = make_qualle(True, [n0], [n0], "Long cached answer [0].")
    q.config = {**CONFIG, "CONTEXT_METHOD": "hybrid"}
    q.chat_manager = MemoryChatManager()

    stored = []

    class FakeCache:
        def lookup(self, query, model=None, **kwargs):
            return stored[-1] if stored else None

        def store(self, query, response, text, model=None, citations=None, **kwargs):
            stored.append({"response": response, "text": text, "citations": citations})

    q.answer_cache = FakeCache()
    # First chat populates cache (with citation snapshot)
    list(q.get_response("What is open data?", "chat_a"))
    assert len(stored) == 1 and stored[0]["citations"]["kind"] == "papers"

    # Second chat gets cache hit, then immediately asks for transform_only
    q2_cm = MemoryChatManager()
    q.chat_manager = q2_cm
    hit = list(q.get_response("What is open data?", "chat_b"))[-1]
    assert hit["outcome"] == "answered"

    q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no router"))
    q.document_retriever.retrieve_and_rerank = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no retrieval"))
    q.query_processor.rephrase_with_mode = lambda query, chat_id, history=None: (query, "transform_only")
    q.response_generator.client_manager = FakeClient(completion(content="Short cached [0]."))
    edited = list(q.get_response("Make that shorter", "chat_b"))[-1]
    assert edited["outcome"] == "answered"
    assert [r["title"] for r in edited["metadata"]["references"]] == ["Cached Paper"]
    assert len(stored) == 1  # transform edit was not written to AnswerCache


def test_ineligible_and_legacy_targets_return_localized_notice():
    cases = [
        [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi!", "outcome": "small_talk"}],
        [{"role": "user", "content": "Pizza?"}, {"role": "assistant", "content": "Off topic", "outcome": "off_topic"}],
        [{"role": "user", "content": "Old Q"}, {"role": "assistant", "content": "Legacy answer without snapshot [0]."}],
        [{"role": "user", "content": "Unsourced"}, {"role": "assistant", "content": "No cites.", "outcome": "answered", "citations": {"kind": "papers", "chunks": {}, "docs": {}}}],
        [{"role": "user", "content": "Empty FORRT"}, {"role": "assistant", "content": "No pages.", "outcome": "forrt", "citations": {"kind": "forrt", "pages": {}, "allowed_urls": []}}],
    ]
    for hist in cases:
        q = make_qualle(True, [], [], "unused")
        q.config = {**CONFIG, "CONTEXT_METHOD": "hybrid"}
        q.chat_manager = MemoryChatManager(hist)
        q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no router"))
        q.document_retriever.retrieve_and_rerank = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no retrieval"))
        q.query_processor.rephrase_with_mode = lambda query, chat_id, history=None: (query, "transform_only")
        res = list(q.get_response("Kannst du das kürzer zusammenfassen?", "chat"))[-1]
        assert res["outcome"] == "no_sources"
        assert messages.messages()["de"]["no_transform_target"] in res["message"]
        assert q.response_generator.client_manager.calls == []  # no LLM transform call


def test_citationless_transform_retries_once_then_errors():
    n0 = _chunk("Paper A", "Passage A.", doi="10.1/a", creator="Alice")
    q = make_qualle(True, [n0], [n0], "Original sourced answer [0].")
    q.config = {**CONFIG, "CONTEXT_METHOD": "hybrid"}
    q.chat_manager = MemoryChatManager()
    list(q.get_response("What is preregistration?", "chat1"))

    q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no router"))
    q.document_retriever.retrieve_and_rerank = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no retrieval"))
    q.query_processor.rephrase_with_mode = lambda query, chat_id, history=None: (query, "transform_only")

    # First attempt drops citations; retry retains [0] -> succeeds
    q.response_generator.client_manager = FakeClient(
        completion(content="Shorter without citations."),
        completion(content="Shorter with citation [0]."),
    )
    ok = list(q.get_response("Make it shorter", "chat1"))[-1]
    assert ok["outcome"] == "answered" and len(q.response_generator.client_manager.calls) == 2
    assert [r["title"] for r in ok["metadata"]["references"]] == ["Paper A"]

    # Both attempts drop citations -> returns generation_error instead of unsourced rewrite
    q.response_generator.client_manager = FakeClient(
        completion(content="Still no citations."),
        completion(content="Still none."),
    )
    err = list(q.get_response("Make it even shorter", "chat1"))[-1]
    assert err["outcome"] == "error"
    assert messages.messages()["en"]["generation_error"] in err["message"]


def test_history_baseline_never_runs_rephrase_or_transform():
    n0 = _chunk("Paper", "Passage.", doi="10.1/p", creator="Dan")
    q = make_qualle(True, [n0], [n0], "Answer [0].")
    q.config = {**CONFIG, "CONTEXT_METHOD": "history"}
    q.chat_manager = MemoryChatManager([
        {"role": "user", "content": "What is preregistration?"},
        {"role": "assistant", "content": "Prior [0].", "outcome": "answered", "citations": {"kind": "papers", "chunks": {}, "docs": {}}},
    ])
    q.query_processor.rephrase_with_mode = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no rephrase"))
    res = list(q.get_response("Make that shorter", "chat"))[-1]
    assert res["outcome"] == "answered"


def test_edit_preserves_literal_angle_brackets_beside_a_citation():
    processor = qualle.ReferenceProcessor()
    snapshot = processor.build_paper_snapshot("Original [0].", [_chunk("Paper", "Evidence")], [0], frozenset(), [])
    html, _, refs, _, _ = processor.render_from_snapshot("A&lt;B&gt;C and &lt;b&gt;literal&lt;/b&gt; [0].", snapshot)
    soup = BeautifulSoup(html, "html.parser")
    assert soup.get_text() == "A<B>C and <b>literal</b> [1]."
    assert len(soup.select("a.reference-link")) == len(refs) == 1
    assert json.loads(soup.a["data-reference"])["title"] == "Paper"
