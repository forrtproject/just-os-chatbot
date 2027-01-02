"""Issue #103. Original titles from FORRT's disciplines list, identifiers checked against the registries."""

import csv
import json
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from just_os.qualle import ReferenceProcessor
from just_os.references import plain_metadata
from scripts import audit_metadata as cli
from scripts import metadata_registry as reg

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


def catalog():
    authors = ["Tamarinde Laura Haven", "Timothy M. Errington", "Kristian Gleditsch", "Leonie van Grootel",
               "Alan M. Jacobs", "Florian G. Kern", "Rafael Piñeiro Rodríguez", "Fernando Rosenblatt", "Lidwine Mokkink"]
    mullen = {"title": "Scholarly Communication and Open Access in Psychology: Current Considerations for Researchers",
              "authors": ["Laura Bowering Mullen"], "year": "2019", "registry": "Crossref",
              "url": "https://www.psyarxiv.org/preprint/2d7um/v1"}
    return {"10.1080/08989621.2019.1580147": {"title": "Preregistering qualitative research",
            "authors": ["Tamarinde L. Haven", "Leonie Van Grootel"], "year": "2019",
            "registry": "Crossref", "url": "https://doi.org/10.1080/08989621.2019.1580147"},
            "10.1177/1609406920976417": {"title": DELPHI, "authors": authors, "year": "2020",
                                          "type": "journal-article", "registry": "Crossref",
                                          "url": "https://journals.sagepub.com/doi/10.1177/1609406920976417"},
            "10.31235/osf.io/pz9jr": {"title": DELPHI, "authors": authors, "year": "2020", "type": "posted-content",
                                      "registry": "Crossref", "url": "https://osf.io/pz9jr_v1"},
            "10.1002/jaba.724": {"registry": "Crossref", "url": "https://onlinelibrary.wiley.com/doi/10.1002/jaba.724",
                "title": "Evaluation of publication bias in response interruption and redirection: A meta‐analysis",
                "authors": ["Art Dowdy", "Matt Tincani", "W. Joel Schneider"], "year": "2020"},
            "10.31234/osf.io/2d7um": mullen,
            "10.7282/t3-bz87-c177": {**mullen, "title": mullen["title"].lower(), "registry": "DataCite"},
            reg.PUBLICATIONS: reg.publication_links(
                f'<div class="pub-title"><a href="https://doi.org/10.31219/osf.io/ad2w6_v5">{TRACKING}</a></div>')}


def test_panel_popovers_and_numbers_on_existing_chunks(tmp_path):
    data = {"docstore/data": {str(i): {"__data__": {"metadata": m, "text": f"Passage {i}"}} for i, m in enumerate(sources())}}
    data["docstore/data"]["1"]["__data__"]["metadata"]["creators"] = ", ".join(catalog()["10.1177/1609406920976417"]["authors"])
    original = tmp_path / "docstore.json"
    original.write_text(json.dumps(data))
    cache = tmp_path / "records.json"
    cache.write_text(json.dumps(catalog()))
    out = tmp_path / "new"
    args = ["--cache", str(cache), "--index", str(tmp_path), "--out", str(out)]
    with pytest.raises(SystemExit, match="pending repairs"):
        cli.main(args + ["--check"])
    assert json.loads(original.read_text()) == data
    with pytest.raises(FileExistsError):
        cli.main(args)
    cli.main(["--cache", str(cache), "--index", str(out), "--out", str(tmp_path / "again"), "--check"])
    staged = json.loads((out / "docstore.json").read_text())["docstore/data"]
    assert set(staged["2"]["__data__"]["excluded_embed_metadata_keys"]) == {"creators", "pub_year", "link_to_resource", "work_doi"}
    nodes = [SimpleNamespace(**entry["__data__"]) for entry in staged.values()]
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


def test_registry_without_case_specific_rules_and_conflicts(tmp_path, monkeypatch):
    doi = "10.1234/blue"
    record = reg.crossref_record({"type": "posted-content", "title": ["New results"], "subtitle": ["Blue skies"],
                                  "author": [{"given": "Ada", "family": "Smith"}, {"name": "Research Group"}],
                                  "published": {"date-parts": [[2022]]}, "posted": {"date-parts": [[2021, 1, 2]]},
                                  "resource": {"primary": {"URL": "https://example.org/blue"}}})
    cache = {doi: record}
    row = {"title": "Smith, A. (2021). New results: Blue skies. Journal, 1.", "doi": doi}
    for change, reason in [
        ({"title": "A real title (2021). New results: Blue skies."}, "first author mismatch"),
        ({"title": row["title"].replace("Smith", "Smithson")}, "first author mismatch"),
        ({"title": row["title"].replace("skies", "skies revisited")}, "title mismatch"),
        ({"creators": "Other Author"}, "authors missing, added or different"),
        ({"title": row["title"].replace("Smith, A.", "Smith, B.")}, "first author mismatch"),
        ({"doi": ""}, "citation without DOI"),
        ({"pub_year": "2022"}, "year conflict"),
        ({"link_to_resource": "https://doi.org/10.1234/other"}, "conflicting identifiers"),
    ]:
        assert reg.audit({**row, **change}, cache) == ("review: " + reason, {})
    assert reg.audit(row, {doi: {**record, "authors": []}}) == ("review: incomplete registry record", {})
    assert reg.doi_of("https://[bad") is None
    assert reg.doi_of("https://doi.org/10.1234/BLUE?foo=3") == doi
    assert reg.audit({"doi": doi, "pub_year": "2021"}, cache) == ("verified year", {})
    import pandas as pd
    from scripts import curate
    monkeypatch.setattr(cli, "load", lambda: cache)
    file = tmp_path / "input.csv"
    pd.DataFrame([row]).to_csv(file, index=False)
    parsed, = curate.read_rows(file)
    assert parsed["title"] == "New results: Blue skies"
    assert parsed["creators"] == "Ada Smith, Research Group" and parsed["pub_year"] == "2021"
    assert reg.audit(parsed, cache) == ("verified", {})


