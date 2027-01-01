"""Named glossary navigation through the website and papers + website routes."""

import logging

import faiss
import numpy as np
import pytest
from llama_index.core.schema import TextNode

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
    q = forrt_in_papers_qualle(tmp_path, route)
    pages = q.forrt_pages
    pages.retrieve = lambda question, **kw: [{"rec": {"url": INDEX, "title": "Glossary"}, "score": 1}]
    pages.http.pages[INDEX] = "<main><p>Browse all entries here.</p></main>"
    # Use the builder's metadata and actual FAISS search, with the observed two distractors ahead of English.
    data = [{"chinese": [{"title": f"发表偏倚（文件抽屉问题 [{TERM}]", "en_title": TERM, "definition": "中文"}]},
            {"english": [{"title": title, "en_title": title, "definition": title} for title in ("Citation bias", TERM)]}]
    content = pages.content = object.__new__(ForrtContent)
    content.nodes, content.pages, content.floor = [], {}, 0.5
    for _, body, meta, own in documents(data, page_urls([EN, ZH, OTHER])):
        assert own
        content.nodes.append(TextNode(text=body, metadata=meta))
        content.pages[meta["link_to_resource"]] = {"title": meta["title"], "markdown": body}
    content.faiss = faiss.IndexFlatL2(2)
    content.faiss.add(np.array([[1, 0], [0.96, 0.28], [0.8, 0.6]], dtype="float32"))
    q.document_retriever.glossary_terms = glossary_entries(dict(enumerate(content.nodes)))
    return q


@pytest.mark.parametrize("route,question", [("forrt", DIRECT), ("both", MIXED)])
def test_requested_entry_reaches_writer_and_sources(tmp_path, route, question):
    q = chat(tmp_path, route)
    pages = q.forrt_pages
    semantic = [p["url"] for p in pages.content.search([1, 0])]
    assert EN in pages.content.pages and semantic == [ZH, OTHER]
    client = pages.client_manager if route == "forrt" else q.response_generator.client_manager
    prompts = []

    def write(**kwargs):
        prompt = kwargs["messages"][-1]["content"]
        prompts.append(prompt)
        research = "The paper reports selective publication [0]. " if "Title: Paper" in prompt else ""
        url = EN if EN in prompt else INDEX
        return completion(content=f"{research}See [the entry]({url}) [1].")

    client.create_chat_completion = write
    turn = {}
    final = list(q.get_response(question, "chat", evidence=turn))[-1]
    selected = (turn["forrt"]["trace"]["selected"] if route == "forrt" else
                [n.metadata["link_to_resource"] for n in turn["page_sources"]])
    logging.info("%s: stored=%s semantic=%s selected=%s writer_has_entry=%s",
                 route, EN in pages.content.pages, semantic, selected, EN in prompts[0])
    assert selected[0] == EN and EN in prompts[0]
    assert ZH not in prompts[0] and OTHER not in prompts[0]
    assert EN in final["message"] and EN in final["metadata"]["sources"]
    if route == "both":
        assert "selective publication" in final["message"] and "Paper" in final["metadata"]["sources"]


@pytest.mark.parametrize("question,expected", [
    ("Where is the Chinese FORRT Glossary entry for publication bias?", ZH),
    ("Where is the FORRT Glossary entry for publication bias in Chinese?", ZH),
    ("请问在哪里可以找到FORRT术语表中的发表偏倚条目？", ZH),
    ("Where is the FORRT glossary entry for citation bias?", OTHER),
    ("What happens in Chinese studies, and where is the FORRT Glossary entry for publication bias?", EN),
    ("What is citation bias, and where is the FORRT Glossary entry for publication bias?", EN),
])
def test_concept_before_language_on_both_paths(tmp_path, question, expected):
    pages = chat(tmp_path, "both").forrt_pages
    direct = pages._prepare_pages(question)[2]
    mixed = pages.extra_sources(question, None)
    assert [p["url"] for p in direct] == [expected]
    assert [p["url"] for p in mixed] == [expected]
    assert expected in mixed[0]["text"]
    assert "fallback" not in mixed[0]["title"]


def test_missing_edition_and_missing_concept_are_distinct(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    fallback = pages.extra_sources("Where is the Chinese FORRT Glossary entry for citation bias?", None)
    assert fallback[0]["url"] == OTHER and "fallback" in fallback[0]["title"]
    missing = pages._prepare_pages("Where is the FORRT Glossary entry for publication bias in Spanish?")[2]
    assert missing[0]["url"] == EN and "no indexed Spanish entry" in missing[0]["title"]
    absent = "What is citation bias, and where is the FORRT glossary entry for quasar sparkle?"
    assert [p["url"] for p in pages._prepare_pages(absent)[2]] == [INDEX]
    assert [p["url"] for p in pages.extra_sources(absent, None)] == [INDEX]


@pytest.mark.parametrize("separate", [False, True])
def test_mixed_keeps_paper_and_only_the_requested_edition(tmp_path, separate):
    q = chat(tmp_path, "both")
    q.config["EVIDENCE_ROUTING"] = separate
    pages = q.forrt_pages
    pages.retrieve = lambda *a, **kw: []  # no live page candidate
    english = pages.content.nodes[-1]
    paper = TextNode(text="Research.", metadata={"title": "Paper", "link_to_resource": "https://x"})
    q.document_retriever.retrieve_and_rerank = lambda *a: ([english, paper], [])
    q.answer_cache = object()  # a semantic cache hit could return another edition
    record = {}
    final = list(q.get_response(MIXED[:-1] + " in Chinese?", "chat", evidence=record))[-1]
    assert final["outcome"] == "both"
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == ["https://x", ZH]


def test_ambiguous_short_title_and_language_index_are_not_entry_hits(tmp_path):
    content = chat(tmp_path, "forrt").forrt_pages.content
    for title, path in (("Model (statistical)", "model_statistical/"),
                        ("Model (computational)", "model_computational/"), ("Unlinked", "")):
        url = INDEX + "english/" + path
        content.pages[url] = {"title": title, "markdown": title}
        content.nodes.append(TextNode(text=title, metadata={"material_type": "FORRT Glossary", "title": title,
                                                           "language": "english", "link_to_resource": url}))
    assert content.glossary_entry("Where is the glossary entry for model?", "english") is None
    assert content.glossary_entry("Where is the glossary entry for unlinked?", "english") is None
    match = content.glossary_entry("Where is the glossary entry for Model (statistical)?", "english")
    assert match["url"].endswith("/model_statistical/")
