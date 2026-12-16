from types import SimpleNamespace

from llama_index.core.schema import NodeWithScore, TextNode

from just_os import qualle
import pytest

from just_os.hybrid import BM25, HybridRetriever, KeywordRetriever, reciprocal_rank_fusion, search_retriever, vector_cosine


# --- N2 (#20): at most MAX_CHUNKS_PER_DOC chunks of one paper


def chunk(doi):
    return SimpleNamespace(text="t", metadata={"doi": doi, "title": doi})


def retriever(max_per_doc, max_chunks=7):
    r = object.__new__(qualle.DocumentRetriever)
    r.config = qualle.DEFAULT_CONFIG.copy()
    r.n_context_items, r.max_per_doc = max_chunks, max_per_doc
    return r


def test_per_paper_cap_keeps_variety():
    nodes = [chunk("10.1234/a")] * 7 + [chunk("10.1234/b"), chunk("10.1234/c")]
    kept = retriever(2).limit_per_document(nodes)
    assert [n.metadata["doi"] for n in kept] == ["10.1234/a", "10.1234/a", "10.1234/b", "10.1234/c"]


def test_no_cap_by_default():
    nodes = [chunk("10.1234/a")] * 9
    assert len(retriever(0).limit_per_document(nodes)) == 7


def test_legacy_one_glossary_entry_per_answer():
    r = retriever(0)
    r.config = {"GLOSSARY_BY_CONCEPT": False}

    def entry(lang):
        return SimpleNamespace(text="t", metadata={"title": f"Preregistration (FORRT Glossary, {lang})",
                                                     "material_type": "FORRT Glossary"})
    en, de, tr = entry("English"), entry("German"), entry("Turkish")
    nodes = [en, chunk("10.1234/a"), de, chunk("10.1234/b"), tr]
    assert r.limit_per_document(nodes) == [en, nodes[1], nodes[3]]  # the best entry, then papers
    for e, lang in ((en, "english"), (de, "german"), (tr, "turkish")):
        e.metadata["language"] = lang
    turkish_first = [tr, chunk("10.1234/a"), en, de]

    def kept(query):
        (entry,) = [n for n in r.limit_per_document(turkish_first, query) if n in (en, de, tr)]
        return entry

    assert kept("What is HARKing?") is en  # too short to tell the language: English
    assert kept("Was ist HARKing und warum ist es ein Problem?") is de
    assert kept("Wat is HARKing precies?") is en  # no Dutch glossary: English


# --- N1 (#19): BM25 + vector search


def test_bm25_finds_exact_terms():
    bm25 = BM25(["preregistration of studies", "HARKing is hypothesizing after results", "open data"])
    assert bm25.top("what is HARKing", 3) == [1]
    assert bm25.top("nothing matches zzz", 3) == []


def test_reciprocal_rank_fusion_rewards_both_lists():
    assert reciprocal_rank_fusion(["a", "b", "c"], ["c", "d"])[0] == "c"


def test_hybrid_adds_keyword_hits_to_vector_hits():
    nodes = [TextNode(id_=f"n{i}", text=t) for i, t in enumerate(["open science", "CRediT taxonomy roles", "data sharing"])]

    class Vector:
        def retrieve(self, query):
            return [NodeWithScore(node=nodes[0], score=0.9)]

    hits = HybridRetriever(Vector(), nodes, top_k=5).retrieve("CRediT roles")
    ids = [h.node.node_id for h in hits]
    assert set(ids) == {"n0", "n1"}
    assert hits[ids.index("n0")].score == 0.9  # vector hit keeps its score
    assert hits[ids.index("n1")].score is None  # a keyword hit has no vector score


def test_keyword_retriever_returns_bm25_hits_best_first():
    nodes = [TextNode(id_=f"n{i}", text=t) for i, t in enumerate(["open data", "HARKing and HARKing", "HARKing once"])]
    hits = KeywordRetriever(nodes, top_k=5).retrieve("HARKing")
    assert [h.node.node_id for h in hits] == ["n1", "n2"]
    assert hits[0].score > hits[1].score > 0



