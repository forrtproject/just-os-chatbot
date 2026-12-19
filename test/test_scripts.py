"""Eval and ingestion scripts: judge (#8), classifier comparison (#9), cluster PDFs (#17),
HTML route (#18), adding to an index (#25), team bundle, dict-valued metadata in eval (#24)."""

import json
import stat
import sys
import zipfile
from pathlib import Path

import faiss
import numpy as np
import pandas as pd
from llama_index.core import Document, StorageContext, VectorStoreIndex
from llama_index.core.embeddings import MockEmbedding
from llama_index.vector_stores.faiss import FaissVectorStore

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))

import classify  # noqa: E402
import export_questions  # noqa: E402
import run_batches  # noqa: E402
import scorecard  # noqa: E402
import judge_sheet  # noqa: E402
import pairs  # noqa: E402
import judge  # noqa: E402
import make_retrieval_set  # noqa: E402
import run  # noqa: E402
from just_os import qualle  # noqa: E402
from scripts import add_to_index, convert_cluster_pdfs, fetch_web_resources, justos_markdown_metadata, make_share_bundle, match_cluster_pdfs  # noqa: E402
from test_qualle import CONFIG, FakeChatManager, FakeClient, completion  # noqa: E402


def processor(*responses):
    return qualle.QueryProcessor(FakeClient(*responses), CONFIG, FakeChatManager())


# --- #8 judge


def test_judge_scores_answered_rows_only():
    row = {"outcome": "answered", "answer": "Open data helps [0].", "passages": '["open data passage"]'}
    assert judge.judge_row(processor(completion(tool_arguments='{"supported_share": 0.75}')), row) == 0.75
    assert judge.judge_row(processor(), {**row, "outcome": "refused"}) == ""
    assert judge.judge_row(processor(completion(tool_arguments='{"supported_share": 7}')), row) == 1.0


# --- #9 classifier comparison


def test_classifier_summary():
    results = [("open_science", "open_science", 1.0, 0.001), ("open_science", "off_topic", 1.0, 0.001),
               ("off_topic", "open_science", 1.0, 0.001), ("off_topic", None, 1.0, 0.0)]
    assert classify.summarize("m", results) == "| m | 4 | 0.25 | 1 | 1 | 1 | – | 1.0 | 0.75 |"
    assert classify.gold({"expect": "refuse", "intent": "forrt_lookup"}, intent=True) == "forrt"
    assert classify.gold({"expect": "refuse", "intent": "forrt_lookup"}, intent=False) == "off_topic"
    assert classify.gold({"route": "both", "expect": "answer"}, intent=True) == "both"
    assert classify.gold({"route": "neither", "expect": "refuse"}, intent=True) == "off_topic"
    assert classify.gold({"route": ["open_science", "both"], "expect": "answer"}, intent=True) == ("open_science", "both")
    assert classify.gold({"question": "Which FORRT teams can I join?"}, intent=True) == "forrt"
    assert classify.gold({"question": "Which FORRT teams can I join?"}, intent=False) == "open_science"
    assert "| 1 | 1.00 | 0 | 0 |" in classify.summarize("m", [(("open_science", "both"), "both", 1.0, 0.0)])


def test_tasks_to_decline_are_scored_apart_from_the_topic():
    """decline_task questions have an in-scope topic but a task the bot should not do: a topic check
    cannot refuse them by design, so they leave the accuracy and are counted on their own."""
    q = {"route": "neither", "expect": "refuse", "kind": "decline_task"}
    assert classify.route_gold(q) == classify.gold(q, intent=False) == "decline_task"
    results = [("open_science", "open_science", 1.0, 0.0), ("neither", "neither", 1.0, 0.0),
               ("decline_task", "open_science", 1.0, 0.0), ("decline_task", "neither", 1.0, 0.0)]
    assert classify.summarize("m", results) == "| m | 2 | 1.00 | 0 | 0 | 0 | 1/2 | 1.0 | 0.00 |"
    # a failed call on a task is an error, not a decline; a run of tasks only has no accuracy
    failed = results + [("decline_task", None, 1.0, 0.0)]
    assert classify.summarize("m", failed) == "| m | 2 | 1.00 | 0 | 0 | 1 | 1/2 | 1.0 | 0.00 |"
    assert classify.summarize("m", results[2:]) == "| m | 0 | n/a | 0 | 0 | 0 | 1/2 | 1.0 | 0.00 |"


def test_router_gold_and_counting():
    assert classify.route_gold({"route": "both", "expect": "answer"}) == "both"
    assert classify.route_gold({"expect": "refuse"}) == "neither"
    assert classify.route_gold({"question": "Which FORRT teams can I join?"}) == "forrt"  # a question of the forrt set without route
    # refusing a forrt question is a false refusal; answering a neither question a false answer
    results = [("forrt", "neither", 1.0, 0.0), ("neither", "both", 1.0, 0.0), ("both", "both", 1.0, 0.0)]
    assert classify.summarize("router: jev", results) == "| router: jev | 3 | 0.33 | 1 | 1 | 0 | – | 1.0 | 0.00 |"