def test_raw_sources_before_merge_and_version_guard(monkeypatch, tmp_path):
    from scripts import forrt_article_list as fal

    meta = plain_metadata(sources()[2])
    row = {"title": meta["title"], "doi": meta["doi"] + "_v1", "url": "https://osf.io/pz9jr_v1"}
    unknown = {**row, "doi": meta["doi"] + "_v2"}
    assert not reg.audit(unknown, catalog())[1]
    monkeypatch.setattr(fal, "records", lambda: iter([("Source", 18, row.copy()), ("Source", 19, unknown)]))
    cache = tmp_path / "cache.json"
    cache.write_text(json.dumps(catalog()))
    cli.main(["--sources", "--out", str(tmp_path / "audit"), "--cache", str(cache)])
    with (tmp_path / "audit/clean.csv").open() as stream:
        first, second = csv.DictReader(stream)
    assert first["title"] == DELPHI and first["year"] == "2020"
    assert first["work_doi"] == "10.1177/1609406920976417"
    assert first["authors"].startswith("Tamarinde Laura Haven, Timothy M. Errington")
    assert second["title"] == HAVEN
    cli.prepare([row], catalog(), article=True)
    assert fal.merge([("Source", 18, row)])["doi:" + meta["doi"]]["title"] == DELPHI
    mullen = {"title": catalog()["10.31234/osf.io/2d7um"]["title"], "doi": "10.7282/t3-bz87-c177"}
    assert reg.audit(mullen, catalog())[1]["pub_year"] == "2019"


def test_publications_ambiguous_titles_and_unrelated_documents(tmp_path, monkeypatch):
    from scripts import build_forrt_content as content
    html = '<div class="pub-title"><a href="https://doi.org/10.1234/osf.io/abc_v2">Same title</a></div>'
    assert not reg.publication_links(html + html.replace("abc", "xyz"))
    monkeypatch.setattr(content, "load", catalog)
    (tmp_path / "doc.md").write_text("# " + TRACKING)
    (_, meta), = content.own_documents(tmp_path)
    assert meta["link_to_resource"] == "https://osf.io/ad2w6" and "pub_year" not in meta
    assert not reg.audit({**meta, "link_to_resource": "", "material_type": "FORRT page"}, catalog())[1]


def test_separate_works_with_same_title_and_explicit_versions_with_title_edits():
    from just_os.references import paper_key

    title = "An introduction to statistical modelling"
    first = {"title": title, "authors": ["Maria Sol"], "year": "2020", "type": "journal-article",
             "url": "https://example.org/a", "versions": ["10.1234/earlier"]}
    second = {**first, "authors": ["Malik Patel"], "versions": []}
    older = {**first, "title": "A guide to statistical modelling", "type": "posted-content", "versions": []}
    records = {"10.1234/a": first, "10.1234/b": second, "10.1234/earlier": older}
    rows = [{"doi": d, "title": r["title"]} for d, r in records.items()]
    cli.prepare(rows, records)
    assert paper_key(rows[0]) != paper_key(rows[1])
    assert paper_key(rows[0]) == paper_key(rows[2])
    assert rows[2]["doi"] == "10.1234/earlier"
    assert paper_key({"title": "研究 1"}) != paper_key({"title": "記事 1"})
    assert paper_key({"title": "Café"}) == paper_key({"title": "Cafe\u0301"})
    assert not reg.same_byline(["Art Dowdy", "Matt Tincani"], ["Matt Tincani", "Art Dowdy"])
    records = {"10.1234/a": first, "10.1234/c": {**older, "title": title, "authors": ["Maria G. Sol"]}}
    assert len(set(reg.work_ids(records).values())) == 1


def test_fetch_caches_only_matching_dois_and_respects_datacite(tmp_path, monkeypatch):
    calls = []

    def request(url):
        calls.append(url)
        if url.startswith(reg.CROSSREF):
            return {"message": {"items": [{"DOI": "10.1234/DATA", "title": ["Data"], "relation": {
                "is-version-of": [{"id-type": "doi", "id": "10.5678/data"}]}}, {"DOI": "10.1234/unrequested"}]}}
        assert url == reg.DATACITE + "10.5678/data"
        return {"data": {"attributes": {"doi": "10.5678/data", "titles": [{"title": "An earlier dataset"}],
                                         "creators": [{"givenName": "T", "familyName": "Jones"}],
                                         "publicationYear": 2020, "url": "https://example.org/data"}}}

    monkeypatch.setattr(reg, "request", request)
    monkeypatch.setattr(reg.time, "sleep", lambda _: None)
    cache = tmp_path / "records.json"
    dois = {"10.1234/data", "10.5678/data"}
    records = reg.fetch(dois, cache)
    assert records.keys() == dois and reg.fetch(dois, cache) == records
    assert len(calls) == 2
    assert records["10.5678/data"]["authors"] == ["T Jones"]
    assert len(set(reg.work_ids(records).values())) == 1


