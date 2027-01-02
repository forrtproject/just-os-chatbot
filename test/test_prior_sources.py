"""Listing earlier citations must never substitute the results of another search."""

import json
import re
from types import SimpleNamespace

import pytest

from just_os import messages, qualle
from just_os.citation_code import code_spans
from just_os.citation_math import SOURCE_MARK
from just_os.claims import separate_tables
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
    assert "answer_s" not in result["timings"]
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
    # Older writers also kept the numeric link definition. Recreate that saved input
    # independently of whether the current writer still records unused chunks.
    q.chat_manager.messages[-1]["citations"]["chunks"]["0"] = {
        "doc_key": "linked-only", "tooltip": q.reference_processor.reference_data(nodes[0]),
    }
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
STATS = {"title": "Stats", "url": "https://forrt.org/stats/"}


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
    q.chat_manager.add_turn("chat", "Report?", "See the FORRT Report [2024] [1].", {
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
    ({"content": "Report [2024].", "citations": {"kind": "forrt", "pages": {"1": JOIN}}}, "no_prior_citations"),
    ({"content": "Report [2024]."}, "no_prior_citations"),
    ({"content": "Reports [2024, 2025]."}, "no_prior_citations"),
    ({"content": "Reports [1, 2024]."}, "sources_unavailable"),
    ({"content": "Report [2024] found this [1]."}, "sources_unavailable"),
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


def discuss(q, question, reply, method="hybrid"):
    """Run both model boundaries and the real history, routing and rendering code."""
    forbid_search(q)
    q.config = {**q.config, "CONTEXT_METHOD": method}
    tool = completion(tool_arguments=json.dumps({"mode": "discuss_sources", "reformulated_query": "ignored"}))
    client = FakeClient(tool, completion(content=reply))
    q.query_processor = qualle.QueryProcessor(client, q.config, q.chat_manager)
    q.response_generator.client_manager = client
    evidence = {}
    result = ask(q, question, stream=True, evidence=evidence, debug=True)
    assert evidence["route"] == "discuss_sources" and "nodes" not in evidence
    assert "discuss_sources" in client.calls[0]["tools"][0]["function"]["parameters"]["properties"]["mode"]["enum"]
    record = json.loads(client.calls[1]["messages"][-1]["content"]) if len(client.calls) > 1 else None
    assert ("answer_s" in result["timings"]) == (record is not None)
    assert any(step["name"] == "discuss_sources" for step in result["debug"]["steps"]) == (record is not None)
    if record:
        assert record["request"] == question
        return result, record["previous"]
    return result, None


@pytest.mark.parametrize("method", ["hybrid", "rephrase", "history"])
def test_discussion_after_a_list_tracks_claims_and_display_numbers(method):
    nodes = [node("Replication", "Private passage"), node("Unused"), node("Survey"), node("Survey")]
    nodes[0].metadata["link_to_resource"] = "https://example.org/replication"
    q = make_qualle(True, nodes, nodes, "Broad context [3]. Main result [0]. More context [2].")
    q.chat_manager = MemoryChatManager()
    original = ask(q, "Did the result replicate?")
    q.chat_manager.messages[-1]["citations"]["studies"] = {"unrelated": "comparison"}
    ask(q, "Sources?")
    ask(q, "List those references")
    assert "studies" not in q.chat_manager.messages[-1]["citations"]
    result, record = discuss(q, "Which is the most important reference here?",
                             "For the main result I cited the replication [2]. The survey gives context [1].", method)
    assert record["question"] == "Did the result replicate?"
    assert record["answer"] == "Broad context [1]. Main result [2]. More context [1]."
    assert [(s["number"], s["title"]) for s in record["sources"]] == [(1, "Survey"), (2, "Replication")]
    assert "Private passage" not in str(record)
    assert "Unused" not in str(record)
    assert result["metadata"] == original["metadata"]
    links = qualle.BeautifulSoup(result["message"], "html.parser").select("a.reference-link")
    assert [(a.text, json.loads(a["data-reference"])["title"]) for a in links] == [
        ("[2]", "Replication"), ("[1]", "Survey")]
    second, context = discuss(q, "Nur der Link zur zweiten Quelle, bitte.", "Hier ist die Replikation [2].")
    assert "main result" in context["answer"]
    assert second["metadata"]["references"] == original["metadata"]["references"][1:]
    assert second["metadata"]["sources"].startswith("[2] ")
    assert ">[2]</a>" in second["message"]
    assert ask(q, "Sources?")["metadata"] == second["metadata"]


@pytest.mark.parametrize("listing,number", [(False, 3), (True, 1)])
def test_prior_page_number_matches_legacy_display_or_renumbered_list(listing, number):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    pages = {"1": JOIN, "2": {"title": "Uncited", "url": "https://forrt.org/"}, "3": TEAMS}
    q.chat_manager.add_turn("chat", "How do I find collaborators?", r"Teams [3]. Join [1]. CI [0, 1]. 95% CI \[0, 1\]. See \[2\].", {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": pages}})
    if listing:
        ask(q, "Show references")
    result, record = discuss(q, f"À quoi renvoie [{number}] ?", f"Les équipes [{number}].")
    assert "Uncited" not in str(record)
    assert "95% CI ［0, 1］" in record["answer"]
    assert f"Teams [{number}]" in record["answer"]
    assert result["metadata"]["references"] == [{**qualle.page_references([TEAMS])[0], "number": number}]
    assert f">[{number}]</a>" in result["message"]


def test_discuss_mixed_sources_only_exposes_saved_evidence(tmp_path):
    q = default_chat(tmp_path, "both", "Who to contact [1]. Study findings [0].")
    q.chat_manager = MemoryChatManager()
    ask(q, "Describe the paper and how to contact FORRT.")
    snap = q.chat_manager.messages[-1]["citations"]
    snap["extra_links"] = [{"title": "Uncited", "url": "https://forrt.org/"}]
    ref = list(snap["docs"].values())[1]["ref"]
    ref.update(snippet="Licensed excerpt", unverified=False)
    result, record = discuss(q, "What is the basis for the contact information?",
                             "I cited the Teams page for the contact details [1].")
    assert record["answer"] == "Who to contact [1]. Study findings [2]."
    assert record["sources"][1]["snippet"] == "Licensed excerpt" and not record["sources"][1]["flagged"]
    assert record["sources"][0]["has_link"]
    assert "Uncited" not in str(record)
    assert [r["title"] for r in result["metadata"]["references"]] == ["Teams"]


@pytest.mark.parametrize("reply", ["Fresh work [0].", "Another [1][3].", "No sources.", "See https://new.org [1]."])
def test_unsupported_discussion_does_not_search_or_replace_last_good_answer(reply):
    q = make_qualle(True, [node("Source")], [], "A finding [0].")
    q.chat_manager = MemoryChatManager()
    ask(q, "What was reported?")
    result, _ = discuss(q, "Which report was this?", reply)
    assert result["outcome"] == "error" and "metadata" not in result
    assert len(q.chat_manager.messages) == 2


def test_missing_discussion_context_does_not_prompt_for_an_answer():
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager([{"role": "assistant", "content": "Old claim [2]."}])
    result, record = discuss(q, "Which study did this come from?", "Should never be called")
    assert record is None and messages.messages()["en"]["sources_unavailable"] in result["message"]


def test_discussion_after_edit_uses_only_its_retained_work_and_claim():
    nodes = [node("First"), node("Second")]
    q = make_qualle(True, nodes, nodes, "First claim [0]. Retained claim [1].")
    q.chat_manager = MemoryChatManager()
    ask(q, "What can we conclude?")
    q.query_processor.rephrase_with_mode = lambda query, *a, **kw: (query, "transform_only")
    q.response_generator.client_manager = FakeClient(completion(content="- Retained claim [1]."))
    edited = ask(q, "Keep the last point")
    result, record = discuss(q, "Which of these backed that point?", "The edited answer cited Second [1].")
    assert "First" not in str(record)
    assert "Retained claim [1]" in record["answer"]
    assert result["metadata"] == edited["metadata"]


def test_history_retrieval_still_uses_original_question_after_source_decision():
    nodes = [node("New evidence")]
    q = make_qualle(True, nodes, nodes, "New finding [0].")
    q.config = {**CONFIG, "CONTEXT_METHOD": "history"}
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How to join?", "Teams [1].", {
        "citations": {"kind": "forrt", "pages": {"1": TEAMS}}})
    client = FakeClient(completion(tool_arguments='{"mode":"retrieve","reformulated_query":"Different"}'))
    q.query_processor = qualle.QueryProcessor(client, q.config, q.chat_manager)
    seen = []
    q.route = lambda query, *a, **kw: seen.append(query) or "open_science"
    result = ask(q, "Find something newer.")
    assert seen == ["How to join? Find something newer."]
    assert result["metadata"]["references"][0]["title"] == "New evidence"


@pytest.mark.parametrize("literal", ["Use `x[0]`.", "```python\nx[0] = 1\n```", r"See \[0\].",
                                      "See [study [0]](https://example.org)."])
def test_legacy_paper_with_a_code_or_link_marker_keeps_the_real_citation(literal):
    nodes = [node("Incidental"), node("Finding")]
    q = make_qualle(True, nodes, nodes, "Unused")
    q.chat_manager = MemoryChatManager()
    # Older renderers added the incidental document to the Sources box as [1].
    content = literal + "\n\nResult [1]."
    snapshot = q.reference_processor.build_paper_snapshot(content, nodes, [0, 1], frozenset(), [])
    q.chat_manager.add_turn("chat", "What happened?", content, {"outcome": "answered", "citations": snapshot})
    refs = ask(q, "Sources?")["metadata"]["references"]
    assert [(r["number"], r["title"]) for r in refs] == [(2, "Finding")]
    result, record = discuss(q, "What did the paper contribute?", "The result [2].")
    assert "Incidental" not in str(record) and "Result [2]" in record["answer"]
    assert result["metadata"]["references"] == refs


def test_discussion_labels_intervals_and_escaped_numbers_are_not_citations():
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    pages = {"1": {**JOIN, "title": "Report [2024]", "n": 1, "excerpt": "Private"}, "3": TEAMS}
    q.chat_manager.add_turn("chat", "Reports?", "Konfidenzintervall [0, 1] [3]. Skala [1, 5] [1].", {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": pages}})
    result, record = discuss(q, "What is the interval?", r"95% CI [0, 1] [3]. Report [2024] [1]. No \[5\].")
    assert [r["number"] for r in result["metadata"]["references"]] == [1, 3]
    assert "Private" not in str(record) + result["message"]
    assert "Report ［2024］" in str(record)
    links = qualle.BeautifulSoup(result["message"], "html.parser").select("a.reference-link")
    assert [a.text for a in links] == ["[3]", "[1]"]


@pytest.mark.parametrize("formula", ["$x[0]$", "$2x + beta [1]$", "$$x[2] = 3$$", "$2 [1] Y$", "$2 [2] + x$2"])
def test_math_indices_stay_literal_when_listing_and_discussing_a_saved_page(formula):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    content = f"The result was {formula} [1]."
    q.chat_manager.add_turn("chat", "Which result?", content,
                            {"outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    assert [r["url"] for r in ask(q, "Sources?")["metadata"]["references"]] == [JOIN["url"]]
    result, record = discuss(q, "What was the result?", content)
    expected = formula.replace("[", "［").replace("]", "］")
    assert record["answer"] == f"The result was {expected} [1]."
    soup = qualle.BeautifulSoup(result["message"], "html.parser")
    assert expected in soup.get_text()
    assert [a.text for a in soup.select("a.reference-link")] == ["[1]"]


@pytest.mark.parametrize("note", ["(in US$).", "in 2024 US$.", "– US$.", "US$.", "CA$."])
def test_price_note_does_not_hide_the_cited_paper(note):
    nodes = [node("Fees")]
    q = make_qualle(True, nodes, nodes, "unused")
    q.chat_manager = MemoryChatManager()
    content = f"The fee was $500 [0] {note}"
    snapshot = q.reference_processor.build_paper_snapshot(content, nodes, [0], frozenset(), [])
    q.chat_manager.add_turn("chat", "What did it cost?", content, {"outcome": "answered", "citations": snapshot})
    assert ask(q, "Sources?")["metadata"]["references"][0]["title"] == "Fees"
    _, record = discuss(q, "How much was it?", f"The fee was $500 [1] {note}")
    assert record["answer"] == f"The fee was $500 [1] {note}"


@pytest.mark.parametrize("content", [
    "Use `df$a` for A [1] and `df$b` for B [2].",
    "Use [A](/guide/$a) [1] and [B](/guide/$b) [2].",
    "```tex\n$$\n```\n\nFinding [1][2].\n\n```tex\n$$\n```",
    "~~~tex\r\n$$\r\n~~~\r\n\r\nFinding [1][2].\r\n\r\n~~~tex\r\n$$\r\n~~~",
    "    $$\n\nFinding [1][2].\n\n    $$",
    "The fee was $500 [1, 2] (in US$).",
    "The fee was $500 [1][2] – US$.",
    'The fee was $500 [1][2] "in USD$".',
    "Fee **$500** (incl. 20% VAT) [1][2] US$.",
    "The fee was $500 - 600 [1][2] - US$.",
    "Fees were $500 [1]–$600 [2].",
    "Fees are **$500** [1] and **$600** [2].",
    "The fee is $500 [1] (~$600 [2]).",
    "The fee is $500 [1] and **~$600** [2].",
    "The fee is $500 [1], see **$x[2]$** [2].",
    "A$500 [1], A$600 [2].",
    "|First|Second|\n|---|---|\n|$500 [1]|$600 [2]|",
    "| Fee | Year | Currency |\n| --- | --- | --- |\n| $500 [1] | 2024 | US$ [2] |",
    "| Fee | Note |\n| --- | --- |\n| $500 [1]. | Paid in US$ [2] |",
    "Study | Fee | Note\n--- | --- | ---\n`Trial` | $500 [1] | Paid in US$ [2]",
    "Study | Result\n--- | ---\nA | Enrollment [1]\nThe model used $P(A | B[1])$ [2].",
    "Study | Result\n--- | ---\nA | Enrollment [1]\nThe model used $E[X[1] | Y]$ [2].",
    "Study | Group | Data\n--- | --- | ---\nA | B | Values [1]\nSee $|x[1]|$ [2].",
    "Study | Group | Data\n--- | --- | ---\nA | B | Values [1]\nSee $2|r[1]| > .6$ [2].",
    "Study | Result\n--- | ---\nA | Enrollment [1]\n~~~\n| foo |\n~~~\nThe norm is $|x[1]|$ [2].",
    "Before [1].\n\n~~~python\nz[3]\n~~~~\n\nAfter [2].",
    "|Fee|Study|Type|Formula|\n|---|---|---|---|\n|$500|Report [1]|APC|$ x[3] $|\n\nAfter [2].",
    "> Study | Result\n> --- | ---\n> A | Enrollment [1]\n> See <code>r|x[3]</code> [2].",
    "| Fee | Sources | Note | Currency |\n| --- | --- | --- | --- |\n| $500 | [1][2] | APC | US$ |",
    "Fee $500 [1][2]. Fees are listed in €/$ for authors.",
    "The result was $x[1]$[1] and the comparison used $x[2]$[2].",
    "For ($x[3]!$) [1] and ($y[4]=0$) [2].",
    "Fee $500 [1]-$[2]+x$. The waiver is separate [2].",
    "| Fee | Currency |\n| --- | --- |\n| $500 [1] | US$ [2] |",
])
def test_dollars_in_markdown_do_not_hide_intervening_citations(content):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "Details?", content,
                            {"outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    listing = ask(q, "Sources?")
    assert [r["url"] for r in listing["metadata"]["references"]] == [JOIN["url"], TEAMS["url"]]
    reply = "A [1] and B [2]." if "/guide/" in content else content
    result, record = discuss(q, "Which source supports each part?", reply)
    assert qualle.CITATION_GROUP.findall(record["answer"]) == ["1", "2"]
    soup = qualle.BeautifulSoup(result["message"], "html.parser")
    assert [a.text for a in soup.select("a.reference-link")] == ["[1]", "[2]"]


@pytest.mark.parametrize("tag", ["a", "code", "pre"])
def test_formula_protection_leaves_html_with_links_intact(tag):
    text = f"<{tag}>$x[0]$ [doc](https://example.org/) $y[1]$</{tag}> [2]."
    assert qualle.protect_values(text) == text


@pytest.mark.parametrize("example", [
    "Use `df[1, 2]`.", "```r\ndf[1, 2]\n```", "    df[1, 2]", "<code>df[1, 2]</code>",
])
def test_discussion_normalizes_citation_groups_only_in_prose(example):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "Indexing?", "Rows [1]. Columns [2].",
                            {"outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    result, _ = discuss(q, "How do I select that cell?", f"{example}\n\nUse both [1, 2].")
    soup = qualle.BeautifulSoup(result["message"], "html.parser")
    assert soup.code.get_text().strip() == "df[1, 2]"
    assert [a.text for a in soup.select("a.reference-link")] == ["[1]", "[2]"]
    assert q.chat_manager.messages[-1]["content"] == f"{example}\n\nUse both [1][2]."


def test_indented_fence_and_list_formula_do_not_create_citations():
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    content = "- First [1].\n\n    - Formula $x[2]$ and CI [0, 1] [1]."
    q.chat_manager.add_turn("chat", "Details?", content,
                            {"outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    assert [r["url"] for r in ask(q, "Sources?")["metadata"]["references"]] == [JOIN["url"]]
    reply = "  ```r\n  x <- 1\n\n  df[1, 2]\n  ```\n\nUse this [1]."
    result, _ = discuss(q, "Show the calculation.", reply)
    soup = qualle.BeautifulSoup(result["message"], "html.parser")
    assert soup.pre.code.get_text().strip() == "x <- 1\n\n  df[1, 2]"
    assert [a.text for a in soup.select("a.reference-link")] == ["[1]"]


@pytest.mark.parametrize("child", ["- Child", "1. Child", "A second paragraph"])
def test_indented_list_content_uses_display_numbers_but_code_stays_literal(child):
    nodes = [node("First"), node("Second")]
    q = make_qualle(True, nodes, nodes, "unused")
    q.chat_manager = MemoryChatManager()
    content = f"- Parent [0].\n\n    {child} [1].\n\n            df[0]\n"
    snapshot = q.reference_processor.build_paper_snapshot(content, nodes, [0, 1], frozenset(), [])
    q.chat_manager.add_turn("chat", "Details?", content, {"outcome": "answered", "citations": snapshot})
    prompt = qualle.classifier_text(q.chat_manager.messages[-1])
    assert prompt == f"- Parent [1]. {child} [2]. df[0]"
    reply = f"- Parent [1].\n\n    {child} [1, 2].\n\n            df[1, 2]"
    result, _ = discuss(q, "Which papers support the second point?", reply)
    soup = qualle.BeautifulSoup(result["message"], "html.parser")
    assert soup.code.get_text().strip() == "df[1, 2]"
    assert [a.text for a in soup.select("a.reference-link")] == ["[1]", "[1]", "[2]"]


def test_selective_link_retains_the_original_cited_claim_without_an_unrelated_work():
    nodes = [node("Survey"), node("Field study")]
    q = make_qualle(True, nodes, nodes, "Surveyed students [0]. Observed teachers [1].")
    q.chat_manager = MemoryChatManager()
    ask(q, "Who participated?")
    ref = list(q.chat_manager.messages[-1]["citations"]["docs"].values())[1]["ref"]
    ref["snippet"] = "See [12] for details."
    selected, record = discuss(q, "Only the second link, please.", "The field study [2].")
    assert "[12]" not in str(record)
    assert selected["metadata"]["references"][0]["number"] == 2
    result, record = discuss(q, "What did this source support?", "The observation of teachers [2]. See [12] for details.")
    assert "See ［12］" in result["message"]
    assert "Observed teachers [2]" in str(record)
    assert "Surveyed" not in str(record)
    assert result["metadata"] == selected["metadata"]


@pytest.mark.parametrize("answer,first,second", [
    ("Volunteers enrolled. [0] Interviews began. [1]", "Volunteers", "Interviews"),
    ("Volunteers enrolled.\n[0] Interviews began.\n[1]", "Volunteers", "Interviews"),
    ("Volunteers enrolled.  \n[0] Interviews began.  \n[1]", "Volunteers", "Interviews"),
    ("Students used version A. [0] Teachers used version B. [1]", "Students", "Teachers"),
    ("Students volunteered. [0]; [1] Teachers were recruited.", "Students", "Teachers"),
    ("Enrollment was 15. [0] Attendance was 9. [1]", "Enrollment was 15", "Attendance was 9"),
    ("Data (n = 25) were shared [0]. Notes + slides were private [1].", "n = 25)", "Notes + slides"),
    ("Smith, A. [0] surveyed pupils. Tan, B. [1] interviewed parents.", "pupils", "parents"),
    ("« Les élèves ont participé. » [0] « Les écoles ont répondu. » [1]", "élèves", "écoles"),
    ("「志愿者报名了。」[0]「访谈开始了。」[1]", "志愿者", "访谈"),
    ("The sample was 3 * 40 [0]. The controls numbered 2 * 20 [1].", "3 * 40", "2 * 20"),
    ("The threshold was |r| > .4 [0]. The result was |r| < .3 [1].", "|r| > .4", "|r| < .3"),
    ("The median was\n27. [0] The mean was\n22. [1]", "median was 27", "mean was 22"),
    ("The score was:\n10. [0] The baseline was:\n5. [1]", "score was: 10", "baseline was: 5"),
    ("Lee et al. wrote “Volunteers enrolled.” [0] Interviews began [1].", "Volunteers", "Interviews"),
    ("志愿者报名了。[0]访谈开始了。[1]", "志愿者", "访谈"),
    ("- Volunteers enrolled [0]\n- Interviews began [1]", "Volunteers", "Interviews"),
    ("- Sampling [0]\n    - Recruitment [1]", "Sampling", "Recruitment"),
    ("| Who | What |\n|---|---|\n| Volunteers [0] | Interviews [1] |", "Volunteers", "Interviews"),
    ("| What | Source |\n|---|---|\n| Enrollment | [0] |\n| Interviews | [1] |", "Enrollment", "Interviews"),
    ("| Source | What |\n|---|---|\n| [0] | Enrollment |\n| [1] | Interviews |", "Enrollment", "Interviews"),
])
@pytest.mark.parametrize("number", [1, 2])
def test_claim_after_a_targeted_link_stays_with_its_source(answer, first, second, number):
    nodes = [node("Registration"), node("Report")]
    q = make_qualle(True, nodes, nodes, answer)
    q.chat_manager = MemoryChatManager()
    ask(q, "How was the study run?")
    discuss(q, f"Can I have a permalink for item {number} alone?", f"Here it is [{number}].")
    _, record = discuss(q, "Remind me where that came into the story.", f"You cited this [{number}].")
    wanted, other = (first, second) if number == 1 else (second, first)
    assert wanted in record["earlier_claims"] and other not in record["earlier_claims"]
    assert qualle.CITATION_GROUP.findall(record["earlier_claims"]) == [str(number)]


@pytest.mark.parametrize("group", ["[1][2]", "[1], and [2]", "[1]\n[2]", "[1, 2]"])
def test_narrowing_a_page_discussion_cannot_turn_joint_evidence_into_a_single_source(group):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    answer = f"Both pages describe the community. {group} Teams are listed here. [2]\n\n[1]"
    q.chat_manager.add_turn("chat", "How do I take part?", answer, {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    discuss(q, "Where do the pages overlap?", "Both mention the community [1][2].")
    _, both = discuss(q, "Send just the first page.", "Here it is [1].")
    assert "Both pages" in both["earlier_claims"] and "Teams" in both["earlier_claims"]
    _, one = discuss(q, "What did that page alone establish?", "The record is insufficient [1].")
    assert one["earlier_claims"] == ""


def test_context_limit_does_not_cut_a_joint_citation_in_half():
    answer = "Intro [1]. Evidence".ljust(7997) + "[1][2]"
    assert answer[:8000].endswith("[1]")
    assert qualle.bounded_answer(answer) == "Intro [1]. Evidence"


def test_the_length_limit_does_not_halve_a_shared_statement():
    first, shared = "Data help [1]. " * 530, "Both data [1] and " + "very " * 20 + "open code [2] are required."
    for answer in (f"{first}\n\n{shared}", f"{first}\n{shared}", first + shared, f"{first}\n\n{shared.replace(' and ', chr(10) + 'and ')}"):
        assert "Both data [1]" in answer[:8000] and "[2]" not in answer[:8000]
        bounded = qualle.bounded_answer(answer)
        assert "Both data [1]" not in bounded and bounded.count("Data help [1].") == 530


@pytest.mark.parametrize("answer", [
    "The result [1], [2] is significant.",
    "The students [1], [2] took part.",
    "Students volunteered [1], [2] teachers were recruited.",
    "研究人员 [1]，[2] 报告了结果。",
    "الطلاب [1]، [2] شاركوا في الدراسة.",
    "शोधकर्ताओं [1], [2] ने परिणाम बताए।",
])
def test_ambiguous_marker_pairs_do_not_produce_fragments_for_a_single_source(answer):
    assert qualle.retained_claims(answer, {"1", "2"}) == answer
    assert qualle.retained_claims(answer, {"1"}) == qualle.retained_claims(answer, {"2"}) == ""


@pytest.mark.parametrize("subject", ["Lee et al.", "A. Smith", "The U.S. team", "Dr. Jones", "Fig. 1"])
def test_abbreviation_in_next_claim_does_not_break_a_joint_citation(subject):
    nodes = [node("Survey"), node("Protocol"), node("Report")]
    answer = f"Teachers enrolled. [0]; [1] {subject} reported interviews [2]."
    q = make_qualle(True, nodes, nodes, answer)
    q.chat_manager = MemoryChatManager()
    ask(q, "How did the study work?")
    discuss(q, "Which papers did you cite for each part?", "Enrollment [1][2]. Interviews [3].")
    _, both = discuss(q, "Just the last link.", "Report [3].")
    assert "Teachers enrolled. [1]; [2]" in both["earlier_claims"]
    _, selected = discuss(q, "What was it used for?", "Interviews [3].")
    assert selected["earlier_claims"] == f"{subject} reported interviews [3]."


@pytest.mark.parametrize("answer,number,claim", [
    ("Background only\n- Enrollment [0]\n- Interviews [1]", 1, "Enrollment [1]"),
    ("Round 2\n- 10? [0]\n- 20! [1]", 2, "20! [2]"),
    ("The answer remains no. A replication failed [0]. The grant was No. ERC-42 [1].",
     2, "The grant was No. ERC-42 [2]."),
    ("The study was registered [0]. The answer is no. OSF [1] hosts the data.",
     2, "OSF [2] hosts the data."),
    ("The study [0] reported: no. OSF [1] hosts the data.", 1, "The study [1] reported: no."),
    ("The study [0] found the answer remains no. OSF [1] hosts the data.", 2, "OSF [2] hosts the data."),
    ("Study | Result\n--- | ---\nA | Enrollment [0]\nThe model used P(A | B) [1].",
     2, "The model used P(A | B) [2]."),
    ("Study | Result\n--- | ---\nA | Enrollment [0]\nThe model used P((A) | B) [1].",
     2, "The model used P((A) | B) [2]."),
    ("Study | Result\n--- | ---\nA | Enrollment [0]\nThe model used $E[X | Y]$ [1].",
     2, "The model used $E[X | Y]$ [2]."),
    ("Study | Group | N\n--- | --- | ---\nA | B | 25 [0]\nThe test used |r|>.3 [1].",
     2, "The test used |r|>.3 [2]."),
    ("Study | Group | N\n--- | --- | ---\nA | B | 25 [0]\n2|r| > .6 [1].",
     2, "2|r| > .6 [2]."),
    ("Study | Group | N\n--- | --- | ---\nA | B | 25 [0]\nThe distance was |x - y| [1].",
     2, "The distance was |x - y| [2]."),
    ("Study | Group | N | Result\n--- | --- | --- | ---\nA | B | 25 | Enrollment [0]\nThe test used |r| > .3 [1].",
     2, "The test used |r| > .3 [2]."),
])
def test_selected_source_retains_only_its_original_claim(answer, number, claim):
    nodes = [node("Plan"), node("Report")]
    q = make_qualle(True, nodes, nodes, answer)
    q.chat_manager = MemoryChatManager()
    original = ask(q, "How did the study work?")
    assert len(original["metadata"]["references"]) == 2
    # The renderer may remove math delimiters. Keep the same visible
    # expression and source number when the next turn narrows the answer.
    visible = qualle.BeautifulSoup(qualle.render_answer(claim), "html.parser").get_text()
    assert visible in qualle.BeautifulSoup(original["message"], "html.parser").get_text()
    discuss(q, f"Just link {number}.", f"Here it is [{number}].")
    _, record = discuss(q, "What supported that?", f"See the citation [{number}].")
    assert record["earlier_claims"] == visible


def test_literal_backticks_in_saved_prose_do_not_hide_the_selected_source():
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    content = r"Use [1] for the code ``a ` b [3]``. See \`source [2] here\`."
    q.chat_manager.add_turn("chat", "Details?", content, {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    assert [ref["url"] for ref in ask(q, "Sources?")["metadata"]["references"]] == [JOIN["url"], TEAMS["url"]]
    discuss(q, "Link the second source.", "Here [2].")
    _, record = discuss(q, "What did it support?", "The example [2].")
    assert record["earlier_claims"] == "See `source [2] here`."


@pytest.mark.parametrize("forrt", [False, True])
def test_new_answer_and_saved_followups_keep_the_statistic_after_a_table(forrt):
    first, second = (1, 2) if forrt else (0, 1)
    answer = f"Study | Result\n--- | ---\nA | Enrollment [{first}]\nThe threshold was |r|>.3 [{second}]."
    nodes = [node("Plan"), node("Report")]
    q = make_qualle(True, nodes, nodes, answer)
    q.chat_manager = MemoryChatManager()
    if forrt:
        q.route = lambda *a, **kw: "forrt"
        pages = [{**TEAMS, "n": 1}, {**JOIN, "n": 2}]
        q.forrt_pages = SimpleNamespace(answer=lambda *a, **kw: dict(text=answer, sources=pages, found=True))
    first_answer = ask(q, "How was the threshold set?")
    soup = qualle.BeautifulSoup(first_answer["message"], "html.parser")
    assert "Enrollment" in soup.table.get_text()
    assert "The threshold was |r|>.3 [2]." in soup.p.get_text()
    assert len(first_answer["metadata"]["references"]) == 2
    assert f"[{first}]\n\nThe threshold was |r|>.3 [{second}]." in q.chat_manager.messages[-1]["content"]
    assert ask(q, "List your sources.")["metadata"] == first_answer["metadata"]
    discuss(q, "Only link two.", "Here [2].")
    _, record = discuss(q, "Which part came from that one?", "The threshold [2].")
    assert record["earlier_claims"] == "The threshold was |r|>.3 [2]."
    assert record["original_question"] == "How was the threshold set?"


@pytest.mark.parametrize("forrt", [False, True])
@pytest.mark.parametrize("border", ["", "|"])
@pytest.mark.parametrize("formula", ["2|x|", "E[X | Y]", r"E[X \| Y]"])
def test_a_bar_in_a_formula_keeps_the_citation_in_its_table_cell(forrt, border, formula):
    def table(number):
        rows = ("Study | Result", "--- | ---", f"A | ${formula}$-1 [{number}]")
        return "\n".join(border + row + border for row in rows)

    shown = formula.replace("\\", "") + "-1 [1]"
    nodes = [node("Report")]
    q = make_qualle(True, nodes, nodes, table(0))
    q.chat_manager = MemoryChatManager()
    if forrt:
        q.route = lambda *a, **kw: "forrt"
        q.forrt_pages = SimpleNamespace(answer=lambda *a, **kw: dict(text=table(1), sources=[{**JOIN, "n": 1}], found=True))
    answer = ask(q, "What was the threshold?")
    listing = ask(q, "Sources?")
    assert len(listing["metadata"]["references"]) == 1
    assert listing["metadata"] == answer["metadata"]
    discussion, record = discuss(q, "Which source gives that threshold?", table(1))
    for result in (answer, discussion):
        cell = qualle.BeautifulSoup(result["message"], "html.parser").select_one("tbody td:last-child")
        assert shown in cell.get_text().replace("$", "")
        if result is discussion or not forrt:
            assert cell.select_one("a.reference-link").text == "[1]"
    assert shown in record["answer"].replace("\\", "").replace("$", "")
    assert ask(q, "Sources?")["metadata"] == listing["metadata"]


@pytest.mark.parametrize("answer, cited", [
    ("Fees are **$500 [1]** and **$600 [2]**.", ["Join", "Teams"]),
    ("Fees are **$500** [1] and *$600 [2]*.", ["Join", "Teams"]),
    ("The fee is $500 [1] (+$100 [2]).", ["Join", "Teams"]),
    ("|Fee|Study|Formula|\n|---|---|---|\n|$500|Plan [1]|$ x[3] $ [2]|", ["Join", "Teams"]),
    ("Fee|Study|Formula\n---|---|---\n$500|Plan [1]|See $ x[3] $ [2]", ["Join", "Teams"]),
    ("```x[2]``` [1].\n\nFormula $x[3]$ and claim [1].\n\n```python\ny = 1\n```", ["Join"]),
    ("Claim [1].\n\n> ~~~python\n> z[3]\n> ~~~\n\nNext [2].", ["Join", "Teams"]),
])
def test_source_list_includes_cited_prices_and_excludes_formula_and_code_indices(answer, cited):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    pages = {"1": JOIN, "2": TEAMS, "3": {"title": "Uncited", "url": "https://forrt.org/uncited/"}}
    q.chat_manager.add_turn("chat", "What did you find?", answer, {"citations": {"kind": "forrt", "pages": pages}})
    forbid_search(q)
    result = ask(q, "Sources?")
    assert [r["title"] for r in result["metadata"]["references"]] == cited


def test_table_example_in_fenced_code_is_not_rewritten():
    q = make_qualle(True, [], [], "unused")
    example = "~~~text\nStudy | Result\n--- | ---\nA | B\nP(A | B)\n~~~"
    assert q.response_generator.post_process_response(example) == example


@pytest.mark.parametrize("missing", ["doc", "chunk"])
@pytest.mark.parametrize("question", ["Sources?", "Which study supported the result?"])
def test_missing_joint_paper_prevents_partial_attribution(missing, question):
    nodes = [node("First"), node("Second")]
    q = make_qualle(True, nodes, nodes, "Joint claim [0][1].")
    q.chat_manager = MemoryChatManager()
    ask(q, "What did they report?")
    snapshot = q.chat_manager.messages[-1]["citations"]
    if missing == "doc":
        del snapshot["docs"][snapshot["chunks"]["1"]["doc_key"]]
    else:
        del snapshot["chunks"]["1"]
    forbid_search(q)
    if question == "Sources?":
        result = ask(q, question)
    else:
        result, record = discuss(q, question, "Should never be called.")
        assert record is None
    assert messages.message("sources_unavailable", question) in result["message"]
    assert "metadata" not in result


@pytest.mark.parametrize("line", ["The test used |r| > .3 [2].", "See <code>a|x[2]|b</code> [2].",
                                  "| B | $2|x|$-1 [2] |"])
def test_recovering_prose_after_a_table_does_not_surface_clipped_citations(line):
    answer = f"Study | Result\n--- | ---\nA | Enrollment [1]\n{line}"
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "Study?", answer, {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    # Python-Markdown discarded the third cell, including [2], in this legacy answer.
    refs = ask(q, "Which sources did you use?")["metadata"]["references"]
    assert [ref["url"] for ref in refs] == [JOIN["url"]]


@pytest.mark.parametrize("lead,gap", [
    ("95% CI:", " "), ("95% CrI", " "), ("x =", " "), ("Intervalle de confiance", " "),
    ("Werte im Intervall", " "), ("Werte im Intervall", "; "), ("The interval was", ", "),
    ("The interval was", "，"), ("Werte im Intervall", "；"), ("The interval was", "\n"),
    ("The interval was", ",\n"), ("The interval was", "؛ "), ("Intervalle de confiance", " ; "),
])
def test_legacy_interval_with_two_valid_ids_does_not_add_them_to_a_claim(lead, gap):
    nodes = [node("Plan"), node("Design"), node("Results")]
    q = make_qualle(True, nodes, nodes, "unused")
    q.chat_manager = MemoryChatManager()
    content = f"Plan [0]. Design [1]. {lead} [0, 1]{gap}[2]."
    snapshot = q.reference_processor.build_paper_snapshot(content, nodes, [0, 1, 2], frozenset(), [])
    q.chat_manager.add_turn("chat", "What did they find?", content, {"outcome": "answered", "citations": snapshot})
    ask(q, "List your sources.")
    _, original = discuss(q, "Only the results link.", "Results [3].")
    assert original["answer"] == f"Plan [1]. Design [2]. {lead} ［0, 1］{gap}[3]."
    _, record = discuss(q, "What did it say?", "The interval [3].")
    assert record["earlier_claims"] == " ".join(f"{lead} ［0, 1］{gap}[3].".split())


@pytest.mark.parametrize("group,ids", [
    ("[0, 1]", ["0", "1"]), ("[0, 1][2]", ["0", "1", "2"]),
    ("[1, 0] [2]", ["1", "0", "2"]), ("[0, 1, 2]", ["0", "1", "2"]),
])
def test_legacy_groups_stay_citations_even_if_the_same_sources_also_appear_alone(group, ids):
    answer = f"Plan [0]. Design [1]. Shared result {group}."
    prose, markers = qualle.source_markers(answer, {"0", "1", "2"})
    assert prose == answer
    assert markers == ["0", "1"] + ids


@pytest.mark.parametrize("tail", [
    "Shared result [0, 1], [2].",
    "Shared result [0, 1]; [2].",
    "Shared result [0, 1]\n[2].",
    "Werte im Intervall [0, 1]\n\n[2].",
    "Werte im Intervall [0, 1],\n \n[2].",
])
def test_legacy_group_keeps_its_sources_without_a_local_value_cue_and_following_citation(tail):
    answer = "Plan [0]. Design [1]. " + tail
    assert qualle.source_markers(answer, {"0", "1", "2"}) == (answer, ["0", "1", "0", "1", "2"])


def test_legacy_group_is_the_only_record_of_two_cited_works():
    answer = "Shared result [0, 1] [2]."
    assert qualle.source_markers(answer, {"0", "1", "2"}) == (answer, ["0", "1", "2"])


@pytest.mark.parametrize("value", [r"\[0, 1\]", "range [0, 1]", "95% CI: [0, 1]", "x = [0, 1]"])
def test_closed_interval_keeps_both_endpoints_through_discussion(value):
    nodes = [node("Method"), node("Design"), node("Bounds")]
    q = make_qualle(True, nodes, nodes, "unused")
    q.chat_manager = MemoryChatManager()
    content = f"Method [0]. Design [1]. Both 0 and 1 belong to the closed set {value} [2]."
    snapshot = q.reference_processor.build_paper_snapshot(content, nodes, [0, 1, 2], frozenset(), [])
    snapshot["docs"][snapshot["chunks"]["2"]["doc_key"]]["ref"]["snippet"] = "The range is [0, 1]."
    q.chat_manager.add_turn("chat", "Which endpoints are included?", content,
                            {"outcome": "answered", "citations": snapshot})
    assert len(ask(q, "Sources?")["metadata"]["references"]) == 3
    result, original = discuss(q, "Which paper includes both endpoints?", f"Both endpoints are included in {value} [3].")
    assert "［0, 1］ [3]." in original["answer"]
    assert original["sources"][2]["snippet"] == "The range is ［0, 1］."
    soup = qualle.BeautifulSoup(result["message"], "html.parser")
    assert "［0, 1］" in soup.get_text()
    assert [a.text for a in soup.select("a.reference-link")] == ["[3]"]
    _, record = discuss(q, "Does that include zero?", "Yes [3].")
    assert "［0, 1］ [3]." in record["answer"]
    assert "Both 0 and 1 belong" in record["earlier_claims"]
    assert "［0, 1］ [3]." in record["earlier_claims"]
    assert [source["number"] for source in record["sources"]] == [3]


def test_legacy_interval_before_a_group_keeps_both_actual_citations():
    text = "Plan [0]. Design [1]. Intervall [0, 1] [2, 3]."
    prose, markers = qualle.source_markers(text, {"0", "1", "2", "3"})
    assert prose.endswith("Intervall ［0, 1］ [2, 3].")
    assert markers == ["0", "1", "2", "3"]


@pytest.mark.parametrize("answer,expected", [
    ("Method [0]. Results [1]. Use `x[0]`.", "Method [1]. Results [2]. Use `x[0]`."),
    ("Unmatched `tick\n## Method [0]\nResults [1]. Use `x[0]`.",
     "Unmatched `tick ## Method [1] Results [2]. Use `x[0]`."),
])
def test_history_classifier_sees_display_numbers_on_the_first_followup(answer, expected):
    nodes = [node("First"), node("Second")]
    q = make_qualle(True, nodes, nodes, answer)
    q.chat_manager = MemoryChatManager()
    ask(q, "What happened?")
    discuss(q, "Which work is [2]?", "Second [2].", "history")
    prompt = q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert expected in prompt


def test_legacy_interval_cannot_add_an_unrelated_paper_to_a_claim():
    nodes = [node("Method"), node("Unused"), node("Results")]
    q = make_qualle(True, nodes, nodes, "unused")
    q.chat_manager = MemoryChatManager()
    content = "Method [0]. Werte im Intervall [0, 1] [2]."
    snapshot = q.reference_processor.build_paper_snapshot(content, nodes, [0, 2], frozenset(), [])
    q.chat_manager.add_turn("chat", "Was kam heraus?", content, {"outcome": "answered", "citations": snapshot})
    _, original = discuss(q, "Den zweiten Link bitte.", "Ergebnisse [2].")
    assert original["answer"] == "Method [1]. Werte im Intervall ［0, 1］ [2]."
    _, record = discuss(q, "Was ist daraus zitiert?", "Das Intervall [2].")
    assert record["earlier_claims"] == "Werte im Intervall ［0, 1］ [2]."


@pytest.mark.parametrize("mode,question,prior,notice", [
    ("prior_sources", "Welche Quellen hast du verwendet?", "Earlier claim [2].", "sources_unavailable"),
    ("discuss_sources", "Which study did this come from?", "Earlier claim [2].", "sources_unavailable"),
    ("discuss_sources", "Which study did this come from?", "No citations here.", "no_prior_citations"),
])
def test_history_source_decision_without_a_snapshot(mode, question, prior, notice):
    q = make_qualle(True, [], [], "unused")
    q.config = {**CONFIG, "CONTEXT_METHOD": "history"}
    q.chat_manager = MemoryChatManager([{"role": "assistant", "content": prior}])
    forbid_search(q)
    client = FakeClient(completion(tool_arguments=json.dumps({"mode": mode, "reformulated_query": question})))
    q.query_processor = qualle.QueryProcessor(client, q.config, q.chat_manager)
    result = ask(q, question)
    assert messages.message(notice, question) in result["message"]


@pytest.mark.parametrize("fallback", ["  PRIOR_SOURCES ", "discuss_SOURCES", "unrecognized", None, ["retrieve"]])
def test_history_validates_tool_and_plain_json_before_routing(fallback):
    q = make_qualle(True, [], [], "unused")
    q.config = {**CONFIG, "CONTEXT_METHOD": "history"}
    q.chat_manager = MemoryChatManager([{"role": "assistant", "content": "Old answer [2]."}])
    forbid_search(q)
    client = FakeClient(completion(tool_arguments='{"mode":"other"}'),
                        completion(content=json.dumps({"mode": fallback})))
    q.query_processor = qualle.QueryProcessor(client, q.config, q.chat_manager)
    evidence = {}
    result = ask(q, "Which work did you cite?", evidence=evidence)
    assert len(client.calls) == 2
    if isinstance(fallback, str) and fallback.strip().lower() in qualle.SOURCE_MODES:
        assert evidence["route"] == fallback.strip().lower()
        assert result["outcome"] == "no_sources"
    else:
        assert result["outcome"] == "error"
        assert len(q.chat_manager.messages) == 1


@pytest.mark.parametrize("list_first", [True, False])
def test_missing_paper_tooltip_uses_document_metadata_without_passage(list_first):
    nodes = [node("Field study", "Restricted passage")]
    q = make_qualle(True, nodes, nodes, "Observed teachers [0].")
    q.chat_manager = MemoryChatManager()
    original = ask(q, "Who participated?")
    snapshot = q.chat_manager.messages[-1]["citations"]
    del snapshot["chunks"]["0"]["tooltip"]
    if list_first:
        forbid_search(q)
        evidence = {}
        assert ask(q, "Sources?", evidence=evidence)["metadata"] == original["metadata"]
        assert evidence["inherited_sources"][0]["title"] == "Field study"
    result, _ = discuss(q, "Where did the observation come from?", "The field study [1].")
    assert result["metadata"] == original["metadata"]
    link = qualle.BeautifulSoup(result["message"], "html.parser").select_one("a.reference-link")
    tooltip = json.loads(link["data-reference"])
    assert tooltip["title"] == "Field study" and tooltip["text"] == ""
    assert tooltip["url"] == original["metadata"]["references"][0]["url"]
    assert "tooltip" not in snapshot["chunks"]["0"]


@pytest.mark.parametrize("restricted", [False, True])
def test_discussion_keeps_a_paper_warning_separate_from_unrelated_excerpts(restricted):
    nodes = [node("Survey", "Teachers took part in a survey of classroom practices."),
             node("Survey", "Schools were invited by email and given one week to reply.")]
    for passage in nodes:
        passage.metadata["conditions_of_use"] = "CC BY 4.0"
    if restricted:
        nodes[1].metadata["conditions_of_use"] = "All rights reserved"
    q = make_qualle(True, nodes, nodes, "Teachers took part [0]. All schools responded [1].")
    q.config = {**CONFIG, "VERIFY_CITATIONS": True}
    q.document_retriever.unsupported_citations = lambda *args: {1}
    q.chat_manager = MemoryChatManager()
    ask(q, "Who participated?")
    chunks = q.chat_manager.messages[-1]["citations"]["chunks"]
    listed = ask(q, "Sources?")
    assert listed["metadata"]["references"][0]["snippet"] == nodes[0].text
    result, record = discuss(q, "Did all schools respond?", "A citation to the survey was flagged [1].")
    link = qualle.BeautifulSoup(result["message"], "html.parser").select_one("a.reference-link")
    tooltip = json.loads(link["data-reference"])
    assert record["sources"][0]["flagged"] and result["metadata"]["references"][0]["unverified"]
    assert "snippet" not in record["sources"][0]
    assert nodes[0].text not in str(record) and nodes[1].text not in str(record)
    assert not result["metadata"]["references"][0]["snippet"]
    assert listed["metadata"]["references"][0]["snippet"] == nodes[0].text
    assert tooltip["unverified"] and tooltip["text"] == ("" if restricted else nodes[1].text)
    if restricted:
        assert nodes[1].text not in str(result)
    assert not chunks["0"]["tooltip"]["unverified"]


@pytest.mark.parametrize("answer", [
    "A|B|C\n---|---|---\n1|2|3 [1]\n$2|x|$ [2]", "A|B|C\n---|---|---\n1|2|3 [1]\n$2|x|$ was the cutoff [2].",
    "| A | B |\n| --- | --- |\n| $p < 0.05$ [1] | $(n=10)$ [2] |", "| A | B |\n| --- | --- |\n| $10 [1] | $(X|Y)$ [2] |",
    "```x[2]``` [1].\n\nStudy | Result\n--- | ---\nA | B\nThe threshold was |r|>.3 [2].",
])
def test_source_list_includes_citations_beside_formulas_and_after_tables(answer):
    """The displayed answer separates tables from the text below, and the source list follows it."""
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "Study?", separate_tables(answer), {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    refs = ask(q, "Which sources did you use?")["metadata"]["references"]
    assert [ref["url"] for ref in refs] == [JOIN["url"], TEAMS["url"]]


@pytest.mark.parametrize("answer", [
    "| Study | Result |\n| --- | --- |\n| A | Enrollment [1] |\n| B | $E[X|Y]$ [2] |",
    "Study | Result\n--- | ---\nA | $2|x|$ [2]\nB | Enrollment [1]",
    "> Study | Result\n> --- | ---\n> A | $2|x|$ [2]\n> B | Enrollment [1]",
    "| Formula |\n| --- |\n| Enrollment [1] |\n| $E[X|Y]$ [2] |", "> | Formula |\n> | --- |\n> | Enrollment [1] |\n> | $E[X|Y]$ [2] |",
])
@pytest.mark.parametrize("separated", [True, False])
def test_replay_shows_the_sources_that_the_reader_saw(answer, separated):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    # Older answers were saved and shown without escaping the bars of a formula.
    q.chat_manager.add_turn("chat", "Study?", separate_tables(answer) if separated else answer, {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    refs = ask(q, "Which sources did you use?")["metadata"]["references"]
    assert {ref["url"] for ref in refs} == ({JOIN["url"], TEAMS["url"]} if separated else {JOIN["url"]})


@pytest.mark.parametrize("group", [
    "[1, 2]", "[2, 1]", "[1, 2, 3]", "[1, 2], [1]", "[1, 2] [4]", "according to [1, 2]", "from [1, 2]", "between [1, 2]",
    "within [1, 2]", "(sources: [1, 2])", "a wide range [1, 2]", "a wide range [2, 1]", "a wide range [1, 2, 3]", "the Likert scale [1, 2]",
])
def test_a_group_with_a_missing_source_is_not_an_interval(group):
    for question in ("Sources?", "Which study supported the result?"):
        q = make_qualle(True, [], [], "unused")
        q.chat_manager = MemoryChatManager()
        q.chat_manager.add_turn("chat", "How?", f"Intro [1]. Joint claim {group}.", {
            "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN}}})
        result = ask(q, question) if question == "Sources?" else discuss(q, question, "Should never be called.")[0]
        assert messages.message("sources_unavailable", question) in result["message"]
        assert "metadata" not in result


@pytest.mark.parametrize("value", ["Scores lie in [0, 1]", "95% CI [2, 5]", "on a [1, 7] scale", "ranged from [1, 5]", "Skala [1, 5] [1]",
                                   "95% CI: [2, 5]", "x = [2, 5]", "Reports [2024, 2025]"])
def test_an_interval_outside_the_saved_sources_does_not_block_the_list(value):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", f"Intro [1]. {value}.", {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN}}})
    assert [ref["url"] for ref in ask(q, "Sources?")["metadata"]["references"]] == [JOIN["url"]]


@pytest.mark.parametrize("answer", [
    "Both open data [1] and open code [2] are required.", "Data [1], code [3], and reports [2] reduce bias.",
    "Reproducibility requires both open data [1] and open code [2].", "Reproducibility requires open data [1] and open code [2].",
    "Reproducibility requires open data [1], open code [3], and reports [2].",
    "Preregistration [1] and replication [2] (when combined) strengthen credibility.",
    "Both open data [1] and open code [2], together, are required.",
    "Reproducibility requires both open data [1] and improved code [2].", "Open science requires preregistration [1] and increased transparency [2].",
    "The study evaluates preregistration [1] and reported outcomes [2].", "Trust requires data [1] and widely used software [2].",
    "Reproducibility requires open data [1], improved code [3], and open reports [2].", "Open data [1], and improved code [2] are required.",
    "Reproducibility requires both open data [1] and code that is documented [2].",
    # Statements of their own are also left out: words alone do not show reliably where one ends.
    "Students volunteered [1], teachers were recruited [2].", "Students volunteered [1], [2] Teachers were recruited.",
    "The prior was P(A | B) [1], whereas the posterior was P(B | A) [2].", "Volunteers enrolled [1]; interviews began [2].",
    "[1] Volunteers enrolled; [2] interviews began.", "Volunteers enrolled [1], whereas staff withdrew [2].",
    "According to Lee [1], volunteers enrolled; Tan [2] reported interviews.", "Preregistration reduces bias [1], but replication takes longer [2].",
    "Preregistration reduces bias [1] and replication is rare [2].", "Smith et al. found bias [1] and Jones et al. replicated it [2].",
    "Open data [1] and results not yet published [2] are required.", "Open data [1] and results as yet unpublished [2] are required.",
    "Registered reports [1] versus standard articles [2] differ in quality.", "Open data [1] and studies found online [2] are required.",
    "Open science requires open data [1] and studies described above [2].", "Open science requires data [1] and work by Smith et al. published last year [2].",
    "Open science requires data [1] and software used this way [2].",
])
def test_narrowing_does_not_give_one_source_a_shared_statement(answer):
    assert qualle.retained_claims(answer, {"1", "2", "3"}) == answer
    for n in "12":
        assert qualle.retained_claims(answer, {n}) == ""


def test_narrowing_keeps_separate_sentences_around_a_shared_one():
    answer = "Preregistration reduces bias [1]. It helps [1], but takes time [2]. Replication takes longer [2]."
    assert qualle.retained_claims(answer, {"1"}) == "Preregistration reduces bias [1]."
    assert qualle.retained_claims(answer, {"2"}) == "Replication takes longer [2]."
    assert qualle.retained_claims(answer, {"1", "2"}).split("\n\n") == [
        "Preregistration reduces bias [1].", "It helps [1], but takes time [2].", "Replication takes longer [2]."]


@pytest.mark.parametrize("snapshot", [["bad"], "bad", 3])
def test_a_damaged_snapshot_gives_a_notice(snapshot):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", "Claim [1].", {"outcome": "forrt", "citations": snapshot})
    assert messages.message("sources_unavailable", "Sources?") in ask(q, "Sources?")["message"]


@pytest.mark.parametrize("sentence", [
    "Open science requires {} [1] and {} [2].", "The review examines both {} [1] and {} [2].", "The project covers {} [1], and {} [2].",
    "Both {} [1] and {} [2] are required.", "{} [1] and {} [2] can reduce bias.",
])
@pytest.mark.parametrize("second", [
    "increased transparency", "widely used software", "code that is documented", "code, which is documented", "data (which are open)",
    "environments where code is tested", "studies published in journals", "studies replicated by others", "researchers trained in open science",
    "authors affiliated with FORRT", "work by Jones et al. published in 2020", "software provided by FORRT", "tools to be shared", "May",
])
def test_a_noun_phrase_is_not_a_statement_of_its_own(sentence, second):
    for first in ("open data", "improved code"):
        for n in "12":
            assert qualle.retained_claims(sentence.format(first, second), {n}) == ""


@pytest.mark.parametrize("cue", ["confidence intervals", "credible intervals", "the interval", "95% confidence intervals", "95% confidence interval",
                                 "95%-Konfidenzintervalle", "intervalles de confiance à 95%", "intervalles de confiance", "Ceux-ci et celles-ci", "Likert scales", "wide ranges", "Die Likert-Skala"])
def test_consecutive_sources_after_a_noun_for_a_range_are_not_its_ends(cue):
    assert qualle.source_markers(f"{cue} [1, 2].", {"1"}, 1)[1] == ["1", "2"]
    assert qualle.source_markers(f"{cue} [0, 1].", {"0"})[1] == ["0", "1"]


@pytest.mark.parametrize("cue", ["95% confidence intervals", "Konfidenzintervalle", "intervalles de confiance", "celles-ci", "celles-ci:",
                                 "Tests run in CI", "Continuous integration (CI)", "agreement of 95%"])
def test_sources_after_a_plural_or_a_lookalike_are_not_the_ends_of_an_interval(cue):
    assert qualle.source_markers(f"{cue} [1, 3].", {"1"}, 1)[1] == ["1", "3"]
    assert "［" not in qualle.protect_values(f"{cue} [1, 3].")


@pytest.mark.parametrize("cue", ["95% CI", "95% CrI", "95% HDI", "95% CI:", "a 95% CI of", "M = 4, CI", "d = 3 (CI", "IC 95%", "CI95", "the range is", "ranged from", "scale:", "x ="])
@pytest.mark.parametrize("ends", ["[1, 2]", "[1, 7]"])
def test_a_clear_cue_marks_the_ends_of_an_interval(cue, ends):
    assert qualle.source_markers(f"{cue} {ends}.", {"1"}, 1)[1] == []


@pytest.mark.parametrize("cue", ["95% confidence interval", "95% Konfidenzintervall", "95%-Konfidenzintervall"])
def test_a_percentage_marks_an_interval_unless_the_numbers_are_consecutive(cue):
    assert qualle.source_markers(f"{cue} [1, 7].", {"1"}, 1)[1] == []
    assert qualle.source_markers(f"{cue} [1, 2].", {"1"}, 1)[1] == ["1", "2"]


RANGES = [
    "the range is {}", "values ranged from {}", "the confidence interval is {}", "a 95% confidence interval of {}", "x ∈ {}", "the scale: {}",
    "a {} scale", "ratings on the {} Likert scale", "a 95% CI of {}", "ratings (range {})",
]


@pytest.mark.parametrize("value", RANGES + ["a 95% confidence interval {} [3]", "a confidence interval {} [3]", "ein 95%-Konfidenzintervall {} [3]"])
@pytest.mark.parametrize("ends", ["[0, 1]", "[1, 2]", "[1, 5]"])
def test_the_ends_of_a_range_are_not_sources_even_if_both_numbers_are_cited(value, ends):
    sentence = f"Study [3] reports {value.format(ends)}."
    shown = sentence.replace(ends, f"［{ends[1:-1]}］")
    for snapshot in ({"1", "2", "3"}, {"0", "1", "2", "3", "4", "5"}, {"3"}):
        prose, ids = qualle.source_markers(qualle.source_prose(f"Plan [1]. Design [2]. {sentence}"), snapshot, 1)
        assert prose.endswith(shown)
        assert set(ids) == {"1", "2", "3"}
        assert qualle.retained_claims(prose, {"3"}) == shown
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", "Plan [1]. Teams [2]. Study [3].", {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS, "3": STATS}}})
    result, record = discuss(q, "What did it find?", sentence)
    assert [ref["url"] for ref in result["metadata"]["references"]] == [STATS["url"]]


@pytest.mark.parametrize("text", [
    "We adapted the scale from [1, 2].", "The studies [1, 2] range from small to large.", "Both studies [1, 2] scale well.",
    "All pages discuss open research [1, 2] [3].", "A scale of [1, 2] was translated.",
    "Practices span a wide range [1, 2]\n\n[3] Teams differ.",
])
def test_two_sources_near_a_word_for_a_range_stay_sources(text):
    prose, ids = qualle.source_markers(qualle.source_prose(f"Plan [1]. Design [2]. {text}"), {"1", "2", "3"}, 1)
    assert "［" not in prose
    assert ids[2:4] == ["1", "2"]


@pytest.mark.parametrize("ends,is_range", [("[0, 1]", True), ("[1, 5]", True), ("[1, 2]", False)])
@pytest.mark.parametrize("cue", ["a scale from", "a scale of"])
def test_consecutive_numbers_after_a_scale_are_its_ends_only_from_zero(cue, ends, is_range):
    assert ("［" in qualle.protect_values(f"We used {cue} {ends}.")) == is_range


@pytest.mark.parametrize("gap", ["\n", "\u00a0", "\t", "\u202f", " \n "])
def test_a_line_break_or_special_space_in_a_pair_changes_nothing(gap):
    for text, expected in (("Plan [1]. Teams [2]. Results [1,{}2] [3].", ["1", "2", "3"]), ("Stats [3]. The range is [1,{}5].", ["3"]),
                           ("Stats [3]. Results [7,{}9].", None), ("Stats [3]. Results [1,{}2].", ["3", "1", "2"])):
        q = make_qualle(True, [], [], "unused")
        q.chat_manager = MemoryChatManager()
        q.chat_manager.add_turn("chat", "How?", text.format(gap), {
            "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS, "3": STATS}}})
        result = ask(q, "Sources?")
        if expected is None:
            assert messages.message("sources_unavailable", "Sources?") in result["message"]
        else:
            assert [ref["url"] for ref in result["metadata"]["references"]] == [{"1": JOIN, "2": TEAMS, "3": STATS}[n]["url"] for n in expected]
    q.chat_manager = MemoryChatManager([{"role": "assistant", "content": f"The range is [1,{gap}5]."}])
    assert messages.message("no_prior_citations", "Sources?") in ask(q, "Sources?")["message"]


def test_a_backslash_before_a_pair_does_not_stop_the_list():
    # The entity becomes a plain backslash in the rendered text. An escaped bracket is never a source.
    assert qualle.source_markers(qualle.source_prose("Plan [1]. Results &#92;[1, 2]."), {"1"}, 1)[1] == ["1", "1", "2"]
    assert qualle.source_markers(qualle.source_prose("Plan [1]. Results \\[1, 2]."), {"1"}, 1)[1] == ["1"]


@pytest.mark.parametrize("text", ["Word{} joiner", "Word{}[note]", "Use `{}[1]` in code", "See {}[link](https://example.org)", "See {}[1](https://example.org)"])
def test_a_word_joiner_in_the_text_is_not_the_mark_of_a_source(text):
    text = f"{text.format(SOURCE_MARK)} and formula $x[1]$ holds [2]."
    assert qualle.source_markers(qualle.source_prose(text), {"1", "2"}, 1)[1] == ["2"]


@pytest.mark.parametrize("cue", [
    "Un intervalle de confiance à 95% :", "Un intervalo de confianza del 95%:", "Un intervallo di confidenza al 95%:", "Ein 95%-Konfidenzintervall von",
    "Das Konfidenzintervall ist", "Un intervalle de confiance de", "L'intervalle de confiance est", "Eine Skala von",
])
def test_ranges_in_other_languages_are_not_sources(cue):
    assert qualle.source_markers(qualle.source_prose(f"Plan [1]. {cue} [1, 5]."), {"1"}, 1)[1] == ["1"]


@pytest.mark.parametrize("value", [
    "A 95%\u00a0CI [1, 5].", "The interval\u00a0[1, 5]\u00a0[3].", "The interval\n[1, 5] [3].", "Results [1, 5]\u00a0[1].", "x = [1,\n2,\n3].", "x = [1,\u00a02,\u00a03].",
    "A 95% highest density interval (HDI) [1, 5].", "A 95% bias-corrected bootstrap confidence interval [1, 5].", "Una scala da [1, 5].",
])
def test_special_spaces_and_longer_names_do_not_hide_an_interval(value):
    prose, ids = qualle.source_markers(qualle.source_prose(f"Stats [3]. {value}"), {"1", "2", "3"}, 1)
    assert "［1," in prose
    assert set(ids) <= {"1", "3"}


@pytest.mark.parametrize("text", [
    "Only 20% report a confidence interval [1, 3].", "80% of studies in this interval [1, 3].", "Bei 20% fehlt ein Konfidenzintervall [1, 3].",
    "About 90% report their confidence interval [1, 3].", "Seulement 20% mentionnent cet intervalle [1, 3].", "Solo el 20% reporta este intervalo [1, 3].",
    "The confidence interval shrank by 30% [1, 3].", "The confidence interval covers 95% [1, 3].", "Das Konfidenzintervall deckt 95% [1, 3].",
    "Adattato dalla scala da [1, 2].",
])
def test_a_percentage_of_something_else_does_not_turn_sources_into_an_interval(text):
    assert "［" not in qualle.source_markers(qualle.source_prose(text), {"1", "2", "3"}, 1)[0]


@pytest.mark.parametrize("text", [
    "About the 95% CI\n\n[1, 3] discuss this.", "- 95% CI\n- [1, 3] discuss this.", "Use a 95% confidence interval\n\n[1, 3] [2] agree.",
    "### Confidence interval:\n[1, 3] report this.", "### 95% CI\n[1, 3] report this.", "Agreement was 95%\n\nConfidence interval [1, 3].",
    "- Agreement was 95%\n- Bootstrap interval [1, 3].", "Papers on the range\n\n[1, 3] [2] agree.",
])
def test_words_in_another_block_do_not_turn_sources_into_an_interval(text):
    assert "［" not in qualle.source_markers(qualle.source_prose(f"Plan [1]. {text}" if text[0] not in "-#" else text), {"1", "2"}, 1)[0]
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", f"Plan [1].\n\n{text}", {"outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    assert messages.message("sources_unavailable", "Sources?") in ask(q, "Sources?")["message"]


@pytest.mark.parametrize("value", [
    "A 95% bias-corrected and accelerated bootstrap confidence interval [1, 5].", "A 95 percent bias-corrected and accelerated nonparametric bootstrap confidence interval [1, 5].", "A 95% nonparametric confidence interval [1, 5].", "A 100% confidence interval [1, 5].", "A 95 percent confidence interval [1, 5].", "Ein 95-prozentiges Konfidenzintervall [1, 5].",
    "Ein 95% Bootstrap-Konfidenzintervall [1, 5].", "Un intervalle de confiance (IC) à 95 % [1, 5].", "The confidence interval (95%) [1, 5].", "The 95%\nconfidence interval was\n[1, 5].",
])
def test_a_confidence_level_marks_an_interval(value):
    assert qualle.source_markers(qualle.source_prose(f"Plan [1]. {value}"), {"1"}, 1)[1] == ["1"]


@pytest.mark.parametrize("value", [
    "**95% CI**: [0, 1].", "**95% CI:** [1, 3].", "**Range:** [1, 5].", "The **95% CI** is [1, 3].", "The 95% CI is **[1, 3]**.", "*95% CI*: [1, 5].", "__Scale__: [1, 7].",
    "On a [1, 7] **Likert scale**.", "On a **[1, 7]** scale.", "**x =** [1, 2, 3].", "<b>95% CI:</b> [1, 3].", "- **95% CI**: [1, 3]", "The **interval** [1, 2] [3].",
])
def test_emphasis_does_not_hide_an_interval(value):
    prose, ids = qualle.source_markers(qualle.source_prose(f"Stats [3].\n\n{value}"), {"1", "2", "3"}, 1)
    assert "［" in prose and set(ids) == {"3"}


@pytest.mark.parametrize("text", ["**Sources:** [1, 3].", "**Wide range** [1, 3].", "### **95% CI**\n[1, 3] report this.", "###95% CI\n[1, 3] report this.", "**Only 20%** report an **interval** [1, 3]."])
def test_emphasis_does_not_turn_sources_into_an_interval(text):
    assert qualle.source_markers(qualle.source_prose(text), {"1", "2", "3"}, 1)[1] == ["1", "3"]


@pytest.mark.parametrize("text", [
    "The 95% CI was narrow in two studies [1, 3].", "Both report a 95% CI for the effect [1, 3].", "The 95% CI excludes zero [1, 3].", "Use the 95% CI, as recommended [1, 3].",
    "Good guides to the 95% CI are [1, 3].", "Report uncertainty (95% CI) [1, 3].", "Report a 95% CI (see sources: [1, 3]).", "They used a 5-point scale [1, 3].", "The 95% CI for the mean is explained in two papers: [1, 3].",
    "The 95% CI for d\nSources: [1, 3].", "Instead of a 95% CI, [1, 3] recommend credible intervals.", "| Metric | Meaning | Source |\n| --- | --- | --- |\n| 95% CI for d | Wide | See: [1, 3] |", "The effect was r = .30 [1, 3].",
])
def test_sources_after_a_statement_about_an_interval_stay_sources(text):
    assert qualle.source_markers(qualle.source_prose(text), {"1", "2", "3"}, 1)[1] == ["1", "3"]


@pytest.mark.parametrize("text", [
    "- Study A [1, 3]\n- Scale validation [2]", "### Study A [1, 3]\nConfidence interval width was small [2].", "Study A [1, 3] examined range restriction.",
    "Model A [1, 3] reports CI estimates.", "Forscher, die [1, 3] eine Skala entwickelten.", "Studien, die [1, 3] neue KI nutzen.", "Die Autoren geben an [1, 3]\n- Skala zur Messung [2]",
    "- **KI:** [1, 3] untersuchen Sprachmodelle.", "Studien zur KI von [1, 3] zeigen Chancen.", "- **CI:** [1, 3] recommend automated testing.",
    "- **Large-scale:** [1, 3] examine replications.", "Large-scale [1, 3] [2] projects.", "Overview\n========\n[1, 3] recommend it.", "Overview\n========\n[1, 2, 3] recommend it.",
    "- **95% CI:** [1, 3] recommend it.", "- **Scale:** [1, 3] developed measures.", "**Confidence interval:** [1, 3] explain it.", "We adapted the scale from [1, 3].",
    "We adapted a scale from [1, 3].", "Wir übernahmen eine Skala von [1, 3].", "The scale of [1, 3] measures trust.", "Country HDI [1, 3] matters.", "Reports on the HDI [1, 3] [2].", "Group A [1, 3] scale up their work.",
    "Vitamin A [1, 3] interval training.", "Use of the KI [1, 3] [2].", "Authors of the [1, 3] studies used a scale.", "**Range:** [1, 3] Smith",
])
def test_a_label_or_a_noun_alone_does_not_turn_sources_into_an_interval(text):
    assert "［1" not in qualle.source_markers(qualle.source_prose(text), {"1", "2", "3"}, 1)[0]


@pytest.mark.parametrize("text", [
    "On a [1, 7] scale.", "On a [1, 7] Likert scale.", "On a [1, 7] 7-point scale.", "On a [1, 7] 7-point Likert-type response scale.", "A [1, 7] response scale was used.", "Ratings. The [1, 7] scale was used.", "Auf einer [1, 7] Likert-Skala.",
    "Auf einer [1, 7]-Skala.", "In the [1, 5] range.", "95% CI: [1, 3].", "95% CI: [1, 3] for d.", "**Scale:** [1, 7].", "**Range:** [1, 5]\n- next", "The 95% CI is [1, 3].",
    "The CI was [1, 3].", "The HDI is [1, 3].", "95% HDI [1, 3].", "d = 0.4, CI [1, 3].", "d = 0.4 (95% CI: [1, 3]).", "We used a scale from [1, 7].", "a 7-point Likert scale from [1, 7].",
    "x = [1, 3].", "A response scale ranging from [1, 7].", "(range [1, 5])", "Eine Skala von [1, 7].", "On a\n[1, 7] scale.", "The mean was 3 (95% CI [1, 5]) overall.",
])
def test_a_range_directly_beside_its_cue_is_not_a_source(text):
    assert "［1" in qualle.source_markers(qualle.source_prose(text), {"1", "2", "3"}, 1)[0]


def test_a_number_in_escaped_emphasis_does_not_stop_the_context_limit():
    text = "word " * 1590 + r"Claim [\_1\_] extra tail that gets cut off " + "more " * 30 + "End [1]."
    prose = qualle.source_prose(text)
    assert qualle.bounded_answer(prose) == prose[:8000]


def test_an_interval_before_a_source_keeps_its_claim_after_a_special_space():
    for gap in (" ", "\u00a0", "\u2003", ",\u00a0"):
        assert "［1, 2］" in qualle.source_markers(f"A [1]. B [2]. The interval [1, 2]{gap}[3].", {"1", "2", "3"}, 1)[0]
    assert "［1, 2］" in qualle.source_markers("A [1]. B [2]. Values in [1, 2]\u2003[3].", {"1", "2", "3"}, 1)[0]


def test_deeply_nested_quotes_do_not_stall_the_search_for_code():
    # Two readings of each space doubled the time with every level.
    quoted = "> " * 300
    assert qualle.source_markers(qualle.source_prose(f"{quoted}Claim [1]."), {"1"}, 1)[1] == ["1"]
    assert [m[0] for m in code_spans(f">     x[1]\n\n{quoted}Claim [1].")] == [">     x[1]"]


def test_a_percentage_interval_can_name_its_abbreviation():
    assert qualle.source_markers("Plan [1]. A 95% confidence interval (CI) [1, 5].", {"1"}, 1)[1] == ["1"]
    assert qualle.source_markers("Plan [1]. Wir nutzten die Skala von [1, 2].", {"1", "2"}, 1)[1] == ["1", "1", "2"]


@pytest.mark.parametrize("cue", ["intervalle de confiance à 95 %", "intervalo de confianza del 95%", "intervallo di confidenza al 95%"])
def test_a_percentage_after_the_noun_marks_an_interval(cue):
    assert "［2, 5］" in qualle.protect_values(f"Un {cue} [2, 5].")
    assert "［" not in qualle.protect_values(f"Un {cue} [1, 2].")


@pytest.mark.parametrize("formula", ["$x[1]$", "$ x[1] $", "$x[1] $", "$|x[1]| < 2 $", "$-x[1] $"])
@pytest.mark.parametrize("before", ["Here", "Fee $500 (2024), with", "Costs in US$. Here"])
def test_an_index_in_a_formula_is_not_a_source(formula, before):
    assert qualle.source_markers(qualle.protect_values(f"{before} {formula} holds [2]."), {"1", "2"}, 1)[1] == ["2"]


@pytest.mark.parametrize("text", [
    "$0 < |x[1]| < ∞$ <1> (~$500) <2>.", "Bound $2|x[1]|$<1> - paid in US$ <2>.", "费用以US$，以$|x[1]| < 1$ <1>，以$500 <2>。",
    "Fee $500 <1> = total, set [1, 2], paid in $ <2>.", "| A | B |\n| --- | --- |\n| $|x[1]| $ <1>, in US$ | $500 <2> |",
])
def test_an_answer_with_marked_sources_needs_no_reading_of_its_dollars(text):
    saved = separate_tables(re.sub("<(.)>", rf"{SOURCE_MARK}[\1]", text))
    prose, ids = qualle.source_markers(qualle.source_prose(saved), {"1", "2"}, 1)
    assert ids == ["1", "2"]
    assert SOURCE_MARK not in prose
    assert SOURCE_MARK not in qualle.classifier_text({"content": saved})


def test_a_damaged_snapshot_does_not_stop_the_classifier():
    for snapshot in (["bad"], {"kind": "papers", "docs": ["bad"], "chunks": ["bad"]}, {"kind": "papers", "docs": {"a": {}}, "chunks": ["bad"]}):
        message = {"role": "assistant", "content": "Claim [0].", "citations": snapshot}
        assert qualle.classifier_text(message) == "Claim [0]."


@pytest.mark.parametrize("group", ["Practices span a wide range [1, 2].", "The Likert scale [1, 2] measures attitudes.",
                                   "A confidence interval [1, 2] shows precision."])
def test_sources_after_a_word_for_a_range_are_kept(group):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", group, {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN, "2": TEAMS}}})
    result, record = discuss(q, "What do they say?", group)
    assert group.replace(", ", "][") in record["answer"]
    assert len(result["metadata"]["references"]) == 2
    assert [ref["url"] for ref in ask(q, "Sources?")["metadata"]["references"]] == [JOIN["url"], TEAMS["url"]]


@pytest.mark.parametrize("answer", ["Rated on a [1, 7] scale.", "Scores lie in [0, 1].", "Reports [2024, 2025].", "A 95% CI [2, 5]."])
def test_values_in_brackets_do_not_make_an_answer_cited(answer):
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", answer, {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN}}})
    assert messages.message("no_prior_citations", "Sources?") in ask(q, "Sources?")["message"]


def test_a_discussion_cannot_add_an_uppercase_address():
    q = make_qualle(True, [], [], "unused")
    q.chat_manager = MemoryChatManager()
    q.chat_manager.add_turn("chat", "How?", "Enrollment [1].", {
        "outcome": "forrt", "citations": {"kind": "forrt", "pages": {"1": JOIN}}})
    result, _ = discuss(q, "Which page says that?", "See HTTP://EVIL.ORG [1].")
    assert "EVIL" not in result["message"]
