"""just_os/reference_lookup.py: questions naming library paper(s) boost or isolate those papers."""

from types import SimpleNamespace

import numpy as np
import pytest

from just_os.reference_lookup import (
    comparison_groups,
    STOP, Paper, ReferenceLookup, authors, match, name_words, org_phrases, short_title, words,
)
from test_qualle import make_qualle, node


def paper(key, title, doi="", year="", creators=""):
    return Paper(key, title, doi, year, names=name_words(creators), authors=authors(creators),
                 title_words=words(title) - STOP, short_title=short_title(title), orgs=org_phrases(creators))


PAPERS = [
    paper("fpp", "False-Positive Psychology: Undisclosed Flexibility in Data Collection and Analysis Allows Presenting "
          "Anything as Significant", "10.1177/0956797611417632", "2011", "Joseph P. Simmons, Leif D. Nelson, Uri Simonsohn"),
    paper("fpc", "False-Positive Citations", "10.1177/1745691617698146", "2018",
          "Joseph P. Simmons, Leif D. Nelson, and Uri Simonsohn"),
    paper("rr", "Registered Reports: A Method to Increase the Credibility of Published Results", "10.1027/1864-9335/a000192",
          "2014", "Brian A. Nosek, Daniel Lakens"),
    paper("other", "Power failure: why small sample size undermines the reliability of neuroscience", "10.1038/nrn3475",
          "2013", "Katherine S. Button, John P. A. Ioannidis"),
]


def keys(question):
    found, why = match(question, PAPERS)
    return sorted(p.key for p in found), why


def test_a_doi_names_its_paper():
    assert keys("What does https://doi.org/10.1038/NRN3475 conclude?") == (["other"], "DOI")


def test_most_of_a_title_names_its_paper():
    assert keys("Summarise 'Registered reports: a method to increase credibility of published results'") == (["rr"], "title")
    assert keys("What is a registered report?") == ([], "")  # two title words are not the title
    assert keys("What did the false positive psychology paper find?") == (["fpp"], "title")  # the short title
    assert short_title("Open Science: a primer") == ""  # common words are no short title
    assert short_title("A manifesto for reproducible science") == "manifesto for reproducible science"
    generic = [paper("q", "Is it time to share qualitative research data?")]
    assert match("How do I ethically share and anonymize interview data for qualitative research?", generic) == ([], "")
    # Short (<6 word) generic titles require an explicit work cue so they cannot hijack topic or FORRT queries
    short_generic = [paper("qual", "Qualitative Open Science Practices")]
    assert match("Does FORRT have resources on open science practices for qualitative research?", short_generic) == ([], "")
    assert [p.key for p in match("What does the 'Qualitative Open Science Practices' paper say?", short_generic)[0]] == ["qual"]
    rr_survey = [paper("rs", "Registered report: Survey on attitudes and experiences")]
    assert match("What is a registered report?", rr_survey) == ([], "")  # a topic term, not a reference
    assert [p.key for p in match("What did the registered report survey paper find?", rr_survey)[0]] == ["rs"]


def test_two_authors_or_one_author_and_the_year_name_a_paper():
    # both papers of the team fit: the answer reads both, unless title words tell them apart
    assert keys("What did Simmons, Nelson and Simonsohn write?") == (["fpc", "fpp"], "authors")
    assert keys("What did Simmons, Nelson and Simonsohn say about false citations?") == (["fpc"], "authors")
    assert keys("What did Simmons et al. (2011) find?") == (["fpp"], "authors")
    assert keys("What did Simmons find?") == ([], "")  # one name alone is too vague
    assert keys("Is open data good for young researchers?") == ([], "")  # ordinary words are no names
    org = [paper("t", "A template", "", "2025", "Society for the Improvement of Psychological Science, Registration Team")]
    assert match("What is the registration fee for the 2025 conference on psychology?", org) == ([], "")