def test_article_merge_preserves_ambiguous_title_and_cited_version():
    from scripts.forrt_article_list import merge

    title = "The same title on two distinct works"
    items = merge([("One", 1, {"title": title, "doi": "10.1234/osf.io/abc_v3"}),
                   ("Two", 2, {"title": title, "doi": "10.1234/other"}),
                   ("Web", 3, {"title": title, "url": "https://example.org/work"})])
    from scripts.forrt_article_list import unpaywall_key
    assert unpaywall_key(items["doi:10.1234/osf.io/abc"]["doi"]) == "10.1234/osf.io/abc"
    assert len(items) == 3
    assert items["doi:10.1234/osf.io/abc"]["doi"] == "10.1234/osf.io/abc_v3"


@pytest.mark.parametrize("contents", [None, "", "{}", '{"10.1234/unrelated":{"title":"Different"}}'])
def test_check_requires_registry_coverage_without_fetching(tmp_path, monkeypatch, capsys, contents):
    monkeypatch.setattr(reg, "request", lambda url: pytest.fail("unexpected network request"))
    cache = tmp_path / "cache.json"
    if contents is not None:
        cache.write_text(contents)
    file = tmp_path / "papers.csv"
    file.write_text("title,doi\nA clean title,10.1234/example\n")
    with pytest.raises(SystemExit, match="unresolved metadata"):
        cli.main(["--csv", str(file), "--cache", str(cache), "--out", str(tmp_path / "reports"), "--check"])
    assert "0 primary DOI matches" in capsys.readouterr().out
    assert "review: DOI not found" in (tmp_path / "reports/review.csv").read_text()


def test_trailing_year_requires_registered_title_and_ordered_authors():
    work = {"authors": ["Ana Smith", "Brian Long", "Cleo Young"], "title": "A guide to open science",
            "year": "2021", "url": "https://example.org/guide"}
    doi = "10.1234/guide"
    title = "Smith, A., Long, B. et al. A guide to open science. J. Tests 3, 17–20 (2021)"
    assert reg.citation_title(title)
    abbreviated = title.replace("A., Long, B.", "A.")
    assert reg.audit({"title": abbreviated, "doi": doi}, {doi: work})[1]["title"] == work["title"]
    assert not reg.citation_title("The annual review (2021)")
    assert reg.audit({"title": title, "doi": doi}, {doi: work})[1]["title"] == work["title"]
    for bad in (title.replace("Long", "Wrong"), title.replace("2021", "2020"), title.replace("A guide", "About a guide")):
        assert reg.citation_title(bad)
        assert not reg.audit({"title": bad, "doi": doi}, {doi: work})[1]


def test_legacy_index_title_collision_keeps_distinct_citations():
    nodes = [SimpleNamespace(metadata={"title": "Bayes Factors", "doi": d}, text="") for d in
             ("10.1080/01621459.1995.10476572", "10.1111/j.1740-9713.2006.00204.x", "")]
    processor = ReferenceProcessor()
    html, used = processor.process_markdown_with_references("A [0]. B [1]. C [2].", nodes)
    assert used == [0, 1, 2]
    assert [a.text for a in BeautifulSoup(html, "html.parser").select(".reference-link")] == ["[1]", "[2]", "[3]"]
    sources = processor.reference_list(nodes, unverified={1})
    assert [s["unverified"] for s in sources] == [False, True, False]
    assert processor.references_from_nodes(nodes).count("Bayes Factors") == 3
    snapshot = processor.build_paper_snapshot("[0] [1] [2]", nodes, used, {1}, sources)
    assert len(snapshot["docs"]) == 3


def test_sources_fetch_publication_cards_for_own_documents(tmp_path, monkeypatch):
    from scripts import forrt_article_list as fal

    monkeypatch.setattr(fal, "records", lambda: [("Source", 3, {"title": TRACKING, "type": "FORRT document"})])

    def fetch(needed, cache):
        assert needed == {reg.PUBLICATIONS}
        return catalog()

    monkeypatch.setattr(cli, "fetch", fetch)
    cli.main(["--sources", "--fetch", "--out", str(tmp_path / "source")])
    with (tmp_path / "source/clean.csv").open() as stream:
        assert next(csv.DictReader(stream))["url"] == "https://osf.io/ad2w6"


def test_datacite_after_failed_batch_and_article_year(tmp_path, monkeypatch):
    article = {"type": "journal-article", "published": {"date-parts": [[2022]]}, "posted": {"date-parts": [[2021]]}}
    assert reg.crossref_record(article)["year"] == "2022"
    assert reg.crossref_record({"published": {"date-parts": [[None]]}})["year"] == ""

    def request(url):
        if url.startswith(reg.CROSSREF):
            raise OSError("offline")
        return {"data": {"attributes": {"doi": "10.5678/example"}}}

    monkeypatch.setattr(reg, "request", request)
    monkeypatch.setattr(reg.time, "sleep", lambda _: None)
    assert reg.fetch(["10.5678/example"], tmp_path / "cache")["10.5678/example"]["registry"] == "DataCite"


@pytest.mark.parametrize("relation", ["IsNewVersionOf", "IsPreviousVersionOf"])
def test_datacite_version_relations(relation):
    record = reg.datacite_record({"relatedIdentifiers": [{"relationType": relation, "relatedIdentifierType": "DOI",
                                                         "relatedIdentifier": "10.5678/Related"}]})
    assert record["versions"] == ["10.5678/related"]


