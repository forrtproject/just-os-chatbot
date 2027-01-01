"""Listing earlier citations must never substitute the results of another search."""

import json
from types import SimpleNamespace

import pytest

from just_os import messages, qualle
from test_evidence_routing import default_chat
from test_qualle import CONFIG, FakeClient, completion, make_qualle, node
from test_transform_followup import MemoryChatManager


def ask(q, question, **kwargs):
    return list(q.get_response(question, "chat", **kwargs))[-1]


def forbid_search(q):
    def unexpected(*args, **kwargs):
        pytest.fail("Listing citations must not run a new query")

    q.query_processor.rephrase_query = q.route = q.document_retriever.retrieve_and_rerank = unexpected
    q.references = SimpleNamespace(match=unexpected)
    q.answer_cache = SimpleNamespace(lookup=unexpected, store=unexpected)
    q.response_generator.client_manager = SimpleNamespace(create_chat_completion=unexpected)


@pytest.mark.parametrize("method", ["hybrid", "rephrase", "history"])
def test_sources_keep_document_order_links_and_verification_once(method):
    nodes = [node("Mullen"), node("Open Science Collaboration"), node("Open Science Collaboration")]
    nodes[0].metadata["link_to_resource"] = "https://example.org/mullen"
    for n in nodes[1:]:
        n.metadata["doi"] = "10.1126/science.aac4716"
    q = make_qualle(True, nodes, nodes, "Replication [2]. Details [1][0].")
    q.config = {**CONFIG, "CONTEXT_METHOD": method, "VERIFY_CITATIONS": True}
    q.document_retriever.unsupported_citations = lambda *args: {1}
    q.chat_manager = MemoryChatManager()
    original = ask(q, "How many findings replicated in the paper with DOI 10.1126/science.aac4716?")
    forbid_search(q)
    evidence = {}
    result = ask(q, "Which sources did you use for that answer? Please list them with links.",
                 stream=True, evidence=evidence)
    assert evidence["route"] == "prior_sources" and "nodes" not in evidence and "rewrite" not in evidence
    assert result["metadata"] == original["metadata"]
    refs = result["metadata"]["references"]
    assert refs[0]["unverified"]
    assert [s["url"] for s in evidence["inherited_sources"]] == [r["url"] for r in refs]
    assert [r["url"] for r in refs] == ["https://doi.org/10.1126/science.aac4716", "https://example.org/mullen"]
    for question in ("Sources?", "Where are your sources?", "Where were the references for that answer?",
                     "Give me the links to the sources.", "Can you give me the sources and links?"):
        assert ask(q, question)["metadata"] == original["metadata"]


def test_paper_snapshot_may_also_contain_a_markdown_link_id():
    nodes = [node("Linked"), node("Cited")]
    q = make_qualle(True, nodes, nodes, "See [Paper A][0] and the findings [1].\n\n[0]: https://example.org/a")
    q.chat_manager = MemoryChatManager()
    original = ask(q, "What did the replication find?")
    assert [r["title"] for r in original["metadata"]["references"]] == ["Cited"]
    assert set(q.chat_manager.messages[-1]["citations"]["chunks"]) == {"0", "1"}
    forbid_search(q)
    assert ask(q, "Sources?")["metadata"] == original["metadata"]
    assert set(q.chat_manager.messages[-1]["citations"]["chunks"]) == {"1"}


def test_mixed_sources_keep_cited_pages_but_not_legacy_suggestions(tmp_path):
    q = default_chat(tmp_path, "both", "Join a team [1]. The study [0].")
    q.chat_manager = MemoryChatManager()
    original = ask(q, "What does the study say and how do I join a FORRT team?")
    assert original["outcome"] == "both"
    q.chat_manager.messages[-1]["citations"]["extra_links"] = [{"title": "Other", "url": "https://forrt.org/"}]
    forbid_search(q)
    result = ask(q, "Give me the sources for that, with links.")
    assert result["outcome"] == "both" and result["metadata"] == original["metadata"]
    assert [r["title"] for r in result["metadata"]["references"]] == ["Teams", "Paper"]
    assert "extra_links" not in q.chat_manager.messages[-1]["citations"]


TEAMS = {"title": "Teams", "url": "https://forrt.org/about/teams/"}
JOIN = {"title": "Join", "url": "https://forrt.org/about/get-involved/"}


@pytest.mark.parametrize("content, pages", [
    ("See [3, 1] and [3][4]. [2](https://example.org/)",
     {"1": JOIN, "2": {"title": "Other", "url": "https://forrt.org/"}, "3": TEAMS, "4": TEAMS}),
    ("See [1][2] and [1].", {"1": TEAMS, "2": JOIN}),
    ("~~~python\nitems[3] = 1\n~~~\n\nSee [1][2].",
     {"1": TEAMS, "2": JOIN, "3": {"title": "Unused", "url": "https://forrt.org/"}}),
    ("  ```python\nx = data[7]\n\nprint(x)\n  ```\n\nSee [1][2].", {"1": TEAMS, "2": JOIN}),
    ("Use `data[7]` or [help][3]. See [1][2].\n\n[3]: https://example.org/", {"1": TEAMS, "2": JOIN}),
])
def test_forrt_legacy_and_filtered_pages(content, pages):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager([{"role": "assistant", "outcome": "forrt", "content": content,
                                         "citations": {"kind": "forrt", "pages": pages}}])
    forbid_search(q)
    for request in ("List your references, please.", "Can you show me the sources you used?"):
        result = ask(q, request)
        assert result["outcome"] == "forrt"
        assert result["metadata"]["references"] == qualle.page_references([TEAMS, JOIN])
        assert result["metadata"]["sources"] == f"[1] Teams. {TEAMS['url']}\n[2] Join. {JOIN['url']}"