def test_parentheticals_roles_and_org_phrases():
    # Regression for d03: parenthetical '(company-authored research)' and role word 'author' must not match solo-authored queries
    dirty = [paper("ofac", "AI sanctions screening study", "", "",
                   "SanctionsKit (company-authored research); Nick, research author")]
    assert authors("SanctionsKit (company-authored research); Nick, research author") == ["sanctionskit", "nick"]
    assert match("In a solo-authored paper, can a single author hold all CRediT roles?", dirty) == ([], "")
    # Real surname 'Grant' stays searchable as an author
    grant = [paper("gr", "Originals", "", "2016", "Adam Grant")]
    assert [p.key for p in match("What did Grant 2016 argue?", grant)[0]] == ["gr"]
    # Specific corporate phrase 'open science collaboration' matches case-insensitively + year,
    # whereas generic 'collaboration' alone + year does not
    osc = [paper("osc", "Estimating the reproducibility of psychological science", "10.1126/science.aac4716", "2015",
                 "Open Science Collaboration")]
    assert [p.key for p in match("What did the open science collaboration 2015 find?", osc)[0]] == ["osc"]
    assert [p.key for p in match("What did the Open Science Collaboration (2015) find?", osc)[0]] == ["osc"]
    assert match("How did international collaboration work in 2015?", osc) == ([], "")


def test_comparative_multi_paper_author_year_matches_both_papers():
    catalog = [
        paper("nosek18", "The preregistration revolution", "", "2018", "Brian A. Nosek, Charles R. Ebersole"),
        paper("lakens19", "The value of preregistration for psychological science", "", "2019", "Daniel Lakens"),
        paper("ioan05", "Why most published research findings are false", "", "2005", "John P. A. Ioannidis"),
        paper("nosek15", "Promoting an open research culture", "", "2015", "Brian A. Nosek"),
        paper("coauth", "Power failure", "", "2013", "John P. A. Ioannidis, Brian A. Nosek"),
    ]
    hit, why = match("How does preregistration in Nosek 2018 compare with Lakens 2019?", catalog)
    assert (sorted(p.key for p in hit), why) == (["lakens19", "nosek18"], "authors")
    hit2, why2 = match("Compare Ioannidis 2005 and Nosek 2015", catalog)
    assert (sorted(p.key for p in hit2), why2) == (["ioan05", "nosek15"], "authors")
    # Quoted title in a comparative query does not shadow the second cited paper
    hit3, why3 = match("Compare 'Why most published research findings are false' (Ioannidis 2005) with Nosek 2015", catalog)
    assert (sorted(p.key for p in hit3), why3) == (["ioan05", "nosek15"], "authors")


def test_one_person_named_in_full_is_not_a_reference():
    assert authors("Simmons, J. P., Nelson, L. D., & Simonsohn, U.") == ["simmons", "nelson", "simonsohn"]
    assert authors("Joseph P. Simmons and Anna van der Berg; Open Science Collaboration") == ["simmons", "berg"]
    assert org_phrases("Joseph P. Simmons; Open Science Collaboration") == ["Open Science Collaboration"]
    people = [paper("f", "Increasing the transparency of systematic reviews", creators="Gilad Feldman, Jane Doe")]
    assert match("Who is Gilad Feldman and how does he teach open science?", people) == ([], "")
    assert [p.key for p in match("What did Feldman and Doe propose?", people)[0]] == ["f"]


def test_too_many_papers_is_no_match():
    many = [paper(f"p{i}", f"Paper {i}", creators="Anna Smith, Ben Jones") for i in range(11)]
    assert match("What did Smith and Jones show?", many) == ([], "")


class FakeFaiss:
    def __init__(self, vectors):
        self.vectors = vectors

    def reconstruct(self, row):
        return self.vectors[row]


def test_chunks_round_robin_across_matched_papers_and_closest_first():
    from llama_index.core.schema import TextNode

    titles = {"fpp": ["FPP 1", "FPP 2", "FPP 3"], "other": ["Other 1", "Other 2"]}
    nodes = {t: TextNode(id_=t, text=t, metadata={"title": t}) for ts in titles.values() for t in ts}
    docstore = SimpleNamespace(get_nodes=lambda ids: [nodes[i] for i in ids])  # chunks are read per matched question
    vectors = np.array([[1, 0], [0.6, 0.8], [0, 1], [0.1, 0.99], [0.5, 0.5]], dtype=np.float32)
    lookup = ReferenceLookup(PAPERS, titles, {"fpp": [0, 1, 2], "other": [3, 4]}, FakeFaiss(vectors),
                             SimpleNamespace(get_query_embedding=lambda q: [0.0, 1.0]), docstore)
    got = lookup.chunks("question", [PAPERS[0]], 7)
    assert [n.node.metadata["title"] for n in got] == ["FPP 3", "FPP 2", "FPP 1"]  # single paper: closest first
    assert round(1 - got[0].score / 2, 3) == 1.0
    # Multi-paper comparison: round-robin ensures both papers get top slots
    both = lookup.chunks("compare", [PAPERS[0], PAPERS[3]], 4)
    assert [n.node.metadata["title"] for n in both] == ["FPP 3", "Other 1", "FPP 2", "Other 2"]