def test_osf_family_does_not_require_base_or_split_journal():
    records = catalog()
    doi = "10.31235/osf.io/pz9jr"
    for suffix in ("_v1", "_v2"):
        records[doi + suffix] = dict(records[doi])
    journal = "10.1177/1609406920976417"
    for include_base in (True, False):
        if not include_base:
            del records[doi]
        ids = reg.work_ids(records)
        assert ids[doi + "_v1"] == ids[doi + "_v2"] == ids[journal]
    assert reg.registered(doi + "_v1", {doi: {"url": None}}) is None


def test_curation_uses_clean_publisher_doi_and_replaces_fragment(tmp_path, monkeypatch):
    from scripts import curate
    monkeypatch.setattr(cli, "load", catalog)
    path = tmp_path / "input.csv"
    doi = "10.1002/jaba.724"
    row = {"title": DOWDY, "link_to_resource": f"https://publisher.example/articles/{doi}.pdf"}
    cli.write_csv(path, [row])
    prepared, = curate.read_rows(path)
    assert prepared["doi"] == doi and prepared["title"] == catalog()[doi]["title"]
    assert reg.audit({**row, "doi": doi + "#page2"}, catalog())[1]["doi"] == doi


def author_audit(tmp_path, capsys, name="input", **change):
    """Run the release check on one row with three registered authors. Return its exit error, output and audit row."""
    doi = "10.1234/team"
    work = {"title": "Sharing materials in small teams", "authors": ["Zoë A. Müller", "Brian Nosek", "Ana Smith Jr."],
            "year": "2020", "url": "https://example.org/team"}
    cache, path, out = (tmp_path / f"{name}{end}" for end in (".json", ".csv", "-reports"))
    cache.write_text(json.dumps({doi: work}))
    cli.write_csv(path, [{"title": work["title"], "doi": doi, "creators": ", ".join(work["authors"]), "pub_year": "2020",
                          "link_to_resource": f"https://doi.org/{doi}", **change}])
    error = None
    try:
        cli.main(["--csv", str(path), "--cache", str(cache), "--out", str(out), "--check"])
    except SystemExit as err:
        error = err
    with (out / "audit.csv").open() as stream:
        row, = csv.DictReader(stream)
    with (out / "summary.csv").open() as stream:
        summary, = csv.DictReader(stream)
    assert summary["author warnings"] == str(int(bool(row["author warning"])))
    return error, capsys.readouterr().out, row, (out / "review.csv").read_text()


@pytest.mark.parametrize("creators", [
    "Brian Nosek, Ana Smith Jr., Zoë A. Müller",       # order
    "Dr. Zoe Muller, Brian A. Nosek & Ana Smith",      # title, accents, middle initials, suffix
    "Z. A. Müller; B. Nosek; A. Smith",                # initials
    "Müller, Z. A., Nosek, B., & Smith, A.",           # citation style
    "Müller, Zoë A., Nosek, Brian, Smith, Ana",        # full given names after the family name
    "Zoë Müller, Brian Nosek AND Ana Smith",           # uppercase conjunction
    "Zoë A. Müllerb, Brian Nozek, Smith Ana",          # affiliation letter, typo, family name first
])
def test_author_spelling_and_order_are_counted_warnings(tmp_path, capsys, creators):
    error, output, row, review = author_audit(tmp_path, capsys, creators=creators)
    assert error is None
    assert "0 unresolved checks, 1 author order or spelling warnings" in output
    assert row["decision"] == reg.AUTHOR_WARNING and row["author warning"]
    assert creators in review.replace('""', '"')


@pytest.mark.parametrize("creators", [
    "Zoë A. Müller, Brian Nosek",                      # missing
    "Zoë A. Müller, Brian Nosek, Ana Smith, Eve Long", # added
    "Zoë A. Müller, Brian Nosek, Eve Long",            # exchanged
    "Zoë A. Müller, Brian Nosek, Brian Nosek",         # repeated
    "Zoë A. Müller, Brian Nosek, Carl Smith",          # same family name only
    "Zoë A. Müller, Brian Nosek, Amy Smyth",           # similar family name, same initial
    "Zachary A. Müller, Brian Nosek, Ana Smith",       # same family name and initials
])
def test_missing_added_or_different_authors_still_fail(tmp_path, capsys, creators):
    error, output, row, _ = author_audit(tmp_path, capsys, creators=creators)
    assert error and "0 author order or spelling warnings" in output
    assert row["decision"] == "review: authors missing, added or different"


