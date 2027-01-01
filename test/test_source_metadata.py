"""Issue #103. Original titles from FORRT's disciplines list, identifiers checked against the registries."""

import json
from types import SimpleNamespace

from bs4 import BeautifulSoup

from just_os.qualle import ReferenceProcessor
from just_os.references import plain_metadata

DELPHI = "Preregistering Qualitative Research: A Delphi Study"
HAVEN = ("Haven, T. L., Errington, T. M., Gleditsch, K., van Grootel, L., Jacobs, A. M., Kern, F., … "
         "Mokkink, L. (2020, July 6). " + DELPHI)
DOWDY = ("Dowdy, A., Tincani, M., and Schneider, W. J. (2020). Evaluation of publication bias in response "
         "interruption and redirection: A meta‐analysis. Journal of Applied Behaviour Analysis, 9999, 1-21")
MULLEN = ("Mullen, L. B. (2019, February 7). Scholarly Communication and Open Access in Psychology: "
          "Current Considerations for Researchers. PsyArXiv")
TRACKING = "Tracking and mainstreaming replications in the social, cognitive, and behavioral sciences"


def sources():
    return [
        {"title": "Preregistering qualitative research", "doi": "10.1080/08989621.2019.1580147",
         "creators": "Tamarinde L. Haven, Leonie Van Grootel", "pub_year": "2019"},
        {"title": DELPHI, "doi": "10.1177/1609406920976417", "creators": "Tamarinde L. Haven et al.",
         "pub_year": "2020", "conditions_of_use": "CC BY"},
        {"title": {"hash": HAVEN}, "doi": {"hash": "10.31235/osf.io/pz9jr"}},
        {"title": DOWDY, "link_to_resource": "https://doi.org/10.1002/jaba.724"},
        {"title": MULLEN, "creators": "Laura Bowering Mullen", "doi": "10.31234/osf.io/2d7um",
         "link_to_resource": "https://doi.org/10.7282/t3-bz87-c177"},
        {"title": TRACKING, "material_type": "FORRT document", "link_to_resource": ""},
    ]


def test_panel_popovers_and_numbers_on_existing_chunks():
    nodes = [SimpleNamespace(metadata=m, text=f"Passage {i}") for i, m in enumerate(sources())]
    processor = ReferenceProcessor()
    html, used = processor.process_markdown_with_references("A [0]. B [1]. C [2]. D [3]. E [4]. F [5].", nodes)
    links = BeautifulSoup(html, "html.parser").select(".reference-link")
    assert [link.text for link in links] == ["[1]", "[2]", "[2]", "[3]", "[4]", "[5]"]
    tips = [json.loads(link["data-reference"]) for link in links]
    assert tips[1]["text"] == "Passage 1" and tips[2]["text"] == ""
    assert tips[1]["url"] == "https://doi.org/10.1177/1609406920976417"
    assert tips[2]["url"] == "https://doi.org/10.31235/osf.io/pz9jr"
    assert tips[2]["title"] == DELPHI and tips[2]["year"] == "2020"
    assert tips[2]["authors"].split(", ") == [
        "Tamarinde Laura Haven", "Timothy M. Errington", "Kristian Gleditsch", "Leonie van Grootel",
        "Alan M. Jacobs", "Florian G. Kern", "Rafael Piñeiro Rodríguez", "Fernando Rosenblatt", "Lidwine Mokkink"]
    entries = processor.reference_list(nodes, used)
    assert [e["number"] for e in entries] == [1, 2, 3, 4, 5]
    for entry, idx in zip(entries, used):
        assert all(entry[k] == tips[idx][k] for k in ("title", "authors", "year", "url"))
    assert entries[2]["authors"] == "Art Dowdy, Matt Tincani, W. Joel Schneider"
    assert entries[2]["title"] == "Evaluation of publication bias in response interruption and redirection: A meta‐analysis"
    assert entries[2]["year"] == "2020" and entries[2]["url"] == "https://doi.org/10.1002/jaba.724"
    assert entries[3]["title"] == "Scholarly Communication and Open Access in Psychology: Current Considerations for Researchers"
    assert entries[3]["authors"] == "Laura Bowering Mullen" and entries[3]["year"] == "2019"
    assert entries[3]["url"] == "https://doi.org/10.31234/osf.io/2d7um"
    assert entries[4]["url"] == "https://osf.io/ad2w6"
    assert processor.references_from_nodes(nodes, used).count(DELPHI) == 1
    assert processor.reference_list(nodes)[1]["title"] == DELPHI


def test_unverified_metadata_is_left_alone():
    for meta in ({"title": HAVEN + " (commentary)"}, {"title": DOWDY, "doi": "10.1234/other"},
                 {"title": MULLEN, "link_to_resource": "https://doi.org/10.1234/other"},
                 {"title": TRACKING, "material_type": "FORRT page"},
                 {"title": TRACKING, "material_type": "FORRT document", "link_to_resource": "https://example.org"},
                 {"title": "Someone, A. (2022). An unreviewed paper."}):
        assert plain_metadata(meta) == meta