def test_legacy_only_doi_skips_topic_check_and_boost_mode_merges_with_search():
    # DOI match skips router; default boost mode merges matched paper chunks ahead of normal search
    q = make_qualle(False, [node("Critic Paper", text="critic text")], [], "Summary [0] and criticism [1].")
    q.config = {**q.config, "EVIDENCE_ROUTING": False}
    q.route = lambda query, router=None: (_ for _ in ()).throw(AssertionError("no topic check after a DOI match"))
    q.start_forrt_in_papers = lambda query, intent: None
    q.forrt_in_papers_result = lambda job, timings: []
    q.document_retriever.n_context_items = 7
    q.references = SimpleNamespace(
        match=lambda *questions: ([PAPERS[0]], "DOI"),
        chunks=lambda query, found, n, **kw: [node("False-Positive Psychology", text="fpp text")],
    )
    final = list(q.get_response("Have criticisms of 10.1177/0956797611417632 been addressed?", "chat"))[-1]
    assert final["status"] == "complete"
    assert "False-Positive Psychology" in final["metadata"]["sources"]
    assert "Critic Paper" in final["metadata"]["sources"]  # critics stay visible in boost mode!


def test_exclusive_mode_reads_only_matched_paper_chunks():
    q = make_qualle(False, [], [], "They showed flexible analyses inflate false positives [0].")
    q.config = {**q.config, "REFERENCE_LOOKUP_MODE": "exclusive"}
    q.route = lambda query, router=None: "open_science"
    q.document_retriever.retrieve_and_rerank = lambda *a: (_ for _ in ()).throw(AssertionError("no search"))
    q.document_retriever.n_context_items = 7
    q.references = SimpleNamespace(match=lambda *questions: ([PAPERS[0]], "DOI"),
                                   chunks=lambda query, found, n, **kw: [node("False-Positive Psychology")])
    final = list(q.get_response("Summarize 10.1177/0956797611417632", "chat"))[-1]
    assert final["status"] == "complete" and "False-Positive Psychology" in final["metadata"]["sources"]


def test_title_and_author_matches_run_router_and_forrt_wins_over_paper_match():
    def ask(matched_by, intent, answer="Answer [0] and [1]."):
        q = make_qualle(False, [node("Ordinary search", text="ordinary")], [], answer)
        q.route = lambda query, router=None: intent
        q.start_forrt_in_papers = lambda query, intent: None
        q.forrt_in_papers_result = lambda job, timings: []
        q.document_retriever.n_context_items = 7
        q.references = SimpleNamespace(
            match=lambda *questions: ([PAPERS[0]], matched_by),
            chunks=lambda query, found, n, **kw: [node("False-Positive Psychology", text="fpp")],
        )
        return list(q.get_response("What did Simmons and Nelson show?", "chat"))[-1]

    assert "False-Positive Psychology" in ask("authors", "off_topic")["metadata"]["sources"]  # overruled
    assert "False-Positive Psychology" in ask("authors", "open_science")["metadata"]["sources"]
    assert "False-Positive Psychology" in ask("title", "open_science")["metadata"]["sources"]
    assert "Ordinary search" in ask("authors", "open_science")["metadata"]["sources"]  # boost mode keeps search too
    # When router sends a title/author hit to 'both' or 'forrt', paper match is dropped
    both_res = ask("title", "both", answer="Answer [0].")
    assert "Ordinary search" in both_res["metadata"]["sources"] and "False-Positive Psychology" not in both_res["metadata"]["sources"]
    q_forrt = make_qualle(False, [node("Ordinary search", text="ordinary")], [], "Answer [0].")
    q_forrt.route = lambda query, router=None: "forrt"
    q_forrt.forrt_pages = SimpleNamespace(
        answer=lambda *a, **k: {"text": "FORRT page [1].", "sources": [{"n": 1, "title": "FORRT", "url": "https://forrt.org/"}], "found": True}
    )
    q_forrt.references = SimpleNamespace(
        match=lambda *questions: ([PAPERS[0]], "title"),
        chunks=lambda *a: (_ for _ in ()).throw(AssertionError("paper chunks must not run on forrt route")),
    )
    forrt_res = list(q_forrt.get_response("Does FORRT have resources?", "chat"))[-1]
    assert forrt_res["outcome"] == "forrt"