@pytest.mark.parametrize("creators,authors", [
    ("Carl Smith Jr.", ["Ana Smith Jr."]),                                     # suffix in common
    ("John Smith", ["Ana Smith Jr."]),
    ("Ana Smith Jr., Ana Smith Jr.", ["Ana Smith Jr.", "Carl Smith Jr."]),
    ("Carl van Grootel", ["Leonie van Grootel"]),                              # particle in common
    ("Carl Smith-Jones", ["Ana Smith-Jones"]),                                 # first half of a double name in common
    ("Carl Piñeiro Rodríguez", ["Rafael Piñeiro Rodríguez"]),
    ("Other Collaboration", ["Open Science Collaboration"]),
    ("Jane A. Smith", ["John A. Smith"]),                                      # middle initial in common
    ("SMITH, ALICE JONES, BRIAN NOSEK", ["Ana Smith", "Brian Nosek"]),         # added author in capitals
    ("Smith & A. B.", ["Ana Smith"]),                                          # two people, no comma
    ("Smith; A.", ["Ana Smith"]),
    ("Ana Smith, A. Smith", ["Ana Smith"]),
    ("Ana Smith et al.", ["Ana Smith"]),
    ("Brian Nosek, Ana Smith", ["Ana Smith"]),                                 # added author, not "Family, Given"
    ("Brian Nosek, Ana Smith, Eve Long, Carl Jones", ["Ana Smith", "Carl Jones"]),
    ("Ana Jones, Brian Smith", ["Brian Jones"]),
    ("Ana Smith / Brian Nosek", ["Ana Smith"]),                                # other separators
    ("Ana Smith\nBrian Nosek", ["Ana Smith"]),
    ("Carl Smith | Ana Jones", ["Carl Jones"]),
    ("Ana Smith Bob Brown", ["Ana Smith"]),
    ("Ana Smith et. al.", ["Ana Smith"]),
    ("Smith, A. et al.", ["Ana Smith"]),
    ("Smith, A., Long, B. et. al.", ["Ana Smith", "Brian Long"]),
    ("Smith, et al.", ["Ethan Smith"]),
    ("Smith, A., ... & Long, B.", ["Ana Smith", "Brian Long"]),
    ("Smith, A., . . . & Long, B.", ["Ana Smith", "Brian Long"]),
    ("ana smith, brian smith", ["Brian Smith"]),                               # added author in lowercase
    ("ana jones, brian smith", ["Brian Jones"]),
    ("Ana Smith Jr.", ["Ana Smith Sr."]),                                      # contradicting suffix
    ("Carl van Grootel", ["Carl de Grootel"]),
    ("Thomas J. Smith", ["John Thomas"]),                                      # given name equal to a family name
    ("Thomas Johnson", ["John Thomas"]),
    ("John Paul Smith", ["John Paul"]),
    ("Bo Wang", ["Ben Wang"]),                                                 # short names are not initials
    ("AB Smith", ["AC Smith"]),
    ("Maria Smith", ["Mario Smith"]),
    ("Anna Smith", ["Hannah Smith"]),
    ("Open Data Collaboration", ["Open Science Collaboration"]),               # contradicting middle words
    ("American Heart Association", ["American Psychological Association"]),
    ("Ana Brown-Jones", ["Ana Smith-Jones"]),
    ("李明", ["王芳"]),
    (", ;", ["Ana Smith"]),
])
def test_other_people_are_never_a_spelling_difference(creators, authors):
    assert not reg.same_authors(creators, authors)


@pytest.mark.parametrize("creators,author", [
    ("LM Bouter", "Lex M. Bouter"), ("L.M. Bouter", "Lex Bouter"), ("Chris Hartgerink", "Christopher H. J. Hartgerink"),
    ("Annayah MB Prosser", "Annayah Miranda Beatrice Prosser"), ("A. E. van ‘t Veer", "Anna Elisabeth van 't Veer"),
    ("Jörg Peters", "Jörg Ankel-Peters"), ("Emmanual Zavalis", "Emmanuel A. Zavalis"), ("van Grootel, L.", "Leonie van Grootel"),
    ("van Grootel, Leonie Maria", "Leonie Maria van Grootel"),
    ("Reginald B. Adams", "Reginald B. Adams Jr."), ("the Reporting Bias Group", "Reporting Bias Group"),
])
def test_name_forms_of_one_person(creators, author):
    assert reg.same_authors(creators, [author])


def test_long_exact_bylines_do_not_need_fuzzy_matching(monkeypatch):
    authors = [f"Given{i} Family{i}" for i in range(1000)]
    monkeypatch.setattr(reg, "same_person", lambda *args: pytest.fail("fuzzy match on an exact name"))
    assert reg.same_authors(", ".join(reversed(authors)), authors)


@pytest.mark.parametrize("change,decision", [
    ({"title": "An unrelated study of something else"}, "review: title mismatch"),
    ({"pub_year": "2019"}, "review: year conflict"),
    ({"link_to_resource": "https://doi.org/10.1234/other"}, "review: conflicting identifiers"),
    ({"pub_year": ""}, "repair"),
])
def test_author_warning_does_not_hide_a_failing_check(tmp_path, capsys, change, decision):
    error, output, row, _ = author_audit(tmp_path, capsys, creators="B. Nosek, A. Smith, Z. Müller", **change)
    assert error and "1 author order or spelling warnings" in output
    assert row["decision"] == decision


def test_registered_title_takes_precedence_over_citation_warning(tmp_path):
    doi = "10.1234/studies"
    title = "Replication of U.S. studies (2020)"
    cache = tmp_path / "cache.json"
    cache.write_text(json.dumps({doi: {"title": title, "authors": ["Ana Smith"], "year": "2020",
                                     "url": "https://example.org/studies"}}))
    path = tmp_path / "input.csv"
    cli.write_csv(path, [{"title": title, "doi": doi, "creators": "Ana Smith", "pub_year": "2020",
                          "link_to_resource": f"https://doi.org/{doi}"}])
    cli.main(["--csv", str(path), "--cache", str(cache), "--out", str(tmp_path / "reports"), "--check"])