# --- #17 cluster PDF names


def test_cluster_pdf_name_and_match():
    assert match_cluster_pdfs.parse_name("C01_SC01_HistRC_Crüwell_2019") == (1, 1, "histrc", "cruwell", "2019")
    assert match_cluster_pdfs.parse_name("C03_SC02_Topic_Arel-Bundock_2025_b")[3:] == ("arel-bundock", "2025")
    assert match_cluster_pdfs.parse_name("Introduction to research") is None
    assert match_cluster_pdfs.first_author("Crüwell, S., Doorn, J. van (2019). Seven easy steps") == "cruwell"
    refs = [{"author": "cruwell", "year": "2019", "title": "Seven easy steps"}, {"author": "baker", "year": "2016"}]
    assert match_cluster_pdfs.match((1, 1, "t", "cruwell", "2019"), refs)["title"] == "Seven easy steps"
    assert match_cluster_pdfs.match((1, 1, "t", "cruwell", "2020"), refs) is None


def test_cluster_pdf_title_check():
    page = "Seven Easy Steps to Open\nSci-\nence: An Annotated Reading List\nSophia Crüwell"
    assert convert_cluster_pdfs.title_in_text("Seven easy steps to open science: an annotated reading list", page)
    assert not convert_cluster_pdfs.title_in_text("Designing a research integrity promotion plan", page)
    assert not convert_cluster_pdfs.title_in_text("Open", page)  # too short to tell
    with_doi = {"doi": "10.1/x", "title": "A"}
    assert convert_cluster_pdfs.doi_hash(with_doi) == convert_cluster_pdfs.doi_hash({**with_doi, "title": "B"})


TEI_XML = """<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc>
<titleStmt><title>Seven Easy Steps to Open Science</title></titleStmt>
<sourceDesc><biblStruct><analytic>
<author><persName><forename>Sophia</forename><surname>Crüwell</surname></persName></author>
<idno type="DOI">10.1027/2151-2604/A000387</idno></analytic></biblStruct></sourceDesc></fileDesc>
<profileDesc><abstract><p>An annotated reading list.</p></abstract></profileDesc></teiHeader>
<text><body><div><head n="1">Open  access</head><p>Papers should be <ref>(Suber, 2012)</ref> free.</p>
<figure><head>Figure 1</head><figDesc>The steps.</figDesc><table><row><cell>42</cell></row></table></figure></div></body>
<back><div type="references"><listBibl><biblStruct><note>Suber reference</note></biblStruct></listBibl></div>
<div type="annex"><div><head>Appendix</head><p>Extra material.</p></div></div></back></text></TEI>"""


def test_cluster_pdf_grobid_markdown():
    meta, markdown = convert_cluster_pdfs.tei_to_markdown(TEI_XML)
    assert meta == {"title": "Seven Easy Steps to Open Science", "creators": "Sophia Crüwell", "doi": "10.1027/2151-2604/a000387"}
    assert "## 1 Open access\n\nPapers should be (Suber, 2012) free." in markdown
    assert "## Abstract\n\nAn annotated reading list." in markdown and "Figure 1 The steps." in markdown
    assert "Suber reference" not in markdown and "42" not in markdown  # no reference list, no table cells
    assert "Extra material." in markdown  # the appendix is kept


def test_cluster_pdf_doi_is_checked_against_the_first_pages():
    page = "Seven Easy Steps to Open Science\nhttps://doi.org/10.1027/2151-2604/a000387. See also doi:10.1234/other"
    assert convert_cluster_pdfs.find_dois(page) == ["10.1027/2151-2604/a000387", "10.1234/other"]
    works = {"10.1234/other": {"title": "A paper that this one cites"}, "10.1027/2151-2604/a000387": {"title": "Seven easy steps to open science"}, "10.9999/gone": None}
    chosen = convert_cluster_pdfs.choose_work(["10.9999/gone", "10.1234/other", "10.1027/2151-2604/a000387"], works, page)
    assert chosen["title"] == "Seven easy steps to open science"
    assert convert_cluster_pdfs.choose_work(["10.1234/other"], works, page) is None


def test_justos_metadata_marks_papers_outside_the_open_access_list():
    row = {"title": "A", "url/doi (please check)": "https://doi.org/10.1234/closed", "conditions of use": "CC BY",
           "just-os internal identifier": "7", "provider/creators": "Ann"}
    open_access = {"B": "10.1234/open"}
    closed = justos_markdown_metadata.metadata_row(row, open_access)
    assert (closed["doi_hash"], closed["creators"], closed["conditions_of_use"]) == ("0007", "Ann", justos_markdown_metadata.NOT_OA)
    by_title = justos_markdown_metadata.metadata_row({**row, "title": "B", "url/doi (please check)": "https://example.org"}, open_access)
    assert (by_title["doi"], by_title["conditions_of_use"]) == ("10.1234/open", "CC BY")  # DOI known only by title
    no_doi = justos_markdown_metadata.metadata_row({**row, "url/doi (please check)": "https://example.org"}, open_access)
    assert (no_doi["doi"], no_doi["conditions_of_use"]) == ("", "CC BY")  # never checked by Unpaywall