def test_evidence_routing_keeps_title_and_author_matches_in_mixed_answers():
    def ask(matched_by, intent, answer="Answer [0] and [1]."):
        q = make_qualle(False, [node("Ordinary search", text="ordinary")], [], answer)
        q.route = lambda query, router=None: intent
        q.start_forrt_in_papers = lambda query, intent: None
        q.forrt_in_papers_result = lambda job, timings: []
        q.document_retriever.n_context_items = 7
        q.references = SimpleNamespace(
            match=lambda *questions: ([PAPERS[0]], matched_by),
            chunks=lambda query, found, n, **kw: [node("False-Positive Psychology", text="fpp")],
        )
        q.config = {**q.config, "EVIDENCE_ROUTING": True}
        return list(q.get_response("What did Simmons and Nelson show?", "chat"))[-1]

    assert ask("authors", "off_topic")["outcome"] == "off_topic"
    assert "False-Positive Psychology" in ask("authors", "open_science")["metadata"]["sources"]
    assert "False-Positive Psychology" in ask("title", "open_science")["metadata"]["sources"]
    assert "Ordinary search" in ask("authors", "open_science")["metadata"]["sources"]  # boost mode keeps search too
    # A mixed answer keeps a title match even when the website is unavailable.
    both_res = ask("title", "both")
    assert "Ordinary search" in both_res["metadata"]["sources"] and "False-Positive Psychology" in both_res["metadata"]["sources"]
    q_forrt = make_qualle(False, [node("Ordinary search", text="ordinary")], [], "Answer [0].")
    q_forrt.route = lambda query, router=None: "forrt"
    q_forrt.forrt_pages = SimpleNamespace(
        answer=lambda *a, **k: {"text": "FORRT page [1].", "sources": [{"n": 1, "title": "FORRT", "url": "https://forrt.org/"}], "found": True}
    )
    q_forrt.references = SimpleNamespace(
        match=lambda *questions: ([PAPERS[0]], "title"),
        chunks=lambda *a: (_ for _ in ()).throw(AssertionError("paper chunks must not run on forrt route")),
    )
    forrt_res = list(q_forrt.get_response("Does FORRT have resources?", "chat"))[-1]
    assert forrt_res["outcome"] == "forrt"


def test_boost_backfill_deduplicates_against_extras():
    dup = node("FPP chunk 2", text="shared chunk text")
    q = make_qualle(False, [dup, node("Other", text="other text")], [], "Answer [0][1][2].")
    q.config = {**q.config, "REFERENCE_LOOKUP_MODE": "boost", "REFERENCE_LOOKUP_SLOTS": 1}
    q.route = lambda query, router=None: "open_science"
    q.start_forrt_in_papers = lambda query, intent: None
    q.forrt_in_papers_result = lambda job, timings: []
    q.document_retriever.n_context_items = 4
    q.references = SimpleNamespace(
        match=lambda *questions: ([PAPERS[0]], "authors"),
        chunks=lambda query, found, n, **kw: [node("FPP chunk 1", text="chunk 1"), dup, node("FPP chunk 3", text="chunk 3")],
    )
    list(q.get_response("What did Simmons and Nelson show?", "chat"))
    prompt = q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert prompt.count("shared chunk text") == 1 and "chunk 3" in prompt


def test_boost_respects_max_chunks_when_primary_fills_cap():
    q = make_qualle(False, [node("Extra 1", text="extra 1"), node("Extra 2", text="extra 2")], [], "Answer [0].")
    q.config = {**q.config, "REFERENCE_LOOKUP_MODE": "boost", "REFERENCE_LOOKUP_SLOTS": 4}
    q.route = lambda query, router=None: "open_science"
    q.start_forrt_in_papers = lambda query, intent: None
    q.forrt_in_papers_result = lambda job, timings: []
    q.document_retriever.n_context_items = 4
    q.references = SimpleNamespace(
        match=lambda *questions: ([PAPERS[0]], "authors"),
        chunks=lambda query, found, n, **kw: [node(f"FPP {i}", text=f"fpp {i}") for i in range(4)],
    )
    list(q.get_response("What did Simmons and Nelson show?", "chat"))
    prompt = q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert "fpp 3" in prompt and "extra 1" not in prompt