def test_mixed_need_pdf_export_preserves_year_on_repair_and_on_verified_rows(tmp_path, monkeypatch):
    from scripts import curate

    doi = "10.1002/jaba.724"
    work = catalog()[doi]
    row = {"title": work["title"], "doi": doi, "creators": ", ".join(work["authors"]),
           "link_to_resource": f"https://doi.org/{doi}", "year": "2020"}
    path = tmp_path / "forrt_need_pdf.csv"
    cli.write_csv(path, [row, {**row, "year": ""}])
    monkeypatch.setattr(cli, "load", lambda *args: catalog())
    prepared, = curate.read_rows(path)
    assert prepared["pub_year"] == "2020"
    cli.main(["--csv", str(path), "--out", str(tmp_path / "audit")])
    with (tmp_path / "audit/clean.csv").open() as stream:
        assert list(csv.DictReader(stream)) == [row, row]


def test_lone_osf_preprint_and_registry_confirmed_alias_share_one_number():
    doi = "10.31235/osf.io/abcde"
    title = "A preprint without a journal version"
    records = {doi: {"title": title, "authors": ["Ana Smith"], "year": "2020",
                     "type": "posted-content", "url": "https://osf.io/abcde_v1"}}
    rows = [{"title": title, "doi": doi + suffix} for suffix in ("", "_v1", "_v2")]
    cli.prepare(rows, records)
    assert rows[1]["work_doi"] == doi and rows[1]["doi"] == doi + "_v1"
    assert rows[2] == {"title": title, "doi": doi + "_v2"}
    assert reg.assess(rows[1], records, reg.work_ids(records)) == ("verified", {})
    nodes = [SimpleNamespace(metadata=row, text="") for row in rows]
    html, used = ReferenceProcessor().process_markdown_with_references("A [0]. B [1]. C [2].", nodes)
    links = BeautifulSoup(html, "html.parser").select(".reference-link")
    assert [link.text for link in links] == ["[1]", "[1]", "[2]"]
    assert used == [0, 2]
    assert json.loads(links[1]["data-reference"])["url"] == "https://doi.org/" + doi + "_v1"


@pytest.mark.parametrize("kind", ["FORRT page", "FORRT Glossary", "FORRT document"])
@pytest.mark.parametrize("paper_doi", ["", "10.1234/example"])
def test_forrt_sources_do_not_inherit_paper_identity_or_excerpts(kind, paper_doi):
    from just_os.qualle import citation_metadata

    paper = {"title": "Publication bias", "doi": paper_doi, "conditions_of_use": "CC BY"}
    source = {"title": paper["title"], "material_type": kind, "link_to_resource": "https://forrt.org/entry/",
              "conditions_of_use": "CC BY"}
    rows = [paper, source, {**source, "link_to_resource": "https://forrt.org/entry"},
            {**source, "link_to_resource": "https://forrt.org/course/"}]
    passages = ["The paper describes how publication bias affects estimates in psychology.",
                "The glossary explains why publication bias can distort published findings.",
                "The glossary also describes selective reporting in systematic reviews.",
                "The course offers exercises on detecting publication bias in small studies."]
    nodes = [SimpleNamespace(metadata=m, text=t) for m, t in zip(rows, passages)]
    answer = " ".join(f"{text[:-1]} [{i}]." for i, text in enumerate(passages))
    processor = ReferenceProcessor()
    html, used = processor.process_markdown_with_references(answer, nodes)
    assert used == [0, 1, 3]
    links = BeautifulSoup(html, "html.parser").select(".reference-link")
    assert [a.text for a in links] == ["[1]", "[2]", "[2]", "[3]"]
    assert json.loads(links[1]["data-reference"])["url"] == source["link_to_resource"]
    entries = processor.reference_list(nodes, used, {2}, answer)
    assert [entry["unverified"] for entry in entries] == [False, True, False]
    assert [entry["snippet"] for entry in entries] == [passages[i] for i in used]
    snapshot = processor.build_paper_snapshot(answer, nodes, used, {2}, entries)
    assert len(snapshot["docs"]) == 3
    assert snapshot["chunks"]["1"]["doc_key"] == snapshot["chunks"]["2"]["doc_key"]
    assert all("work_doi" not in meta for meta in citation_metadata(nodes))
    # A FORRT record with an identifier must not become a candidate for a DOI-less paper either.
    nodes[0].metadata = {**paper, "doi": ""}
    nodes[1].metadata = {**source, "doi": "10.1234/doc"}
    assert "work_doi" not in citation_metadata(nodes)[0]


@pytest.mark.parametrize("paper_doi", ["", "10.1017/s0140525x20001685"])
def test_live_page_nodes_preserve_distinct_urls_and_do_not_inherit_paper_quotes(paper_doi):
    from just_os.qualle import citation_metadata, page_nodes

    title = "The Generalizability Crisis"
    url = "https://forrt.org/neurodiversity-lessonbank/generalizability/"
    other = "https://forrt.org/course/generalizability/"
    pages = page_nodes([{"title": title, "url": link, "date": "2024-01-01", "text": "Live page text."}
                        for link in (url, other, url.rstrip("/"))])
    paper = SimpleNamespace(metadata={"title": title, "doi": paper_doi, "conditions_of_use": "CC BY"},
                            text="The research paper describes the limits of generalizability in psychology.")
    nodes = [pages[0], paper, *pages[1:]]
    answer = "First lesson [0]. The research paper describes the limits of generalizability in psychology [1]. Course [2]. Lesson [3]."
    processor = ReferenceProcessor()
    html, used = processor.process_markdown_with_references(answer, nodes)
    assert used == [0, 1, 2]
    assert all("work_doi" not in meta for meta in citation_metadata(nodes))
    links = BeautifulSoup(html, "html.parser").select(".reference-link")
    assert [a.text for a in links] == ["[1]", "[2]", "[3]", "[1]"]
    assert [json.loads(a["data-reference"])["text"] for a in links] == ["", paper.text, "", ""]
    entries = processor.reference_list(nodes, used, answer=answer)
    assert [entries[i]["url"] for i in (0, 2)] == [url, other]
    assert [entry["snippet"] for entry in entries] == ["", paper.text, ""]
    snapshot = processor.build_paper_snapshot(answer, nodes, used, frozenset(), entries)
    assert len(snapshot["docs"]) == 3
    assert snapshot["chunks"]["0"]["doc_key"] == snapshot["chunks"]["3"]["doc_key"]
    assert processor.references_from_nodes(nodes).count(title) == 3