def test_keyword_retriever_scores_the_documents_once_per_question():
    nodes = [TextNode(text=t) for t in ("HARKing is hypothesising after results are known", "open data", "HARKing")]
    retriever = KeywordRetriever(nodes, top_k=5)
    calls = []
    scores = retriever.bm25.scores
    retriever.bm25.scores = lambda query: calls.append(query) or scores(query)
    assert len(retriever.retrieve("HARKing")) == 2 and calls == ["HARKing"]

def test_search_mode_picks_the_retriever():
    vector = object()
    nodes = [TextNode(id_="n0", text="open data")]
    assert search_retriever("vector", vector, [], 5) is vector
    assert isinstance(search_retriever("bm25", vector, nodes, 5), KeywordRetriever)
    assert search_retriever("bm25", vector, nodes, 5).vector_retriever is vector  # for the cosine router
    assert isinstance(search_retriever("hybrid", vector, nodes, 5), HybridRetriever)
    with pytest.raises(ValueError, match="SEARCH_MODE"):
        search_retriever("vectors", vector, nodes, 5)


def test_vector_cosine_from_faiss_l2_distance():
    hits = [NodeWithScore(node=TextNode(text="a"), score=0.9), NodeWithScore(node=TextNode(text="b"), score=None),
            NodeWithScore(node=TextNode(text="c"), score=0.6)]
    assert vector_cosine(hits) == pytest.approx(0.7)  # best match: squared distance 0.6
    assert vector_cosine(hits[1:2]) is None  # keyword hits only


def test_documents_of_another_work_are_never_returned():
    r = retriever(0)
    r.excluded = {"10.1503/cjs.016712"}
    nodes = [chunk("10.1503/cjs.016712"), chunk("10.1234/a")]
    assert [n.metadata["doi"] for n in r.limit_per_document(nodes)] == ["10.1234/a"]


def test_found_glossary_term_is_swapped_to_the_question_language():
    def entry(title, lang, text="# t"):
        return TextNode(text=text, metadata={"title": f"{title} (FORRT Glossary, {lang.title()})",
                                             "material_type": "FORRT Glossary", "language": lang})
    en_part2, en = entry("Preprint", "english", "second chunk"), entry("Preprint", "english")
    de, harking_de = entry("Vorabdruck [Preprint]", "german"), entry("HARKing", "german")
    assert qualle.glossary_term(de.metadata["title"]) == "preprint"
    terms = qualle.glossary_entries({"a": en_part2, "b": en, "c": de, "d": harking_de})
    assert terms["preprint"]["english"] is en and terms["harking"] == {"german": harking_de}  # the definition chunk
    r = retriever(0)
    r.glossary_terms = terms
    found = NodeWithScore(node=de, score=0.6)  # only the German entry in the candidates
    kept = r.limit_per_document([chunk("10.1234/a"), found], "What are preprints, and should I post one?")
    assert kept[1].node is en and kept[1].score == 0.6 and kept[0].metadata["doi"] == "10.1234/a"  # same place
    assert r.limit_per_document([found], "Was ist ein Vorabdruck und warum ist er wichtig?")[0] is found
    only_de = NodeWithScore(node=harking_de, score=0.5)  # no English version: keep the one found
    assert r.limit_per_document([only_de], "What is HARKing and why is it a problem?")[0] is only_de


def test_legacy_papers_cited_by_the_glossary_entry_come_first():
    entry = SimpleNamespace(text="t", metadata={"title": "HARKing (FORRT Glossary, English)", "language": "english",
                                                "material_type": "FORRT Glossary",
                                                "reference_dois": "10.1207/s15327957pspr0203_4; 10.1037/gpr0000128"})
    a, kerr, nodoi, rubin = chunk("10.1234/a"), chunk("https://doi.org/10.1207/S15327957PSPR0203_4"), chunk(""), chunk("10.1037/gpr0000128")
    r = retriever(0, max_chunks=4)
    r.config = {"GLOSSARY_BY_CONCEPT": False}
    kept = r.limit_per_document([a, nodoi, entry, kerr, rubin])
    assert kept == [entry, kerr, rubin, a]  # the entry and the papers it cites, then search order
    assert retriever(0).limit_per_document([a, kerr]) == [a, kerr]  # no glossary entry: search order