def test_check_and_repair_copy_are_repeatable(tmp_path, capsys):
    from scripts.fix_index_titles import main
    from scripts.get_pub_years import index_years

    unknown = "Someone, A. (2022). An unreviewed paper."
    rows = sources() + [sources()[2], {"title": unknown}]
    nodes = {str(i): {"__data__": {"metadata": m, "text": "unchanged"}} for i, m in enumerate(rows)}
    path = tmp_path / "docstore.json"
    path.write_text(json.dumps({"docstore/data": nodes}))
    original = path.read_bytes()
    _, reviewed = index_years(tmp_path)
    assert reviewed == {"10.31235/osf.io/pz9jr": "2020", "10.1002/jaba.724": "2020", "10.31234/osf.io/2d7um": "2019"}
    assert main(["--check", str(tmp_path)]) == 1
    report = capsys.readouterr().out
    assert "https://osf.io/ad2w6" in report
    assert "5 chunks need corrections" in report and f"Review (unchanged): {unknown}" in report
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]
    assert main([str(tmp_path)]) == 0
    assert next(tmp_path.glob("*.bak-*")).read_bytes() == original
    fixed = json.loads(path.read_text())["docstore/data"]
    for key, node in fixed.items():
        assert node["__data__"] == {"metadata": plain_metadata(rows[int(key)]), "text": "unchanged"}
    assert main(["--check", str(tmp_path)]) == 0
    mtime = path.stat().st_mtime_ns
    assert main([str(tmp_path)]) == 0 and path.stat().st_mtime_ns == mtime


def test_rebuild_from_lists_markdown_and_own_documents(tmp_path):
    import pandas as pd

    from scripts import add_to_index, build_forrt_content, forrt_article_list

    merged = forrt_article_list.merge([
        ("ORxD", 1, {"title": HAVEN, "url": "https://doi.org/10.31235/osf.io/pz9jr"}),
        ("Publications", 2, {"title": DELPHI, "doi": "10.1177/1609406920976417"}),
    ])
    assert len(merged) == 2  # distinct versions remain independently addressable
    preprint = merged["doi:10.31235/osf.io/pz9jr"]
    assert preprint["title"] == DELPHI and preprint["year"] == "2020"
    assert preprint["authors"].startswith("Tamarinde Laura Haven, Timothy M. Errington,")

    (tmp_path / "paper.md").write_text("Text")
    table = pd.DataFrame([{"title": DOWDY}], index=["paper"])
    doc, = add_to_index.new_documents(tmp_path, table, set())
    assert doc.metadata["doi"] == "10.1002/jaba.724"
    assert "pub_year" in doc.excluded_embed_metadata_keys
    assert not add_to_index.new_documents(tmp_path, table, {"10.1002/jaba.724"})

    (tmp_path / "paper.md").write_text("# " + TRACKING)
    (_, meta), = build_forrt_content.own_documents(tmp_path)
    assert meta["link_to_resource"] == "https://osf.io/ad2w6"
    assert "doi" not in meta and "pub_year" not in meta


def test_clean_title_accepts_the_verified_repository_doi_but_requires_a_match():
    title = "Scholarly Communication and Open Access in Psychology: Current Considerations for Researchers"
    repository = {"title": title, "link_to_resource": "https://doi.org/10.7282/T3-BZ87-C177"}
    assert plain_metadata(repository) == plain_metadata(sources()[4])
    for other in ({"title": title}, {**repository, "doi": "10.1234/another"}):
        assert plain_metadata(other) == other


def test_list_checks_versioned_osf_identifiers_in_both_columns_before_merging():
    from scripts.forrt_article_list import merge

    doi = "10.31235/osf.io/pz9jr"
    url = "https://doi.org/" + doi + "_v1"
    for fields in ({"doi": doi + "_v1"}, {"url": url}, {"doi": doi, "url": url}):
        item = merge([("ORxD", 1, {"title": HAVEN, **fields})])["doi:" + doi]
        assert item["title"] == DELPHI and item["year"] == "2020"
        assert item["url"] == "https://doi.org/" + doi
    conflict = {"title": HAVEN, "doi": doi, "url": "https://doi.org/10.31235/osf.io/other_v1"}
    assert merge([("ORxD", 1, conflict)])["doi:" + doi]["title"] == HAVEN


def test_repair_excludes_added_fields_and_skips_forrt_pages():
    from scripts.fix_index_titles import fix

    data = {"metadata": {"title": DOWDY, "licence": "closed"}, "excluded_embed_metadata_keys": ["licence"],
            "excluded_llm_metadata_keys": ["licence", "creators"]}
    page = {"title": "Page header", "material_type": "FORRT page"}
    nodes = {"paper": {"__data__": data}, "page": {"__data__": {"metadata": page}}}
    rules = {"Page header": {"title": "Paper"}}
    assert fix(nodes, rules) == 1
    assert page["title"] == "Page header"
    for key in ("excluded_embed_metadata_keys", "excluded_llm_metadata_keys"):
        assert set(data["metadata"]) - set(data[key]) == {"title"}
        assert data[key].count("creators") == 1
    assert fix(nodes, rules) == 0


def test_reviewed_versions_with_the_same_clean_title_match_by_doi(tmp_path, monkeypatch):
    from config import settings

    corrections = tmp_path / "rules.json"
    citations = {
        "Preprint citation": {"title": "Same title", "doi": "10.1234/P", "creators": "A", "pub_year": "2019"},
        "Journal citation": {"title": "Same title", "doi": "10.1234/J", "creators": "B", "pub_year": "2020"},
    }
    corrections.write_text(json.dumps({"citations": citations}))
    monkeypatch.setattr(settings, "INDEX_CORRECTIONS_FILE", str(corrections))
    assert plain_metadata({"title": "Same title", "doi": "10.1234/p"})["creators"] == "A"
    assert plain_metadata({"title": "Same title", "doi": "10.1234/j"})["creators"] == "B"
    assert plain_metadata({"title": "Same title"}) == {"title": "Same title"}