def test_from_a_real_index_the_chunks_are_read_from_the_docstore_with_their_faiss_scores():
    """ReferenceLookup keeps node ids, not nodes: a matched paper's chunks come from the docstore, scored by FAISS."""
    import faiss
    from llama_index.core import StorageContext, VectorStoreIndex
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.schema import NodeRelationship, RelatedNodeInfo, TextNode
    from llama_index.vector_stores.faiss import FaissVectorStore

    embed = MockEmbedding(embed_dim=4)
    source = {NodeRelationship.SOURCE: RelatedNodeInfo(node_id="fpp")}  # one paper, three chunks
    meta = {"title": "False-Positive Psychology", "doi": "10.1177/0956797611417632", "creators": "Joseph P. Simmons"}
    nodes = [TextNode(id_=f"fpp{i}", text=f"FPP chunk {i}", metadata=meta, relationships=source) for i in range(3)]
    nodes.append(TextNode(id_="o", text="Other", metadata={"title": "Power failure", "doi": "10.1038/nrn3475"}))
    for kind in ("FORRT page", "FORRT document"):
        nodes.append(TextNode(text="News", metadata={"title": "FORRT events", "material_type": kind}))
    store = FaissVectorStore(faiss_index=faiss.IndexFlatL2(4))
    index = VectorStoreIndex(nodes, storage_context=StorageContext.from_defaults(vector_store=store), embed_model=embed)
    lookup = ReferenceLookup.from_index(index, embed)
    assert len(lookup.papers) == 2 and lookup._chunks["fpp"] == ["fpp0", "fpp1", "fpp2"]  # ids, not node objects
    found, why = match("What does 10.1177/0956797611417632 show?", lookup.papers)
    got = lookup.chunks("q", found, 7, query_vector=np.array([0.5, 0.5, 0.5, 0.5]))
    assert why == "DOI" and sorted(n.node.node_id for n in got) == ["fpp0", "fpp1", "fpp2"]
    assert {n.node.text for n in got} == {"FPP chunk 0", "FPP chunk 1", "FPP chunk 2"}
    assert all(abs(n.score) < 1e-5 for n in got)  # MockEmbedding: constant vectors, so cosine 1 → L2 distance 0


UTOPIA = [paper("u1", "Scientific Utopia: I. Opening Scientific Communication", "10.1080/u1", "2012", "Brian Nosek"),
          paper("u2", "Scientific Utopia: II. Restructuring Incentives and Practices", "10.1177/u2", "2012", "Brian Nosek")]
SHORT = [paper("cancer", "Reproducibility in Cancer Biology: The challenges of replication", year="2017"),
         paper("rr", "Registered Reports: A survey", year="2020"), paper("rr2", "Registered Reports: An example", year="2021")]
FULL = [paper("open", "An open investigation of the reproducibility in cancer biology research", year="2014"),
        paper("excess", "An Excess of Positive Results: Comparing the Standard Psychology Literature With Registered Reports",
              year="2021")]


@pytest.mark.parametrize("quotes", ['""', "“”", "‘’", ("", "")])
@pytest.mark.parametrize("target", UTOPIA + FULL, ids=lambda p: p.key)
def test_a_full_title_names_only_its_own_paper(target, quotes):
    question = f"What did the paper {quotes[0]}{target.title}{quotes[1]} find?"
    for papers in (UTOPIA + SHORT + FULL, (UTOPIA + SHORT + FULL)[::-1]):
        assert match(question, papers) == ([target], "title")
        assert not comparison_groups(question, papers)


def test_papers_of_a_series_can_be_compared():
    for one, two in (UTOPIA, UTOPIA[::-1]):  # in the order asked
        groups = comparison_groups(f'Compare "{one.title}" and "{two.title}"', UTOPIA)
        assert list(groups.values()) == [[one], [two]]
    # The words outside the full title still count, and a shared short title stays ambiguous.
    groups = comparison_groups(f'Compare "{FULL[1].title}" with the Registered Reports paper', SHORT + FULL)
    assert list(groups.values()) == [[FULL[1]], SHORT[1:]]