def test_reference_list_chunks_are_skipped_but_short_glossary_and_cards_kept():
    prose = "Preregistration means writing down the hypotheses, design and analysis plan before the data exist, " * 3
    refs = "Nosek, B. A. (2018). The preregistration revolution. PNAS, 115(11), 2600-2606. " * 4
    text = lambda t, **m: SimpleNamespace(text=t, metadata={"doi": t[:9], **m})  # noqa: E731
    paper, reference_list = text(prose), text(refs)
    glossary = text("HARKing: hypothesising after the results are known.", title="HARKing", material_type="FORRT Glossary")
    card = text("Short card", material_type="FORRT abstract card: Reading")
    r = retriever(0)
    assert r.limit_per_document([reference_list, paper]) == [reference_list, paper]  # off by default
    r.skip_reference_chunks = True
    assert r.limit_per_document([reference_list, paper, glossary, card]) == [paper, glossary, card]
    assert qualle.is_reference_chunk(refs) and not qualle.is_reference_chunk(prose)


def test_glossary_selection_picks_concepts_before_editions_and_respects_the_total_cap(monkeypatch):
    def term(concept, language, title):
        return TextNode(text="# definition", metadata={"material_type": "FORRT Glossary", "title": title,
                        "en_title": concept, "language": language, "reference_dois": "10.1111/last"})

    de = term("Preprint", "german", "Vorabdruck [Preprint]")
    en = term("Preprint", "english", "Preprint")
    tr = term("Preprint", "turkish", "Ön baskı (Preprint)")
    other = [term(name, "english", name) for name in ("Replication", "Reproduction", "HARKing")]
    r = retriever(2, max_chunks=5)
    assert r.config["GLOSSARY_BY_CONCEPT"] and r.config["GLOSSARY_MAX_CONCEPTS"] == 3
    r.glossary_terms = qualle.glossary_entries(dict(enumerate([de, en, tr, *other])))
    first, last = chunk("10.1111/first"), chunk("10.1111/last")
    nodes = [NodeWithScore(node=tr, score=0.2), first, *other, de, last]
    for lang, edition in (("de", de), ("fr", en), ("tr", tr)):
        monkeypatch.setattr(qualle.msg, "confident_language", lambda q: lang)
        kept = r.limit_per_document(nodes, "question")
        assert kept[0].node is edition and kept[0].score == 0.2
        assert kept[1:] == [first, *other[:2], last]
    r.config["GLOSSARY_MAX_CONCEPTS"] = 1
    assert r.limit_per_document(nodes, "question")[1:] == [first, last]
    assert r.limit_per_document([first, last], "question") == [first, last]
    r.config["GLOSSARY_MAX_CONCEPTS"] = 0
    assert r.limit_per_document(nodes, "question") == [first, last]


def test_short_handbook_checklist_is_not_a_reference_list():
    r = retriever(2)
    r.skip_reference_chunks = True
    item = TextNode(text="Check your sample size.", metadata={"material_type": qualle.HANDBOOK_TYPE})
    assert r.limit_per_document([item]) == [item]


def test_cluster_boost_uses_the_same_glossary_limit_as_chat():
    from eval.cluster_boost import boost_limiter

    limiter = boost_limiter({**qualle.DEFAULT_CONFIG, "GLOSSARY_MAX_CONCEPTS": 1}, set())
    terms = [TextNode(text="# Definition", metadata={"material_type": qualle.GLOSSARY_TYPE, "title": title,
                      "language": "english"}) for title in ("Preprint", "Replication")]
    assert limiter.limit_per_document(terms) == terms[:1]
