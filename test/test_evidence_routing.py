"""Default evidence policy. The page index, network and clients are local doubles."""

from types import SimpleNamespace

import numpy as np
import pytest
from llama_index.core.schema import TextNode

from just_os import decisions, evidence, questions
from just_os.qualle import GLOSSARY_TYPE
from test_forrt_pages import forrt_in_papers_qualle, make_pages
from test_qualle import completion, node
from test_query_embeddings import CountingEmbed, full_turn_qualle


def default_chat(tmp_path, route, answer="The study [0] and the team [1]."):
    q = forrt_in_papers_qualle(tmp_path, route, answer)
    q.config["EVIDENCE_ROUTING"] = True
    q.config["FORRT_IN_PAPERS"] = False
    return q


def respond(q, question, **kwargs):
    record = {}
    final = list(q.get_response(question, "chat", evidence=record, **kwargs))[-1]
    assert final["status"] == "complete"
    return final, record


def test_library_suggestions_never_enter_the_answer_or_citations(tmp_path):
    embed = CountingEmbed()
    q = full_turn_qualle(tmp_path, embed, "The finding [0].")
    q.config["EVIDENCE_ROUTING"] = True  # existing FORRT_IN_PAPERS remains on
    question = "How do research teams share data?"
    final, record = respond(q, question)
    assert embed.calls == {question: 1} and not q.forrt_pages.http.calls
    assert not record["page_sources"] and len(record["nodes"]) == 3
    assert "Team Credit" not in q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert final["outcome"] == "answered"
    meta = final["metadata"]
    assert meta["suggestions"] == [{"title": "Teams", "url": "https://forrt.org/about/teams/"}]
    assert "forrt.org" not in str(meta["references"]) + meta["sources"] + final["message"]
    assert "Teams" not in str(q.chat_manager.messages)
    cached, record = respond(q, question)
    assert record["cached"] and cached["metadata"] == meta


def test_suggestions_skip_cited_weak_duplicate_dated_and_external_pages(tmp_path):
    pages, _ = make_pages(tmp_path, [], [])
    def item(path, score=1, section="about"):
        return {"rec": {"title": "Resource", "url": "https://" + path, "section": section}, "score": score}
    pages.retrieve = lambda *a, **k: [
        item("evilforrt.org/"), item("forrt.org/post/", section="post"), item("forrt.org/low", 0.59),
        item("forrt.org/cited/"), item("forrt.org/a/"), item("forrt.org/a/#heading"),
        item("forrt.org/b"), item("forrt.org/c"),
    ]
    refs = [{"url": "https://forrt.org/cited#section"}]
    assert pages.suggestions("q", None, refs, 0.6) == []
    assert [r["url"] for r in pages.suggestions("q", [1, 0], refs, 0.6)] == [
        "https://forrt.org/a/", "https://forrt.org/b"]


@pytest.mark.parametrize("match", ["DOI", "title"])
def test_mixed_keeps_named_paper_and_checks_page_links(tmp_path, match):
    q = default_chat(tmp_path, "both", "See [this](https://forrt.org/invented/) [1] and the study [0].")
    q.config.update(REFERENCE_LOOKUP_MODE="exclusive", ROUTER="banded")
    named = node("Named study")
    q.references = SimpleNamespace(match=lambda *a: ([SimpleNamespace(title="Named study")], match),
                                   chunks=lambda *a, **kw: [named])
    final, record = respond(q, "What did the study find and how do I join a FORRT team?", stream=True)
    assert record["prediction"] == "both" and record["nodes"][0] is named
    assert final["outcome"] == "both" and len(record["page_sources"]) == 1
    assert len(q.forrt_pages.http.calls) == 1
    assert "invented" not in final["message"] and record["removed_links"]
    assert "invented" not in record["raw"] and "invented" in record["unchecked_draft"]
    assert "suggestions" not in final["metadata"]