@pytest.mark.parametrize("title", ["EveryTool4U Helper: a tool", "Trial registration 10 years on"])
def test_numbers_inside_a_short_title_do_not_hide_it(title):
    assert [p.key for p in match(f"Summarise the paper {title.split(':')[0]}", [paper("n", title)])[0]] == ["n"]


@pytest.mark.parametrize("order", [1, -1])
def test_all_matched_records_of_a_work_supply_passages(order):
    from llama_index.core.schema import TextNode

    card = paper("card", "Estimating Replication in Economics", "10.1234/pub", "2020", "Ann Smith")
    full = paper("full", card.title, "10.1234/pub", "2020", "Ann Smith")
    other = paper("other", "Bayesian Evidence Synthesis", "10.1234/other", "2021", "Bo Baker")
    titles = {"card": ["card"], "full": ["full 1", "full 2"], "other": ["other 1", "other 2"]}
    nodes = {t: TextNode(id_=t, text=t) for ts in titles.values() for t in ts}
    lookup = ReferenceLookup([card, full, other][::order], titles, {"card": [0], "full": [1, 2], "other": [3, 4]},
                             FakeFaiss(np.array([[0, 1], [1, 0], [.6, .8], [.5, .5], [1, 0]], dtype=np.float32)),
                             SimpleNamespace(get_query_embedding=lambda q: [1.0, 0.0]),
                             SimpleNamespace(get_nodes=lambda ids: [nodes[i] for i in ids]))
    for question in ("Summarise 10.1234/pub", f'Summarise "{card.title}"'):
        found, _ = lookup.match(question)
        assert {n.node.node_id for n in lookup.chunks(question, found, 7)} == {"card", "full 1", "full 2"}
    found, _ = lookup.match("Compare Smith 2020 and Baker 2021")
    assert len(found) == 2
    got = [n.node.node_id for n in lookup.chunks("q", found, 4)]
    assert sorted(got) == ["full 1", "full 2", "other 1", "other 2"]  # each work gets the same share


CATALOG = UTOPIA + SHORT + FULL + [
    paper("effects", "Interpreting Effect Sizes: Toward a cumulative science", year="2014"),
    paper("sizes", "Effect Sizes: Why, When, and How to Use Them", year="2009"),
    paper("plans", "Pre-analysis Plans: A Stocktaking", year="2021"),
    paper("plans2", "Pre-Analysis Plans: An Early Stocktaking", year="2020"),
    paper("qa", "Registered Reports Q&A", year="2018"), paper("os", "Open Science", year="2019"),
    paper("nosek", "Promoting a culture of transparency in research", year="2015", creators="Brian Nosek"),
    paper("ioannidis", "Why most published findings are false", year="2005", creators="John Ioannidis")]


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("question,keys", [
    # A short title inside another, and one in two spellings
    ("What did the Interpreting Effect Sizes paper find?", None),
    ("What did the Pre-analysis Plans paper find?", {"plans", "plans2"}),
    # A title with a word missing
    ('What did "An open investigation of reproducibility in cancer biology research" find?', {"open"}),
    ('What did "An Excess of Positive Results: Comparing Standard Psychology Literature With Registered Reports" find?', {"excess"}),
    # A title as a topic
    ("How did an 'open science' ethos emerge in the historical development of institutions?", set()),
    ('What did Nosek (2015) say about "open science"?', {"nosek"}),
    ("What did Nosek (2015) say about registered reports?", None),
])
def test_questions_about_one_paper_or_topic_are_no_comparison(question, keys, order):
    assert not comparison_groups(question, CATALOG[::order])
    if keys is not None:
        assert {p.key for p in match(question, CATALOG[::order])[0]} == keys


@pytest.mark.parametrize("topic", ['on "open science"', "on registered reports", "on Registered Reports", "in terms of \"Effect Sizes\"",
                                   "with respect to Registered Reports",
                                   "on Registered Reports (RRs)", "on Registered Reports studies", "on Registered Reports by field",
                                   'in terms of "Effect Sizes" and "Registered Reports"'])