def test_live_and_stored_copy_of_one_page_keep_their_own_quotation_permissions():
    from just_os.qualle import page_nodes

    url = "https://forrt.org/awop/"
    live, = page_nodes([{"title": "Academic Wheel of Privilege", "url": url, "text": "Live page text."}])
    stored = SimpleNamespace(metadata={"title": "AWoP", "link_to_resource": url, "material_type": "FORRT page"},
                             text="The stored page explains how the academic wheel of privilege works.")
    processor = ReferenceProcessor()
    html, used = processor.process_markdown_with_references("Live [0]. Stored [1].", [live, stored])
    assert used == [0]
    links = BeautifulSoup(html, "html.parser").select(".reference-link")
    assert [json.loads(a["data-reference"])["text"] for a in links] == ["", stored.text]
    assert reg.audit(live.metadata, {}) == ("web page", {})


@pytest.mark.parametrize("stored", [False, True])
def test_catalogue_and_page_index_overlaps_share_one_source_in_both_orders(stored):
    from pathlib import Path

    from just_os.qualle import page_nodes
    from just_os.references import normalize_url

    data = Path(__file__).resolve().parents[1] / "data"
    pages = {normalize_url(p["url"]): p for p in json.loads((data / "indexes/forrt_pages/index.json").read_text())}
    processor = ReferenceProcessor()
    answer = "Catalogue or page [0][1]. First [0]. Second [1]."
    overlaps = 0
    with (data / "lists/resources/forrt_sheet1_261111.csv").open() as stream:
        for row in csv.DictReader(stream):
            url = next(v for k, v in row.items() if k.startswith("URL/DOI"))
            page = pages.get(normalize_url(url))
            if not page or row["Exclude"].strip() or row["DOI"].strip():
                continue
            overlaps += 1
            resource = SimpleNamespace(text=row["Abstract"], metadata={
                "title": row["Title"], "link_to_resource": url, "creators": row["Provider/Creators"],
                "material_type": next(v for k, v in row.items() if k.startswith("Material Type")).strip(),
                "conditions_of_use": row["Conditions of Use"]})
            copy, = page_nodes([{**page, "text": page["summary"]}])
            if stored:
                copy.metadata["material_type"] = "FORRT page"
            for nodes in ([resource, copy], [copy, resource]):
                html, used = processor.process_markdown_with_references(answer, nodes)
                assert used == [0], url
                entries = processor.reference_list(nodes, used, answer=answer)
                assert entries == processor.reference_list(nodes, answer=answer)
                assert [normalize_url(e["url"]) for e in entries] == [normalize_url(url)]
                assert len(processor.references_from_nodes(nodes).splitlines()) == 1
                snapshot = processor.build_paper_snapshot(answer, nodes, used, frozenset(), entries)
                assert len(snapshot["docs"]) == 1
                assert snapshot["chunks"]["0"]["doc_key"] == snapshot["chunks"]["1"]["doc_key"]
                replay, _, refs, _, _ = processor.render_from_snapshot(answer, snapshot)
                assert refs == entries
                for output in (html, replay):
                    links = BeautifulSoup(output, "html.parser").select(".reference-link")
                    assert [a.text for a in links] == ["[1]", "[1]", "[1]"]
                    assert [json.loads(a["data-reference"])["title"] for a in links] == [
                        nodes[i].metadata["title"] for i in (1, 0, 1)]
    assert overlaps > 0


def test_catalogue_page_identity_respects_identifiers_url_components_and_glossary_terms():
    from just_os.qualle import citation_keys

    url = "https://atlas.forrt.org/paper/10.1234/example"
    resource = {"title": "Example", "link_to_resource": url, "material_type": "Reading, Article"}
    assert reg.identifiers(resource) == []
    glossary = {**resource, "material_type": "FORRT Glossary"}
    rows = [resource, {**resource, "material_type": "FORRT page", "link_to_resource": url + "/"},
            {**resource, "doi": "10.1234/example"}, {**resource, "doi": "10.1234/other"},
            {**resource, "work_doi": "10.1234/group"}, glossary, {**glossary, "title": "Other term"},
            *[{**resource, "link_to_resource": url + suffix} for suffix in ("?id=A", "?id=a", "#A", "#a")],
            {"title": "Example", "link_to_resource": "https://notforrt.org/paper"}]
    keys = citation_keys([SimpleNamespace(metadata=row) for row in rows])
    assert keys[0] == keys[1]
    assert len(set(keys)) == len(rows) - 1
    # A single matching DOI cannot absorb the resource via title fallback.
    assert len(set(citation_keys([SimpleNamespace(metadata=m) for m in (resource, rows[2])]))) == 2