def test_incomplete_mixed_answer_does_not_masquerade_as_both(tmp_path):
    q = default_chat(tmp_path, "both", "The study [0].")
    q.forrt_pages.extra_sources = lambda *a: []
    q.forrt_pages.links = lambda *a: pytest.fail("must not select again")
    final, record = respond(q, "What did the study find, and where can I check it?")
    assert record["prediction"] == "both" and record["route"] == "open_science"
    assert final["metadata"]["missing_evidence"] == ["FORRT website"] and final["outcome"] == "answered"
    assert "No FORRT website evidence" in q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert "forrt.org" not in final["metadata"]["sources"]


def test_mixed_page_only_or_neither(tmp_path):
    q = default_chat(tmp_path, "both", "The team [0].")
    q.document_retriever.retrieve_and_rerank = lambda *a: ([], [])
    final, record = respond(q, "Explain the idea and show me the teams")
    assert record["route"] == final["outcome"] == "forrt"
    assert final["metadata"]["missing_evidence"] == ["library"]
    q.forrt_pages = None
    final, record = respond(q, "Explain the idea and show me the teams")
    assert record["route"] == final["outcome"] == "no_sources"


def test_mixed_dated_answer_is_retried_once(tmp_path):
    q = default_chat(tmp_path, "both")
    client = q.response_generator.client_manager
    client.responses = [completion("Upcoming event on 1 October 2020 [1]."), completion("The event was held [1].")]
    final, _ = respond(q, "What is the event and what is replication?")
    assert len(client.calls) == 2 and "was held" in final["message"]


def test_no_website_backend_does_not_relabel_a_site_question_as_research(tmp_path):
    q = default_chat(tmp_path, "forrt")
    q.forrt_pages = None
    final, record = respond(q, "Where do I join FORRT?")
    assert final["outcome"] == "no_sources" and record["prediction"] == "forrt"
    assert not q.response_generator.client_manager.calls


@pytest.mark.parametrize("vector", [[0, 0], [float("nan"), 0]])
def test_broken_vector_goes_to_middle_router(tmp_path, vector):
    q = default_chat(tmp_path, "forrt")
    assert q.route("Where can I join?", "banded", query_vector=np.asarray(vector)) == "forrt"
    q.similarities = lambda query: (0.95, 0.1)
    assert q.route("How do I join FORRT?", "banded") == "forrt"


def entry(term, language="english"):
    return TextNode(text=f"# {term} definition in {language}",
                    metadata={"title": term, "material_type": GLOSSARY_TYPE, "language": language,
                              "link_to_resource": "https://forrt.org/glossary/" + term})


def test_glossary_definitions_available_even_if_semantic_search_misses(tmp_path):
    q = default_chat(tmp_path, "open_science", "They differ [0][1].")
    q.document_retriever.glossary_terms = {x: {"english": entry(x)} for x in ["report", "registered report", "harking"]}
    final, record = respond(q, "How does the FORRT glossary define HARKing and registered report?")
    assert [n.metadata["title"] for n in record["nodes"]] == ["harking", "registered report", "Paper"]
    assert not q.forrt_pages.http.calls and final["outcome"] == "answered"
    assert "harking definition" in q.response_generator.client_manager.calls[0]["messages"][-1]["content"]


def test_exact_names_support_translations_within_concept_only():
    terms = {"preprint": {"english": entry("Preprint"), "german": entry("Vorabdruck [Preprint]", "german")},
             "replication": {"english": entry("Replication")}}
    selected = evidence.requested_definitions("Was ist Vorabdruck und Replication?", terms, "german", 3)
    assert [n.metadata["language"] for n in selected] == ["german", "english"]
    assert not evidence.requested_definitions("Who can edit the glossary?", terms, "english", 3)
    assert not evidence.requested_definitions("What is prereplication?", terms, "english", 3)


def test_combined_budget_preserves_first_passage_from_each_source():
    library, pages = [node("a"), node("b")], [node("c"), node("d")]
    kept, web = evidence.mixed_context(library, pages, 30, lambda n: n.text)
    assert kept == library[:1] and web == pages[:1]