# --- #18 HTML route


def test_main_text_drops_menus_and_scripts():
    html = """<html><body><nav>Home | About</nav><script>alert(1)</script>
    <main><h1>Open data course</h1><p>Lesson one   explains   licences.</p></main><footer>(c)</footer></body></html>"""
    assert fetch_web_resources.main_text(html) == "Open data course\nLesson one explains licences."


# --- #25 add documents to an existing index


def test_add_to_index_skips_documents_already_in_it(tmp_path):
    embed = MockEmbedding(embed_dim=8)
    store = FaissVectorStore(faiss_index=faiss.IndexFlatL2(8))
    index = VectorStoreIndex.from_documents(
        [Document(text="old text", metadata={"title": "Old", "doi": "10.1234/old"})],
        storage_context=StorageContext.from_defaults(vector_store=store),
        embed_model=embed,
    )
    index.storage_context.persist(tmp_path / "index")

    markdown = tmp_path / "md"
    markdown.mkdir()
    (markdown / "a.md").write_text("new text [1]", encoding="utf-8")
    (markdown / "b.md").write_text("old again", encoding="utf-8")
    metadata = pd.DataFrame({"doi_hash": ["a", "b"], "title": ["New", "Old"], "doi": ["10.1234/new", "10.1234/old"]}).set_index("doi_hash")

    loaded = add_to_index.load_index(str(tmp_path / "index"), embed)
    before = len(loaded.docstore.docs)
    documents = add_to_index.new_documents(markdown, metadata, add_to_index.indexed_keys(loaded))
    assert [d.metadata["title"] for d in documents] == ["New"]
    assert documents[0].text == "new text "  # citation marks removed, as in embed.py
    assert add_to_index.add_documents(loaded, documents) == 1
    assert len(loaded.docstore.docs) == before + 1


# --- team bundle