def test_catalogue_and_page_copies_do_not_share_quotation_rights():
    from just_os.qualle import page_nodes

    url = "https://forrt.org/course/"
    text = "The course describes how to teach reproducibility in psychology."
    resource = SimpleNamespace(text=text, metadata={"title": "Course", "link_to_resource": url,
                                                   "material_type": "Reading", "conditions_of_use": "CC BY-NC"})
    live, = page_nodes([{"title": "Course", "url": url, "text": text}])
    stored = SimpleNamespace(text="The stored page describes how to teach reproducibility in psychology.",
                             metadata={"title": "Course", "link_to_resource": url, "material_type": "FORRT page"})
    processor = ReferenceProcessor()
    for nodes in ([resource, live], [resource, live, stored], [stored, live, resource]):
        answer = " ".join(f"{node.text[:-1]} [{i}]." for i, node in enumerate(nodes))
        html, used = processor.process_markdown_with_references(answer, nodes)
        assert used == [0]
        links = BeautifulSoup(html, "html.parser").select(".reference-link")
        assert [json.loads(a["data-reference"])["text"] for a in links] == [
            stored.text if n is stored else "" for n in nodes]
        entry, = processor.reference_list(nodes, used, {1}, answer)
        assert entry["snippet"] == (stored.text if stored in nodes else "")
        assert entry["unverified"]


def test_answers_numbered_by_title_alone_are_not_replayed_from_the_cache(monkeypatch):
    from just_os import answer_cache
    from test_answer_cache import cache

    current = cache()
    with monkeypatch.context() as previous:
        previous.setattr(answer_cache, "CACHE_VERSION", 3)
        current.store("What is open data?", {"message": "Merged [1]"}, "Merged [1]")
        assert current.lookup("What is open data?") is not None
    assert current.lookup("What is open data?") is None


def test_article_list_keeps_a_forrt_page_apart_from_the_paper_its_address_names(tmp_path, monkeypatch):
    from config import settings
    from scripts import forrt_article_list as fal

    page = "https://atlas.forrt.org/paper/10.1234/example"
    rows = [("ORxD", 2, {"title": "Replications of Example", "url": page, "doi": page}),
            ("Publications", 3, {"title": "Example", "url": "", "doi": "10.1234/example"}),
            ("FORRT DB 2.0", 4, {"title": "Preprint", "doi": "10.1101/2022.12.15.1v1#p-5",
                                 "url": "https://www.medrxiv.org/content/10.1101/2022.12.15.1v1#p-5"})]
    assert sorted(item.get("doi", "") for item in fal.merge(rows).values()) == ["", "10.1101/2022.12.15.1v1", "10.1234/example"]

    node = {"__data__": {"metadata": {"title": "Replications of Example", "doi": "", "link_to_resource": page}}}
    (tmp_path / "docstore.json").write_text(json.dumps({"docstore/data": {"1": node}}))
    monkeypatch.setattr(settings, "VECTOR_STORE", str(tmp_path))
    monkeypatch.setattr(fal, "CURATION", tmp_path)
    (tmp_path / "data/lists/resources").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "data/lists/resources/cluster_pdf_metadata.csv").write_text("doi,title,file\n")
    (tmp_path / "docs/indexed_documents.csv").write_text("doi,title,pdf_path\n")
    monkeypatch.chdir(tmp_path)
    index, _, kinds, _, _ = fal.have()
    assert "10.1234/example" not in index and "10.1234/example" not in kinds


def test_named_glossary_terms_without_their_own_page_keep_separate_citations():
    from just_os.qualle import citation_keys, page_nodes

    landing = "https://forrt.org/glossary/german/"
    preprint, data = (f"{t} (FORRT Glossary, German)" for t in ("Vorabdruck [Preprint]", "Offene Daten [Open data]"))
    pages = [(preprint, landing), (data, landing), (preprint, landing.rstrip("/")),
             ("Glossar", landing), ("FORRT glossary in German", landing),
             (preprint, landing + "preprint/"), ("Vorabdruck", landing + "preprint/")]
    keys = citation_keys(page_nodes([{"title": t, "url": u, "text": "Definition"} for t, u in pages]))
    assert keys[0] == keys[2] != keys[1]
    # A page under two titles is one source: the landing page itself, and an entry with its own page
    assert keys[3] == keys[4] and keys[5] == keys[6]
    assert len(set(keys)) == 4


@pytest.mark.parametrize("discuss", [False, True])
def test_follow_ups_keep_glossary_terms_on_one_landing_page_apart(discuss):
    from just_os.qualle import prior_sources

    landing = "https://forrt.org/glossary/german/"
    titles = [f"{t} (FORRT Glossary, German)" for t in ("Vorabdruck [Preprint]", "Offene Daten [Open data]")]
    pages = {"1": {"title": titles[0], "url": landing}, "2": {"title": titles[1], "url": landing},
             "3": {"title": "Glossar", "url": landing}, "4": {"title": "Glossary", "url": landing}}
    answer = {"content": "First [1]. Second [2]. Both [3]. All [4].", "citations": {"kind": "forrt", "pages": pages}}
    refs, _, _, saved = prior_sources(answer, discuss=discuss)
    assert [r["title"] for r in refs] == [*titles, "Glossar"]
    assert saved["source_context"]["answer"] == "First [1]. Second [2]. Both [3]. All [3]."