def test_labels_distinguish_navigation_and_content():
    bank = questions.by_id()
    assert bank["h01"]["route"] == "forrt"
    for key in ["g01", "g02", *(f"h{i:02d}" for i in range(2, 11))]:
        assert bank[key]["route"] == "open_science" and "answer_papers" in bank[key]["tests"]
    assert decisions.routes_for({"EVIDENCE_ROUTING": False}) == decisions.ROUTES
    assert "glossary" in decisions.routes_for({"EVIDENCE_ROUTING": True})["open_science"]


def test_definition_survives_site_prediction_but_navigation_stays_on_site(tmp_path):
    q = default_chat(tmp_path, "forrt", "The term [0].")
    q.document_retriever.glossary_terms = {"harking": {"english": entry("HARKing")}}
    q.forrt_pages = None
    final, record = respond(q, "How does the FORRT glossary define HARKing?")
    assert record["prediction"] == "forrt" and record["nodes"][0].metadata["title"] == "HARKing"
    assert final["outcome"] == "answered"
    final, record = respond(q, "Where is the HARKing entry in the FORRT glossary?")
    assert final["outcome"] == "no_sources" and "nodes" not in record
    final, record = respond(q, "Where can I find the definition of HARKing?")
    assert final["outcome"] == "no_sources" and "nodes" not in record


@pytest.mark.parametrize("question", ["What is HARKing?", "Was bedeutet HARKing?", "HARKing nedir?",
                                      "Wie definiert das FORRT-Glossar HARKing?", "What is HARKing in the FORRT glossary?",
                                      "ما هو HARKing؟", "How does the glossary define HARKing?"])
def test_definition_uses_library_without_a_live_page_even_after_website_prediction(tmp_path, question):
    q = default_chat(tmp_path, "forrt", "Definition [0].")
    q.document_retriever.glossary_terms = {"harking": {"english": entry("HARKing")}}
    final, record = respond(q, question)
    assert record["route"] == "open_science" and not q.forrt_pages.http.calls
    assert "missing_evidence" not in final["metadata"]
    assert record["nodes"][0].metadata["title"] == "HARKing"


def test_chinese_term_does_not_need_whitespace():
    definition = entry("预印本 [Preprint]", "chinese")
    terms = {"preprint": {"chinese": definition}}
    assert evidence.requested_definitions("什么是预印本？", terms, "chinese", 3) == [definition]
    assert evidence.requested_definitions("什么是Preprint？", terms, "chinese", 3) == [definition]


def test_forrt_as_publisher_is_not_a_requested_definition():
    terms = {name: {"english": entry(name)} for name in ("forrt", "harking")}
    for q in ("What is FORRT?", "What is new at FORRT?", "What are the FORRT clusters?"):
        assert evidence.requested_definitions(q, terms, "english", 3) == []
    matches = evidence.requested_definitions("How does FORRT define HARKing?", terms, "english", 3)
    assert matches == [terms["harking"]["english"]]


def test_forced_website_eval_cannot_switch_to_library_for_a_glossary_term(tmp_path):
    from eval.run import skip_classifier

    q = default_chat(tmp_path, "open_science")
    q.document_retriever.glossary_terms = {"harking": {"english": entry("HARKing")}}
    q.forrt_pages, _ = make_pages(tmp_path, ["See the teams page [1]."], [0.95, 0.1])
    skip_classifier(q, "forrt")
    final, record = respond(q, "How does the glossary define HARKing?")
    assert record["route"] == "forrt" and "nodes" not in record and record["forrt"]["sources"]


def test_newsletters_events_and_news_listings_are_never_suggested(tmp_path):
    pages, _ = make_pages(tmp_path, [], [])
    pages.config["FORRT_TOP_K"] = 1
    pages.listing_urls = [pages.records[1]["url"]]
    assert pages.suggestions("Recent workshops", [1, 0], [], 0.6)[0]["title"] == "Teams"
    for metadata in ({"section": "newsletters"}, {"section": "other", "page_kind": "event_or_news"}):
        pages.records[0].update(metadata)
        assert pages.suggestions("Recent workshops", [1, 0], [], 0.6) == []


