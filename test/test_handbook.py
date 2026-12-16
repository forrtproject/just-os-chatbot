"""Offline Quarto -> Markdown -> input documents, including links used by the chat renderer."""

import pandas as pd
import pytest
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.schema import MetadataMode

from just_os.hybrid import KeywordRetriever
from just_os.references import document_key, paper_key, reference_url, metadata_passage_allowed, short_authors
from scripts import add_to_index, build_handbook

URL = build_handbook.ROOT + "planning.html"
HTML = """<main><header><h1>Planning</h1></header>
<nav>Menu</nav><p>Initial advice.</p>
<section id="first"><h2>Prerequisites</h2><p>Request access.</p>
<section id="nested"><h3>Getting data</h3><p>Contact the authors.<a class="footnote-ref" href="#fn1"><sup>1</sup></a></p></section></section>
<section id="next"><h2>Planning</h2><p>Set the stopping rule.</p></section>
<section class="footnotes" id="footnotes"><h2>Notes</h2>Omit me</section></main>"""


def test_chapter_export_has_stable_section_keys_and_citable_links(tmp_path):
    assert len(build_handbook.chapters()) == 12
    docs = build_handbook.sections(HTML, URL)
    assert len(docs) == 3
    assert "Contact the authors." in docs[1][1] and "Getting data" in docs[1][1]
    assert all("Omit me" not in text and "Menu" not in text for _, text, _ in docs)
    assert "Contact the authors." not in docs[0][1]
    out = tmp_path / "sections"
    build_handbook.export(docs, out)
    meta = pd.read_csv(out / "metadata.csv").set_index("doi_hash")
    passages = add_to_index.new_documents(out, meta, set())
    assert {reference_url(p.metadata) for p in passages} == {URL, URL + "#first", URL + "#next"}
    assert len({paper_key(p.metadata) for p in passages}) == 3
    assert all("#fn1" not in p.text for p in passages)
    assert short_authors(passages[0].metadata["creators"]) == "Röseler et al."
    assert str(passages[0].metadata["pub_year"]) == "2025"
    assert not any(metadata_passage_allowed(p.metadata) for p in passages)
    assert not add_to_index.new_documents(out, meta, {document_key(p.metadata) for p in passages})
    changed = build_handbook.sections(HTML.replace("Request access", "Ask first"), URL)
    assert changed[1][0] == docs[1][0]
    assert changed[1][2]["content_sha256"] != docs[1][2]["content_sha256"]
    with pytest.raises(FileExistsError):
        build_handbook.export(changed, out)


@pytest.mark.parametrize("bad", ["<html>Error</html>", HTML.replace('id="next"', 'id="first"'),
                                 HTML.replace('id="first"', ''), "<main><h1>Empty</h1></main>"])
def test_corrupt_chapter_stops_the_build(bad):
    with pytest.raises(ValueError):
        build_handbook.sections(bad, URL)


def test_import_requires_a_clean_base_and_a_separate_output(tmp_path):
    from types import SimpleNamespace

    metadata = pd.DataFrame([build_handbook.sections(HTML, URL)[0][2]])
    index = SimpleNamespace(docstore=SimpleNamespace(docs={}))
    add_to_index.check_handbook_base(index, metadata, tmp_path, tmp_path / "new")
    with pytest.raises(ValueError, match="new --output"):
        add_to_index.check_handbook_base(index, metadata, tmp_path, tmp_path)
    index.docstore.docs["old"] = SimpleNamespace(metadata={"link_to_resource": URL})
    with pytest.raises(ValueError, match="already present"):
        add_to_index.check_handbook_base(index, metadata, tmp_path, tmp_path / "new")


def test_embedding_includes_the_chapter_and_section_on_every_chunk(tmp_path):
    html = HTML.replace("Request access.", "Request the data from the authors.\n" * 80)
    out = tmp_path / "sections"
    build_handbook.export(build_handbook.sections(html, URL), out)
    metadata = pd.read_csv(out / "metadata.csv").set_index("doi_hash")
    docs = add_to_index.new_documents(out, metadata, set())
    # The fixture has one sentence per line. Keep this metadata test independent of NLTK and token downloads.
    splitter = SentenceSplitter(chunk_size=120, chunk_overlap=10, tokenizer=str.split,
                                chunking_tokenizer_fn=lambda text: text.splitlines(keepends=True))
    nodes = splitter.get_nodes_from_documents(docs)
    first = [n for n in nodes if n.metadata["link_to_resource"] == URL + "#first"]
    assert len(first) > 1
    hit, = KeywordRetriever(nodes, top_k=1).retrieve("Prerequisites")
    assert hit.node in first
    for node in first:
        text = node.get_content(metadata_mode=MetadataMode.EMBED)
        assert "Planning · Prerequisites" in text and node.text in text
        assert URL not in text and "content_sha256" not in text
        assert "Planning · Prerequisites" not in node.text  # chat already formats the title


def test_handbook_guard_matches_only_the_book_on_the_forrt_host():
    assert add_to_index.is_handbook_url("https://FORRT.org/replication-handbook#toc")
    assert add_to_index.is_handbook_url(URL + "#planning")
    assert not add_to_index.is_handbook_url("https://otherforrt.org/replication-handbook/")
    assert not add_to_index.is_handbook_url("https://forrt.org/replication-handbook-news/")