def test_bracketed_year_in_page_title_does_not_become_a_citation_on_repeat_or_edit():
    page = {**TEAMS, "title": "FORRT Report [2024]"}
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "Report?", "See [1].", {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": page}},
    })
    for _ in range(2):
        result = ask(q, "Sources?")
        assert result["metadata"]["references"] == qualle.page_references([page])
        assert "[2024]" not in q.chat_manager.messages[-1]["content"]
    q.query_processor.rephrase_with_mode = lambda query, *a, **k: (query, "transform_only")
    q.response_generator.client_manager = FakeClient(completion(content="Report [1]."))
    assert ask(q, "Shorter please")["metadata"] == result["metadata"]


def test_classifier_lists_only_sources_retained_by_last_edit():
    nodes = [node("Dropped"), node("Kept")]
    q = make_qualle(True, nodes, nodes, "One [0]. Two [1].")
    q.chat_manager = MemoryChatManager()
    ask(q, "What is preregistration?")
    q.response_generator.client_manager = FakeClient(completion(content="- Two [1]."))
    client = FakeClient(*(completion(tool_arguments=json.dumps({"mode": mode, "reformulated_query": "ignored"}))
                          for mode in ("transform_only", "prior_sources")))
    q.query_processor = qualle.QueryProcessor(client, CONFIG, q.chat_manager)
    edited = ask(q, "Make it a bullet list")
    forbid_search(q)
    # Use the real follow-up classifier with canned tool output for an indirect request.
    q.query_processor = qualle.QueryProcessor(client, CONFIG, q.chat_manager)
    result = ask(q, "Welche Quellen hast du in deiner letzten Antwort verwendet?")
    assert messages.messages()["de"]["prior_sources"] in result["message"]
    assert result["metadata"] == edited["metadata"]
    assert [r["title"] for r in result["metadata"]["references"]] == ["Kept"]


@pytest.mark.parametrize("previous, notice", [
    (None, "sources_unavailable"),
    ({"content": "Legacy answer [0]."}, "sources_unavailable"),
    ({"content": "Claim [1][2].", "citations": {"kind": "forrt", "pages": {"1": JOIN}}}, "sources_unavailable"),
    ({"content": "Claim [0].", "citations": {"kind": "papers", "chunks": {"0": {}}}}, "sources_unavailable"),
    ({"content": "Hi!", "outcome": "small_talk"}, "no_prior_citations"),
    ({"content": "No cites.", "citations": {"kind": "papers", "chunks": {}, "docs": {}}}, "no_prior_citations"),
    ({"content": "No cites.", "citations": {"kind": "forrt", "pages": {"1": JOIN}}}, "no_prior_citations"),
])
def test_missing_or_uncited_answer_never_searches_or_uses_an_older_turn(previous, notice):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    if previous:
        q.chat_manager.add_turn("chat", "Join?", "See [1].", {"citations": {"kind": "forrt", "pages": {"1": JOIN}}})
        q.chat_manager.messages.append({"role": "assistant", **previous})
    forbid_search(q)
    result = ask(q, "Which sources did you use?")
    assert result["outcome"] == "no_sources" and "metadata" not in result
    assert messages.messages()["en"][notice] in result["message"]


@pytest.mark.parametrize("request_text", [
    "Find two more recent studies.", "Give me more sources for that, with links.", "What are citations?",
    "List the sources you used and find two others.", "What are the sources of publication bias?",
])
def test_requests_for_new_evidence_still_search(request_text):
    nodes = [node("New study")]
    q = make_qualle(True, nodes, nodes, "Recent evidence [0].")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "Join?", "See [1].", {"citations": {"kind": "forrt", "pages": {"1": JOIN}}})
    q.query_processor.rephrase_with_mode = lambda *a, **k: ("New evidence?", "retrieve")
    evidence = {}
    result = ask(q, request_text, evidence=evidence)
    assert evidence["rewrite"] == "New evidence?" and evidence["nodes"] == nodes
    assert result["metadata"]["references"][0]["title"] == "New study"


@pytest.mark.parametrize("question", ["What are citations?", "What are cited sources?", "What are your sources?",
                                      "Show me sources", "references"])
def test_first_turn_without_a_back_reference_uses_normal_routing(question):
    nodes = [node("Study")]
    q = make_qualle(True, nodes, nodes, "Evidence [0].")
    evidence = {}
    result = ask(q, question, evidence=evidence)
    assert result["outcome"] == "answered" and evidence["nodes"] == nodes