def test_exact_and_semantic_definitions_share_slots_and_keep_paper_order(tmp_path):
    q = default_chat(tmp_path, "open_science", "See [0][1].")
    terms = {x: {"english": entry(x)} for x in ["registered report", "report", "preprint", "replication"]}
    q.document_retriever.glossary_terms = terms
    nodes = [entry("Report"), node("Study"), entry("Preprint"), entry("Replication"), node("Other")]
    q.document_retriever.retrieve_and_rerank = lambda *a: (nodes, [])
    question = "What is a registered report and report?"
    _, record = respond(q, question)
    assert [n.metadata["title"] for n in record["nodes"]] == ["registered report", "report", "Study", "Preprint", "Other"]
    q.config["GLOSSARY_BY_CONCEPT"] = False
    _, record = respond(q, question)
    assert [n.metadata["title"] for n in record["nodes"]] == ["registered report", "Study", "Other"]


def test_exclusive_paper_lookup_has_no_extra_glossary_slots(tmp_path):
    q = default_chat(tmp_path, "open_science", "The study [0].")
    q.config["REFERENCE_LOOKUP_MODE"] = "exclusive"
    q.document_retriever.glossary_terms = {"harking": {"english": entry("HARKing")}}
    paper = node("Paper")
    q.references = SimpleNamespace(match=lambda *a: ([SimpleNamespace(title="Paper")], "DOI"),
                                   chunks=lambda *a, **kw: [paper])
    _, record = respond(q, "How does the paper define HARKing?")
    assert record["nodes"] == [paper]


def test_no_check_does_not_require_both_sources(tmp_path):
    q = default_chat(tmp_path, "both", "The study [0].")
    q.forrt_pages = None
    final, record = respond(q, "What did the study show?", router="none")
    assert record["route"] == "open_science" and final["outcome"] == "answered"
    assert "missing_evidence" not in final["metadata"]
    assert "No FORRT website evidence" not in q.response_generator.client_manager.calls[0]["messages"][-1]["content"]


def test_mixed_retry_ignores_text_outside_answer_markers(tmp_path):
    q = default_chat(tmp_path, "both", "Upcoming event on 1 October 2020. [Response_Start]Study [0].[Response_End]")
    final, _ = respond(q, "What is the event and what is replication?")
    assert len(q.response_generator.client_manager.calls) == 1 and "Upcoming" not in final["message"]


def test_research_answers_keep_the_replication_atlas_but_no_other_live_page(tmp_path):
    q = default_chat(tmp_path, "open_science", "The replication failed [3].")
    q.forrt_pages.content = SimpleNamespace(atlas=[{}], pages={})
    q.forrt_pages.atlas_sources = lambda *a, **k: [
        {"title": "Atlas study", "url": "https://forrt.org/atlas/1/", "date": None, "text": "Not replicated."}]
    q.forrt_pages.extra_sources = lambda *a, **k: pytest.fail("no live pages for a research question")
    final, record = respond(q, "Has power posing been replicated?")
    assert [n.metadata["title"] for n in record["page_sources"]] == ["Atlas study"]
    assert final["outcome"] == "answered"


def test_stored_forrt_page_among_the_passages_is_website_evidence(tmp_path):
    q = default_chat(tmp_path, "both", "The team [0].")
    stored = node("Nexus")
    stored.metadata["material_type"] = "FORRT page"
    q.document_retriever.retrieve_and_rerank = lambda *a, **k: ([stored], [])
    q.forrt_pages.extra_sources = lambda *a: []
    final, record = respond(q, "What is replication and what does the FORRT nexus offer?")
    assert "missing_evidence" not in final["metadata"] and final["outcome"] == "both"