def test_a_topic_is_no_further_study_in_a_comparison(topic):
    groups = comparison_groups(f"Compare Nosek (2015) and Ioannidis (2005) {topic}", CATALOG)
    assert {k: [p.key for p in v] for k, v in groups.items()} == {"Nosek (2015)": ["nosek"], "Ioannidis (2005)": ["ioannidis"]}


def test_titles_with_short_words_and_dates_name_one_study():
    qa, rr = CATALOG[11], SHORT[1]
    assert list(comparison_groups(f'Compare "{qa.title}" and "{rr.title}"', CATALOG).values()) == [[qa], [rr]]
    groups = comparison_groups("Compare Nosek (2015) with the Registered Reports (2020) paper", CATALOG)
    assert list(groups) == ["Nosek (2015)", "Registered Reports (2020)"]
    assert groups["Registered Reports (2020)"] == [rr]


def test_a_doi_finds_the_copy_without_one():
    card, copy = paper("card", "Estimating Replication", "10.1234/pub", "2020"), paper("copy", "Estimating Replication", year="2020")
    found, why = match("Summarise 10.1234/pub", ReferenceLookup([copy, card], {}, {}, None, None, None).papers)
    assert ([p.key for p in found], why, set(found[0].records)) == (["card"], "DOI", {"card", "copy"})


@pytest.mark.parametrize("question,keys", [
    ("Summarise Nosek (2015) and Interpreting Effect Sizes: Toward a cumulative science", ["nosek", "effects"]),
    (f"{FULL[0].title} versus Nosek (2015)", ["nosek", "open"]),
    (f'Summarise "{FULL[0].title}." and {UTOPIA[0].title}', ["open", "u1"]),
])
def test_linked_titles_and_citations_are_compared_without_the_word_compare(question, keys):
    assert [[p.key for p in group] for group in comparison_groups(question, CATALOG).values()] == [[key] for key in keys]


@pytest.mark.parametrize("question", [
    "Compare Registered Reports and Pre-analysis Plans",
    "How do Effect Sizes differ from Registered Reports?",
    "How does Nosek (2015) compare Registered Reports to standard publishing?",
    f'What does "{FULL[0].title}" say in comparison with others about Effect Sizes?',
    "What are the differences between Registered Reports (RRs) and Pre-analysis Plans (PAPs)?",
    "What is the difference between open science and registered reports?",
    'What did Nosek (2015) say about "Registered Reports" and "Effect Sizes"?',
    "Compare developments since 2015, Registered Reports, and Effect Sizes",
    "Compare my top 3, Registered Reports and Effect Sizes",
    "How do researchers study Registered Reports and Effect Sizes?",
])
def test_capitalized_concepts_are_no_studies(question):
    assert not comparison_groups(question, CATALOG)


@pytest.mark.parametrize("question", [
    "Compare the Registered Reports and Effect Sizes papers",
    "Compare the Registered Reports paper with Effect Sizes (2009)",
    "Compare the Registered Reports paper, Effect Sizes and Nosek (2015)",
])
def test_cued_or_quoted_short_titles_are_studies(question):
    groups = comparison_groups(question, CATALOG)
    expected = {"rr", "rr2", "sizes"} | ({"nosek"} if "Nosek" in question else set())
    assert {p.key for group in groups.values() for p in group} == expected


def test_swapped_small_words_and_closing_years_belong_to_the_title():
    papers = CATALOG + [paper("years", "An analysis of the transparency of cohort studies between 2010 and 2015", year="2018")]
    groups = comparison_groups('Compare "An open investigation in reproducibility of cancer biology research" and Nosek (2015)', papers)
    assert sorted(p.key for group in groups.values() for p in group) == ["nosek", "open"]
    groups = comparison_groups('Compare "An analysis of transparency in cohort studies between 2010 and 2015" and Ioannidis (2005)', papers)
    assert sorted(p.key for group in groups.values() for p in group) == ["ioannidis", "years"]


def test_a_title_does_not_reach_across_vs():
    papers = [paper("one", "Transparent Reporting: A survey", year="2018"), paper("two", "Cohort Designs: A guide", year="2019"),
              paper("both", "Transparent reporting in cohort designs", year="2020")]
    groups = comparison_groups("Compare the paper Transparent Reporting vs Cohort Designs (2019)", papers)
    assert [[p.key for p in group] for group in groups.values()] == [["one"], ["two"]]
