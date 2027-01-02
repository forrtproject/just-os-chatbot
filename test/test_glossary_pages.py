"""A question about the FORRT glossary gets the entry it names, in the language it asks for (issue #101)."""

import faiss
import numpy as np
import pytest
from llama_index.core.schema import TextNode

from just_os.evidence import glossary_language, requested_definitions
from just_os.forrt_content import ForrtContent
from just_os.qualle import glossary_entries
from scripts.build_glossary import documents, page_urls
from test_forrt_pages import forrt_in_papers_qualle
from test_qualle import completion

INDEX = "https://forrt.org/glossary/"
EN = INDEX + "english/publication_bias_file_drawer_problem/"
ZH = INDEX + "chinese/%E5%8F%91%E8%A1%A8%E5%81%8F%E5%80%9A_%E6%96%87%E4%BB%B6%E6%8A%BD%E5%B1%89%E9%97%AE%E9%A2%98/"
OTHER = INDEX + "english/citation_bias/"
TERM = "Publication bias (File Drawer Problem)"
DIRECT = "Where is the FORRT Glossary entry for publication bias?"
MIXED = "What does research say about publication bias in psychology, and where is the FORRT Glossary entry for publication bias?"


def chat(tmp_path, route):
    """The builder's metadata and a real vector search that ranks the Chinese entry and another concept first."""
    q = forrt_in_papers_qualle(tmp_path, route)
    pages = q.forrt_pages
    pages.retrieve = lambda question, **kw: [{"rec": {"url": INDEX, "title": "Glossary"}, "score": 1}]
    pages.http.pages[INDEX] = "<main><p>Browse all entries here.</p></main>"
    data = [{"chinese": [{"title": f"发表偏倚（文件抽屉问题 [{TERM}]", "en_title": TERM, "definition": "中文"}]},
            {"english": [{"title": title, "en_title": title, "definition": title} for title in ("Citation bias", TERM)]}]
    content = pages.content = object.__new__(ForrtContent)
    content.nodes, content.pages, content.floor = [], {}, 0.5
    for _, body, meta, _own in documents(data, page_urls([EN, ZH, OTHER])):
        content.nodes.append(TextNode(text=body, metadata=meta))
        content.pages[meta["link_to_resource"]] = {"title": meta["title"], "markdown": body}
    content.faiss = faiss.IndexFlatL2(2)
    content.faiss.add(np.array([[1, 0], [0.96, 0.28], [0.8, 0.6]], dtype="float32"))
    pages.named_entries = q.named_glossary_entries
    q.glossary_concepts = q.document_retriever.glossary_terms = glossary_entries(dict(enumerate(content.nodes)))
    return q


def test_question_about_the_glossary_keeps_its_overview_page(tmp_path):
    q = chat(tmp_path, "forrt")
    pages = q.forrt_pages._prepare_pages("Is there a glossary of terms such as citation bias?")[2]
    assert [p["url"] for p in pages] == [OTHER, INDEX]


@pytest.mark.parametrize("separate,stored,stream", [(False, True, False), (True, True, True), (False, False, False)])
@pytest.mark.parametrize("route,question,expected,others", [
    ("forrt", DIRECT, EN, [ZH, OTHER]),
    ("both", MIXED, EN, [ZH, OTHER]),
    ("forrt", "Where is the Chinese FORRT Glossary entry for publication bias?", ZH, [EN, OTHER]),
    ("both", MIXED + " In Chinese, please.", ZH, [EN, OTHER]),
    ("forrt", "Where is the FORRT Glossary entry for citation bias?", OTHER, [EN, ZH]),
])
def test_named_entry_reaches_the_writer_and_the_sources(tmp_path, route, question, expected, others, separate, stored, stream):
    q = chat(tmp_path, route)
    if not stored:  # no FORRT content index, and forrt.org has no answer for the entry
        q.forrt_pages.content = None
    q.config["EVIDENCE_ROUTING"] = separate
    client = q.forrt_pages.client_manager if route == "forrt" else q.response_generator.client_manager
    prompts = []

    def write(**kwargs):
        prompts.append(kwargs["messages"][-1]["content"])
        return completion(content=f"Published studies differ [0]. See [the entry]({expected}) [1].")

    client.create_chat_completion = write
    final = list(q.get_response(question, "chat", stream=stream))[-1]
    assert expected in prompts[0] and not any(url in prompts[0] for url in others)
    assert expected in final["message"] and expected in final["metadata"]["sources"]
    if route == "both":
        assert "Title: Paper" in prompts[0] and "Paper" in final["metadata"]["sources"]


def test_several_named_entries_and_the_papers_share_a_mixed_answer(tmp_path):
    q = chat(tmp_path, "both")
    q.config.update(EVIDENCE_ROUTING=True, MIXED_CONTEXT_CHARS=3300)
    papers = [TextNode(text=f"{i} " + "x" * 1000, metadata={"title": f"Paper {i}"}) for i in range(3)]
    q.document_retriever.retrieve_and_rerank = lambda *a, **kw: (papers, papers)
    q.document_retriever.n_context_items = 3
    turn = {}
    list(q.get_response("What does research say about citation bias and publication bias, and are they in the glossary?",
                        "chat", evidence=turn))
    assert [n.metadata["link_to_resource"] for n in turn["page_sources"]][:2] == [OTHER, EN]
    assert [n.metadata["title"] for n in turn["nodes"] if n in papers] == ["Paper 0", "Paper 1"]


@pytest.mark.parametrize("question,typed,expected", [
    (DIRECT, DIRECT, [EN]),
    (DIRECT, "Und auf Chinesisch?", [ZH]),
    ("请问FORRT术语表中的发表偏倚条目在哪里？", "请问FORRT术语表中的发表偏倚条目在哪里？", [ZH]),
    ("What is citation bias, and where is the glossary entry for publication bias?", "", [OTHER, EN]),
    ("Where is the FORRT Glossary entry for quasar sparkle?", "", []),
    ("What does research say about publication bias?", "", []),
])
def test_entries_named(tmp_path, question, typed, expected):
    named = chat(tmp_path, "forrt").named_glossary_entries(question, typed or question)
    assert [e["url"] for e in named] == expected


def test_missing_edition_is_labelled(tmp_path):
    question = "Where is the German glossary entry for citation bias?"
    entry, = chat(tmp_path, "forrt").named_glossary_entries(question, question)
    assert entry["url"] == OTHER and entry["title"].endswith("there is no German entry")


@pytest.mark.parametrize("texts,expected", [
    (("Where is the glossary entry for preprint?",), "english"),
    (("Wo finde ich den Glossareintrag für Preprint?",), "german"),
    (("Which papers are in German, and where is the Chinese glossary entry for preprint?",), "chinese"),
    (("أين مدخل الإنتاج المشترك في مسرد FORRT؟",), "arabic"),  # contains the letters of "Turkish"
    (("Und Preprint?", "Wo finde ich den Glossareintrag für Preprint?"), "german"),
    (("In Turkish please", "Where is the German glossary entry for preprint?"), "turkish"),
    (("What does research say about Chinese students?",), "english"),  # no glossary: a topic, not an edition
])
def test_language(texts, expected):
    assert glossary_language(*texts) == expected


@pytest.mark.parametrize("question", ["NHST in the glossary", "null hypothesis significance tests in the glossary"])
def test_acronym_and_plural(question):
    term = "Null Hypothesis Significance Test (NHST)"
    entry = TextNode(text="", metadata={"title": f"{term} (FORRT Glossary, English)"})
    assert requested_definitions(question, {term.lower(): {"english": entry}}, "english", 3) == [entry]