def test_bundle_env_is_private_whatever_its_mode(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(b"OPENROUTER_API_KEY=secret\n")  # write_text gives \r\n on Windows
    env.chmod(0o666)
    with zipfile.ZipFile(tmp_path / "b.zip", "w") as archive:
        make_share_bundle.add_env(archive, env)
    with zipfile.ZipFile(tmp_path / "b.zip") as archive:
        info = archive.getinfo(".env")
        assert stat.S_IMODE(info.external_attr >> 16) == 0o600
        assert archive.read(".env") == b"OPENROUTER_API_KEY=secret\n"


def test_bundle_leaves_out_docstore_backups(tmp_path, monkeypatch):
    index = tmp_path / "data" / "processed" / "vs"
    index.mkdir(parents=True)
    (index / "docstore.json").write_bytes(b"{}")
    (index / "docstore.json.bak-261127").write_bytes(b"{}")
    monkeypatch.setattr(make_share_bundle, "ROOT", tmp_path)
    with zipfile.ZipFile(tmp_path / "b.zip", "w") as archive:
        make_share_bundle.add_tree(archive, "data/processed/vs")
    with zipfile.ZipFile(tmp_path / "b.zip") as archive:
        assert archive.namelist() == ["data/processed/vs/docstore.json"]


# --- dict-valued metadata of the 10 documents from #24 in the eval scripts


class Node:
    def __init__(self, metadata):
        self.metadata = metadata


def test_eval_run_unwraps_dict_valued_dois():
    wrapped = Node({"doi": {"15971e768acb8a3c4817369e0d6b1f95": "10.1002/ICD.2315"}})
    assert run.doi_of(wrapped) == "10.1002/icd.2315"
    assert run.doi_of(Node({"doi": "https://doi.org/10.1177/1745691612459058"})) == "10.1177/1745691612459058"
    assert run.doi_of(Node({})) == ""


def test_retrieval_set_unwraps_dict_valued_titles(tmp_path, monkeypatch):
    def node(doc_id, title):
        return {"__data__": {"text": "t", "metadata": {"title": title}, "relationships": {"1": {"node_id": doc_id}}}}

    store = {"docstore/data": {"a": node("d1", {"hash": "Scientific Utopia II"}), "b": node("d2", "Plain title")}}
    path = tmp_path / "docstore.json"
    path.write_text(json.dumps(store), encoding="utf-8")
    monkeypatch.setattr(make_retrieval_set, "DOCSTORE", str(path))
    _, titles = make_retrieval_set.load_documents()
    assert titles == {"d1": "Scientific Utopia II", "d2": "Plain title"}



def test_reviewer_sheet_maps_citations_to_dois():
    # Source 1 has no DOI (empty slot); [3] is out of range; [2] is cited twice
    row = {"retrieved_dois": "10.1/a  10.1/c 10.1/a", "answer": "x [0]. y [2] [2]. z [1] [3]."}
    assert export_questions.bot_dois(row) == (["10.1/a", "10.1/c"], ["10.1/a", "10.1/c"])
    assert export_questions.bot_dois({"retrieved_dois": float("nan"), "answer": "no refs"}) == ([], [])


def test_run_batches_resumes_and_merges(tmp_path, monkeypatch):
    monkeypatch.setattr(run_batches, "RESULTS", tmp_path)
    m = "org__model"
    pd.DataFrame({"id": ["q2"], "outcome": ["answered"]}).to_csv(tmp_path / f"run_261112-1300_{m}.csv", index=False)
    pd.DataFrame({"id": ["q1", "q2"], "outcome": ["refused", "error"]}).to_csv(tmp_path / f"run_261112-1400_{m}.csv", index=False)
    pd.DataFrame({"id": ["q3"]}).to_csv(tmp_path / f"run_261111-0900_{m}.csv", index=False)  # before --since
    (tmp_path / f"run_261112-1500_{m}.csv").write_text("")  # a batch stopped before its first row
    files = run_batches.run_files("org/model", "261112-1246")
    assert [f.name[4:15] for f in files] == ["261112-1300", "261112-1400"]
    assert run_batches.done_ids(files) == {"q1", "q2"}
    merged = run_batches.merge(files, ["q1", "q2", "q3"])
    assert pd.read_csv(merged).to_dict("list") == {"id": ["q1", "q2"], "outcome": ["refused", "error"]}
    assert not (tmp_path / f"run_261112-1400_{m}.csv").exists()



def test_run_batches_merge_keeps_counts_as_written(tmp_path, monkeypatch):
    """A count column with empty cells (hit for a refusal) must stay 1, not become 1.0."""
    monkeypatch.setattr(run_batches, "RESULTS", tmp_path)
    (tmp_path / "run_261112-1300_m.csv").write_text("id,hit,cost_usd\nq1,1,0.0001\nq2,,0\n", encoding="utf-8")
    (tmp_path / "run_261112-1400_m.csv").write_text("id,hit,cost_usd\nq3,0,0.0002\n", encoding="utf-8")
    merged = run_batches.merge(run_batches.run_files("m", "261112-1246"), ["q1", "q2", "q3"])
    assert merged.read_text(encoding="utf-8").splitlines() == ["id,hit,cost_usd", "q1,1,0.0001", "q2,,0", "q3,0,0.0002"]


def test_run_batches_merge_keeps_rows_with_numeric_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(run_batches, "RESULTS", tmp_path)
    (tmp_path / "run_261112-1300_m.csv").write_text("id,hit\n1,1\n2,\n", encoding="utf-8")
    merged = run_batches.merge(run_batches.run_files("m", "261112-1246"), [1, 2])  # ids as a questions file gives them
    assert merged.read_text(encoding="utf-8").splitlines() == ["id,hit", "1,1", "2,"]

def test_scorecard_configurations_use_known_settings():
    from config.settings import DEFAULT_CONFIG
    configs = json.loads(scorecard.CONFIGS.read_text(encoding="utf-8"))
    assert "baseline" in configs
    for name, settings in configs.items():
        assert set(settings) <= set(DEFAULT_CONFIG), name


def test_scorecard_runs_a_configuration_with_its_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(run_batches, "RESULTS", tmp_path)
    monkeypatch.setattr(run_batches, "TMP", tmp_path / "batch.jsonl")
    monkeypatch.setattr(run_batches, "ROOT", tmp_path)
    calls = []

    def fake_run(cmd, **kwargs):  # one batch answers both questions
        calls.append(cmd)
        out = tmp_path / Path(cmd[cmd.index("--out") + 1]).name
        pd.DataFrame({"id": ["q1", "q2"], "outcome": ["answered", "refused"]}).to_csv(out, index=False)

    monkeypatch.setattr(run_batches.subprocess, "run", fake_run)
    merged = run_batches.run_all("cfg-x", [], "000000-0000", ['{"id": "q1"}' + chr(10), '{"id": "q2"}' + chr(10)], ["q1", "q2"],
                                 {"ROUTER": "jev", "RERANK": False})
    assert len(calls) == 1 and ["-e", "ROUTER=jev"] == calls[0][7:9] and "RERANK=False" in calls[0]
    assert merged.name.endswith("_cfg-x.csv") and scorecard.latest_runs(["x", "y"]) == [merged]


def test_judge_sheet_and_review_items_show_every_question_with_its_cited_sources(tmp_path):
    import build_review
    run = tmp_path / "run.csv"
    papers = json.dumps([{"n": 0, "title": "Paper A", "doi": "10.1/a", "url": ""}, {"n": 1, "title": "Paper B", "doi": "", "url": "https://b.org"}])
    pd.DataFrame([
        {"id": "a1", "question": "Q1?", "expect": "answer", "outcome": "answered", "answered_from": "papers",
         "answer": "Fine [0].", "passages": json.dumps(["P zero", "P one"]), "sources": papers, "judge_support": 1.0},
        {"id": "a2", "question": "Q2?", "expect": "answer", "outcome": "answered", "answered_from": "forrt pages",
         "answer": "Weak [1]. Bad [5].", "passages": json.dumps(["Page one"]),
         "sources": json.dumps([{"n": 1, "title": "Teams", "url": "https://forrt.org/about/teams/"}]), "judge_support": 0.5},
        {"id": "r1", "question": "Pizza?", "expect": "refuse", "outcome": "refused", "answered_from": "", "answer": "",
         "passages": "[]", "sources": "[]", "judge_support": None},
    ]).to_csv(run, index=False)
    text = judge_sheet.sheet(run, {"r1": "should be refused"})
    assert text.index("## a2") < text.index("## a1") < text.index("## r1")  # judged lowest first, then the rest
    assert "Source [1]: Teams (https://forrt.org/about/teams/)" in text and "Page one" in text  # FORRT pages from 1
    assert "Source [0]: Paper A (https://doi.org/10.1/a)" in text and "the citation is invalid" in text  # [5]
    assert "**The bot:** refused" in text and "should be refused" in text
    items = {i["id"]: i for i in build_review.items(build_review.load_records([run]), [{"id": "r1", "review_category": "should be refused"}])}
    assert items["r1"]["expected"] == "refuse" and items["a1"]["answer_id"] == "run#a1" and len(items["a1"]["key"]) == 10
    assert [(s["n"], s["cited"], s["link"]) for s in items["a1"]["sources"]] == [(0, True, "https://doi.org/10.1/a"), (1, False, "https://b.org")]
    assert "judge_support" not in json.dumps(items)  # reviewers score blind
    assert items["r1"]["bot_did"] == "refused" and items["r1"]["sources"] == []


def test_pairs_pick_the_answer_the_topic_check_would_have_sent(tmp_path):
    papers = {"q1": {"expect": "answer", "outcome": "answered", "hit": "1", "citations_valid": "1",
                     "judge_support": "0.8", "seconds": "5", "cost_usd": "0.001"},
              "q2": {"expect": "answer", "outcome": "answered", "hit": "", "citations_valid": "1",
                     "judge_support": "0.2", "seconds": "5", "cost_usd": "0.001"},
              "q3": {"expect": "refuse", "outcome": "answered", "hit": "", "citations_valid": "1",
                     "judge_support": "0.5", "seconds": "5", "cost_usd": "0.001"}}
    forrt = {"q2": {"expect": "answer", "outcome": "answered", "hit": "1", "citations_valid": "1",
                    "judge_support": "", "seconds": "3", "cost_usd": "0.002"}}
    good = pairs.score({"q1": ("open_science", 1, 0), "q2": ("forrt", 1, 0), "q3": ("neither", 1, 0)}, papers, forrt)
    assert (good["correct"], good["refused"], good["hit"], good["judge_support"]) == (1, 1, 1, 0.8)
    bad = pairs.score({"q1": (None, 1, 0), "q2": ("both", 1, 0), "q3": ("open_science", 1, 0)}, papers, forrt)
    assert bad["correct"] == round(1 / 3, 3) and bad["answered"] == 1  # q1 error, q2 papers, q3 wrongly answered
    for name in ["run_261112-1800_a__b__route-open_science.csv", "run_261112-1900_a__b__route-forrt.csv",
                 "run_261112-1800_c__route-forrt.csv"]:
        (tmp_path / name).write_text("id" + chr(10))
    assert list(pairs.routed_runs(tmp_path)) == ["a/b"]  # c has no papers run


def test_glossary_documents_link_each_language_and_keep_keys_apart():
    from just_os.references import document_key
    from scripts import build_glossary

    glossary = [{"english": [{"title": "Abstract Bias", "en_title": "Abstract Bias", "definition": "Only significant results.",
                              "related_terms": "['Selective reporting']", "drafted_by": "['A. B.']",
                              "references": "['Duyx, B. (2019). Bias. https://doi.org/10.1016/j.jclinepi.2019.03.008']"},
                             {"title": "Empty", "en_title": "Empty", "definition": ""}]},
                {"turkish": [{"title": "Özet Yanlılığı [Abstract Bias]", "en_title": "Abstract Bias", "definition": "Tanım."}]},
                {"chinese": [{"title": "摘要偏倚 [Abstract Bias]", "en_title": "Abstract Bias", "definition": "定义。"}]}]
    sitemap = {"https://forrt.org/glossary/english/abstract_bias/": "",
               "https://forrt.org/glossary/turkish/%C3%B6zet_yanl%C4%B1l%C4%B1%C4%9F%C4%B1/": "",  # Hugo's own spelling
               "https://forrt.org/glossary/": ""}
    docs = build_glossary.documents(glossary, build_glossary.page_urls(sitemap))
    assert len(docs) == 3  # no document without a definition
    (_, text, en, own), (_, _, tr, _), (_, _, zh, zh_own) = docs
    assert en["link_to_resource"] == "https://forrt.org/glossary/english/abstract_bias/" and own
    assert tr["link_to_resource"].startswith("https://forrt.org/glossary/turkish/%C3%B6zet")
    assert zh["link_to_resource"] == "https://forrt.org/glossary/chinese/" and not zh_own  # not in the sitemap
    assert "Related terms: Selective reporting" in text and "Duyx" not in text
    assert en["reference_dois"] == "10.1016/j.jclinepi.2019.03.008" and en["material_type"] == "FORRT Glossary"
    assert len({document_key(d[2]) for d in docs}) == 3  # same term, three languages, three documents


def test_forrt_article_list_merges_one_resource_across_lists_and_sorts_its_kind():
    from scripts import forrt_article_list as fal

    rows = [("Publications", 2, {"title": "Open Data in Psychology: A Guide", "doi": "10.31234/osf.io/ab12c_v2", "type": "Paper"}),
            ("FORRT DB 2.0", 7, {"title": "Open data in psychology - a guide", "doi": "", "url": "https://osf.io/x"}),  # same title
            ("clusters_panos", 3, {"title": "Something else", "doi": "https://doi.org/10.31234/OSF.IO/AB12C", "clusters": "C1; C2"}),
            ("ORxD", 9, {"title": "A seminar page", "url": "https://example.org/seminar/", "type": ""}),
            ("JUSTOS-URL-Org", 4, {"title": "Seminar", "url": "http://www.example.org/seminar", "type": "Website"})]
    items = fal.merge(rows)
    assert sorted(items) == ["doi:10.31234/osf.io/ab12c", "url:example.org/seminar"]
    paper = items["doi:10.31234/osf.io/ab12c"]
    assert dict(paper["found"]) == {"Publications": [2], "FORRT DB 2.0": [7], "clusters_panos": [3]}
    assert paper["clusters"] == ["C1", "C2"] and fal.category(paper) == "Article"
    assert fal.category({"type": "Reading", "url": "https://www.linkedin.com/pulse/x"}) == "Website / web resource"
    assert fal.category({"type": "Reading", "url": "https://x.org/paper.pdf"}) == "Article"
    assert fal.category({"type": "Textbook"}) == "Book"


def test_abstract_cards_only_for_resources_without_text_in_the_index():
    import pandas as pd
    from scripts import build_abstract_cards as bac

    base = dict(authors="A. Author", year="2020", doi="", url="https://x.org", type="Paper", category="Article",
                clusters="C", sub_clusters="S", licence="", excluded_in_source="", in_index="no", title="T")
    table = pd.DataFrame([{**base, "title": "Indexed", "in_index": "yes", "summary": "s" * 200, "abstract": ""},
                          {**base, "title": "Excluded", "excluded_in_source": "yes", "summary": "s" * 200, "abstract": ""},
                          {**base, "title": "Title only", "summary": "", "abstract": ""},
                          {**base, "title": "Paywalled paper", "summary": "", "abstract": "a" * 150}])
    rows = bac.cards(table)
    assert rows.title.tolist() == ["Paywalled paper"]
    text = bac.card(next(rows.itertuples()))
    assert text.startswith("# Paywalled paper") and "A. Author (2020)" in text and "Abstract: aaa" in text


def test_fix_index_titles_retitles_every_chunk_of_a_mistitled_document():
    from scripts import fix_index_titles

    def chunk(title):
        return {"__data__": {"metadata": {"title": title, "doi": "", "link_to_resource": "", "creators": "x"}}}
    nodes = {"a": chunk("Munich Personal RePEc Archive"), "b": chunk("Munich Personal RePEc Archive"), "c": chunk("Fine")}
    titles = {"Munich Personal RePEc Archive": {"title": "Evaluating replicability of laboratory experiments in economics",
                                                "doi": "10.1126/science.aaf0918"}}
    assert fix_index_titles.fix(nodes, titles) == 2 and fix_index_titles.fix(nodes, titles) == 0  # once
    meta = nodes["a"]["__data__"]["metadata"]
    assert meta["title"].startswith("Evaluating") and meta["link_to_resource"] == "https://doi.org/10.1126/science.aaf0918"
    assert nodes["c"]["__data__"]["metadata"]["title"] == "Fine" and meta["creators"] == "x"


def test_document_clusters_by_doi_and_title(tmp_path):
    from just_os.clusters import CLUSTERS, SUGGESTED_QUESTIONS, clusters_of, document_clusters

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
    from cluster_balance import balance

    path = tmp_path / "list.csv"
    path.write_text("title,doi,url,clusters\n"
                    "A paper,10.1234/A,,FAIR data and materials; Cluster 5: Free and open source software\n"
                    "A web page,,https://x.org,Publication Sharing; ORxD: Psychology (General)\n"
                    "No cluster,10.1234/b,,ORxD: Political Science\n", encoding="utf-8")
    table = document_clusters(str(path))
    assert clusters_of({"doi": "https://doi.org/10.1234/a"}, table) == ["FAIR Data and Materials"]
    assert clusters_of({"title": "A Web Page"}, table) == ["Publication Sharing"]  # no DOI: by title
    assert clusters_of({"doi": "10.1234/b", "title": "No cluster"}, table) == []
    assert document_clusters(str(tmp_path / "missing.csv")) == {}
    assert set(SUGGESTED_QUESTIONS) == set(CLUSTERS)
    rows = balance([{"doi": "10.1234/a"}] * 3 + [{"title": "A web page"}], table,
                   [{"cluster": "Publication Sharing"}] * 2)
    by_name = {r[0]: r for r in rows}
    assert by_name["FAIR Data and Materials"][1:4] == (0, 1, 3)
    assert by_name["Publication Sharing"][1:4] == (2, 1, 1)
    assert rows[0][0] == "FAIR Data and Materials"  # most under-tested first


def test_citation_check_pairs_and_table():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
    from citation_check import pairs_of, table

    pairs = pairs_of("Power is low [0][1]. Nothing cited here. Samples are small [1]. Bad ref [9].", ["p0", "p1"])
    assert pairs == [(0, "Power is low .", "p0"), (1, "Power is low .", "p1"), (1, "Samples are small .", "p1")]
    bad, rows = table([(0.005, False), (0.04, True), (0.4, False), (0.9, True)])
    assert bad == 2
    by_t = {t: (n, right) for t, n, right, _, _ in rows}
    assert by_t[0.01] == (1, 1) and by_t[0.05] == (2, 1) and by_t[0.5] == (3, 2)


def test_article_list_says_how_a_resource_is_indexed_and_its_last_try(tmp_path, monkeypatch):
    from scripts import forrt_article_list as fal

    web = {fal.url_key("https://example.org/page/")}
    assert fal.index_kind({"material_type": "FORRT abstract card: Reading"}, web) == "abstract card"
    assert fal.index_kind({"link_to_resource": "http://www.example.org/page"}, web) == "web page"
    assert fal.index_kind({"doi": "10.1234/x"}, web) == "full text"

    for day, outcome in (("261125", "pdf_download_failed"), ("261126_need_pdf_retry", "converted")):
        (tmp_path / day).mkdir()
        (tmp_path / day / "report.csv").write_text(
            f"title,doi,link_to_resource,outcome,what_it_means\nA paper,10.1234/x,,{outcome},why\n", encoding="utf-8")
    monkeypatch.setattr(fal, "CURATION", tmp_path)
    assert fal.last_tries()["10.1234/x"] == ("converted", "261126_need_pdf_retry", "why")  # the newest run wins


def test_a_full_text_can_join_its_abstract_card():
    from types import SimpleNamespace
    from scripts import add_to_index

    node = lambda **m: SimpleNamespace(metadata=m)  # noqa: E731
    index = SimpleNamespace(docstore=SimpleNamespace(docs={
        "a": node(doi="10.1234/paper", material_type="Reading"),
        "b": node(doi="10.1234/carded", material_type="FORRT abstract card: Reading")}))
    keys = add_to_index.indexed_keys(index)
    assert any("paper" in k for k in keys) and not any("carded" in k for k in keys)


def test_open_science_build_leaves_out_the_glossary_and_renumbers_the_vectors():
    from scripts import build_open_science

    def node(kind, doc):
        return {"__data__": {"metadata": {"material_type": kind}, "relationships": {"1": {"node_id": doc}}}}

    docstore = {"docstore/data": {"a": node("Paper", "d1"), "g": node("FORRT Glossary", "d2"), "b": node("Paper", "d3")},
                "docstore/metadata": {"a": 1, "g": 1, "b": 1, "d1": 1, "d2": 1, "d3": 1},
                "docstore/ref_doc_info": {"d1": {"node_ids": ["a"]}, "d2": {"node_ids": ["g"]}, "d3": {"node_ids": ["b"]}}}
    store = {"index_store/data": {"i": {"__data__": json.dumps({"nodes_dict": {"0": "a", "1": "g", "2": "b"}})}}}
    docstore, store, kept = build_open_science.without_glossary(docstore, store)
    assert kept == [0, 2]
    assert json.loads(store["index_store/data"]["i"]["__data__"])["nodes_dict"] == {"0": "a", "1": "b"}
    assert set(docstore["docstore/data"]) == {"a", "b"} and set(docstore["docstore/metadata"]) == {"a", "b", "d1", "d3"}
    assert set(docstore["docstore/ref_doc_info"]) == {"d1", "d3"}


def test_forrt_content_crawls_sub_pages_once_and_search_keeps_to_the_floor(tmp_path):
    from scripts import build_forrt_content as build

    root = "https://forrt.org/book/"
    html = ('<a href="./index.html">home</a><a href="ch1.html#a">1</a><a href="book.pdf">pdf</a>'
            '<a href="https://forrt.org/other/">out</a>')
    assert build.sub_pages(html, root, root) == [root, root + "ch1.html"]
    pages = tmp_path / "pages.txt"
    pages.write_text("# c\nhttps://forrt.org/book/*\nhttps://forrt.org/coc/\n", encoding="utf-8")
    assert build.read_list(pages) == [(root, True), ("https://forrt.org/coc/", False)]
    assert build.licence(root + "ch1.html") == "CC BY-NC-SA 4.0"
    assert build.licence("https://forrt.org/replication-handbook/planning.html") == ""


def test_forrt_content_is_skipped_when_it_is_missing(tmp_path):
    from just_os import forrt_content

    assert forrt_content.load({"FORRT_CONTENT_STORE": str(tmp_path / "none")}, None) is None
    assert forrt_content.load({"FORRT_CONTENT_STORE": ""}, None) is None


def test_forrt_content_of_another_vector_size_is_left_out():
    from types import SimpleNamespace

    from just_os.forrt_content import ForrtContent

    content = ForrtContent.__new__(ForrtContent)
    content.faiss, content.nodes = faiss.IndexFlatL2(4), ["node"]
    added = []
    index = SimpleNamespace(vector_store=SimpleNamespace(_faiss_index=faiss.IndexFlatL2(8)), insert_nodes=added.extend)
    assert content.merge_into(index) is False and added == []
    index.vector_store._faiss_index = faiss.IndexFlatL2(4)
    assert content.merge_into(index) is True and added == ["node"]


def test_forrt_texts_are_quoted_whatever_their_licence():
    from just_os.references import metadata_passage_allowed

    assert metadata_passage_allowed({"material_type": "FORRT page", "conditions_of_use": ""})
    assert metadata_passage_allowed({"material_type": "FORRT Glossary", "conditions_of_use": "CC BY-NC-SA 4.0"})
    assert not metadata_passage_allowed({"material_type": "Reading", "conditions_of_use": "CC BY-NC"})


def test_atlas_record_keeps_outcomes_and_the_page_address():
    from scripts import build_atlas

    sitemap = ("<loc>https://forrt.org/flora-replication-atlas/doi/10.1/a%3Cb/</loc>"
               "<loc>https://forrt.org/flora-replication-atlas/browse/</loc>")
    assert build_atlas.page_urls(sitemap) == {"10.1/a<b": "https://forrt.org/flora-replication-atlas/doi/10.1/a%3Cb/"}
    entry = {"title": "Power Posing", "authors": [{"family": "Carney"}], "year": 2010, "journal": "Psych Sci",
             "record": {"replications": [{"outcome": "failed", "outcome_quote": "no effect", "title": "Rep 1"},
                                         {"outcome": "failed", "title": "Rep 2"}], "reproductions": []}}
    made = build_atlas.record("10.1/p", entry, "https://forrt.org/x/")
    assert "2 (2 failed)" in made["summary"] and '"no effect"' in made["summary"] and made["embedded"] == "Power Posing"


def test_atlas_search_takes_a_named_doi_first_then_close_studies():
    from types import SimpleNamespace

    from just_os.forrt_content import ForrtContent
    from just_os.forrt_pages import ForrtPages

    content = ForrtContent.__new__(ForrtContent)
    content.atlas = [{"doi": d, "url": f"https://forrt.org/{d}", "title": d, "summary": f"stored {d}"}
                     for d in ("10.1000/near", "10.1000/named", "10.1000/far")]
    content.atlas_by_doi = {r["doi"]: i for i, r in enumerate(content.atlas)}
    content.atlas_vectors = np.asarray([[1, 0], [0, 1], [-1, 0]], dtype=np.float32)
    content.atlas_floor, content.pages = 0.6, {}
    found = content.atlas_search("Was 10.1000/named. replicated?", [1, 0], 2)
    assert [r["doi"] for r in found] == ["10.1000/named", "10.1000/near"]
    assert content.atlas_search("something else", [0, -1], 2) == []
    assert content.atlas_search("10.1000/named", [1, 0], 0) == []
    pages = SimpleNamespace(content=content, config={}, fetch=lambda url: {"markdown": ""},
                            embed_model=SimpleNamespace(get_query_embedding=lambda q: [1, 0]))
    assert ForrtPages.atlas_sources(pages, "q")[0]["text"] == "stored 10.1000/near"  # page unreadable: the backup


def test_an_atlas_page_is_cited_by_its_own_address_not_by_the_doi_in_it():
    from just_os.references import reference_url

    atlas = "https://forrt.org/flora-replication-atlas/doi/10.1177/0956797610383437/"
    assert reference_url({"link_to_resource": atlas, "title": "Power Posing"}) == atlas
    assert reference_url({"link_to_resource": "https://example.org/10.1177/x"}) == "https://doi.org/10.1177/x"
    assert reference_url({"doi": "10.1000/y", "link_to_resource": atlas}) == "https://doi.org/10.1000/y"
