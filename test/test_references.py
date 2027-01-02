import json
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from just_os import qualle, references
from just_os.references import (
    document_key,
    load_publication_years,
    normalize_doi,
    passage_allowed,
    publication_year,
    reference_url,
)


# --- R2: normalize_doi


@pytest.mark.parametrize(
    "raw, doi",
    [
        ("https://dx.doi.org/10.2139/ssrn.3796813", "10.2139/ssrn.3796813"),
        ("https://doi.org/10.1037/a0021524.", "10.1037/a0021524"),
        ("doi:10.1016/S0140-6736(15)60696-1", "10.1016/s0140-6736(15)60696-1"),
        ("(see 10.1000/xyz123).", "10.1000/xyz123"),
        ("https://doi.org/10.1002%2Fpsp4.12345;", "10.1002/psp4.12345"),
        ("10.1177/2515245918770963 ", "10.1177/2515245918770963"),
        ("https://osf.io/abcd/", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_doi(raw, doi):
    assert normalize_doi(raw) == doi


def test_reference_url_prefers_doi_and_blocks_javascript():
    assert reference_url({"link_to_resource": "https://dx.doi.org/10.1234/abc."}) == "https://doi.org/10.1234/abc"
    assert reference_url({"doi": "10.1234/x", "link_to_resource": "https://example.org"}) == "https://doi.org/10.1234/x"
    assert reference_url({"link_to_resource": "https://osf.io/abcd/"}) == "https://osf.io/abcd/"
    assert reference_url({"link_to_resource": "javascript:alert(1)"}) is None


# --- R5: passage only for open licences


@pytest.mark.parametrize(
    "licence, allowed",
    [
        ("CC BY", True),
        ("cc-by", True),
        ("Creative Commons Attribution 4.0 International", True),
        ("CC0", True),
        ("Public Domain", True),
        ("CC BY-NC-ND", False),
        ("CC BY-NC", False),
        ("I don't see any of these", False),
        ("FORRT cluster PDF (open access)", False),  # free to read is not free to quote
        ("public-domain", True),  # OpenAlex spelling
        ("other-oa", False),
        ("cc-by-nc-sa", False),
        ("Not open access (Unpaywall)", False),
        ("", False),
        (None, False),
    ],
)
def test_passage_allowed(licence, allowed):
    assert passage_allowed(licence) is allowed


# --- R1: publication year, never the form time stamp


def test_publication_year(tmp_path):
    table = tmp_path / "years.csv"
    table.write_text("doi,year\n10.1234/ABC,2019\n", encoding="utf-8")
    years = load_publication_years(str(table))
    assert publication_year({"doi": "10.1234/abc", "timestamp": "12/18/2023 17:12:02"}, years) == "2019"
    assert publication_year({"link_to_resource": "https://doi.org/10.1234/abc"}, years) == "2019"
    assert publication_year({"doi": "10.9999/unknown"}, years) == "n.d."
    assert publication_year({"timestamp": "12/18/2023 17:12:02"}, years) == "n.d."
    assert publication_year({"pub_year": 2021}, years) == "2021"
    assert load_publication_years(str(tmp_path / "missing.csv")) == {}


# --- R3: one reference per paper


def chunk(title, doi, text="passage", licence="CC BY"):
    return SimpleNamespace(
        text=text,
        metadata={
            "title": title,
            "creators": "Author",
            "timestamp": "12/18/2023 17:12:02",
            "doi": doi,
            "link_to_resource": f"https://dx.doi.org/{doi}",
            "conditions_of_use": licence,
        },
    )


def links(html):
    return [
        (a.text, json.loads(a["data-reference"]))
        for a in BeautifulSoup(html, "html.parser").find_all("a", class_="reference-link")
    ]


def test_chunks_of_one_paper_share_one_number():
    nodes = [chunk("Manual", "10.1234/m", "first"), chunk("Other", "10.1234/o"), chunk("Manual", "10.1234/m", "second")]
    processor = qualle.ReferenceProcessor({"10.1234/m": "2020"})

    html, used = processor.process_markdown_with_references("A [0]. B [2]. C [1].", nodes)

    found = links(html)
    assert [text for text, _ in found] == ["[1]", "[1]", "[2]"]
    # each citation keeps the passage of its own chunk
    assert [data["text"] for _, data in found][:2] == ["first", "second"]
    sources = processor.references_from_nodes(nodes, used)
    assert sources.count("Manual") == 1
    assert sources.splitlines() == [
        "[1] Author (2020). Manual. https://doi.org/10.1234/m",
        "[2] Author (n.d.). Other. https://doi.org/10.1234/o",
    ]


def test_source_list_without_citations_lists_each_paper_once():
    nodes = [chunk("Manual", "10.1234/m"), chunk("Manual", "10.1234/m")]
    assert qualle.ReferenceProcessor().references_from_nodes(nodes).count("Manual") == 1


def test_answer_without_citations_has_no_sources():
    # A refusal cites nothing: [] means "no sources", only None means "list every paper"
    nodes = [chunk("Manual", "10.1234/m"), chunk("Other", "10.1234/o")]
    processor = qualle.ReferenceProcessor()
    assert processor.references_from_nodes(nodes, []) == ""
    assert processor.reference_list(nodes, []) == []


def test_tooltip_hides_passage_for_closed_licence_and_never_shows_timestamp():
    nodes = [chunk("Closed", "10.1234/c", "secret passage", licence="I don't see any of these")]
    html, _ = qualle.ReferenceProcessor().process_markdown_with_references("X [0].", nodes)
    data = links(html)[0][1]
    assert data["text"] == ""
    assert data["year"] == "n.d."
    assert data["url"] == "https://doi.org/10.1234/c"


def test_document_key_falls_back_to_title():
    assert document_key({"title": "A Paper!"}) == document_key({"title": "a paper"})


def test_dict_valued_metadata_is_unwrapped():
    broken = SimpleNamespace(
        text="t",
        metadata={"title": {"abc": "Adapting open science"}, "creators": {"abc": "Petersen"},
                  "doi": {"abc": "10.1002/icd.2315"}, "conditions_of_use": {"abc": "CC BY"}},
    )
    line = qualle.ReferenceProcessor({"10.1002/icd.2315": "2022"}).references_from_nodes([broken])
    assert line == "[1] Petersen (2022). Adapting open science. https://doi.org/10.1002/icd.2315"


def test_short_authors():
    from just_os.references import short_authors
    assert short_authors("Benjamin Le") == "Benjamin Le"
    assert short_authors("Robert T. Thibault, Olavo B. Amaral, Felipe Argolo") == "Robert T. Thibault et al."
    assert short_authors("Bartscherer, S. F., & Reinhart, M.") == "Bartscherer et al."


def test_reference_list_is_structured_and_deduplicated():
    nodes = [chunk("Manual", "10.1234/m", "first"), chunk("Manual", "10.1234/m", "second"), chunk("Other", "10.1234/o")]
    entries = qualle.ReferenceProcessor({"10.1234/m": "2020"}).reference_list(nodes, None, {2})
    assert [(e["number"], e["title"], e["year"], e["unverified"]) for e in entries] == [(1, "Manual", "2020", False), (2, "Other", "n.d.", True)]
    assert entries[0]["url"] == "https://doi.org/10.1234/m"


def test_preprint_and_journal_version_share_a_number_and_repeats_collapse():
    nodes = [chunk("What is replication?", "10.1371/journal.pbio.3000691", "journal"),
             SimpleNamespace(text="preprint", metadata={"title": "What is Replication?", "creators": "Nosek",
                                                         "link_to_resource": "https://osf.io/preprints/metaarxiv/u4g6t/"}),
             chunk("Other", "10.1234/o")]
    processor = qualle.ReferenceProcessor()
    html, used = processor.process_markdown_with_references("A [0][1]. B [2]. C [1].", nodes)
    assert [text for text, _ in links(html)] == ["[1]", "[2]", "[1]"]  # "[1][1]" became "[1]"
    assert [e["title"] for e in processor.reference_list(nodes, used)] == ["What is replication?", "Other"]


def test_markdown_tables_render_as_tables():
    answer = "Criteria:\n\n| Criterion | Why |\n|---|---|\n| Theory | it matters [0] |\n"
    html, _ = qualle.ReferenceProcessor().process_markdown_with_references(answer, [chunk("T", "10.1/t")])
    table = BeautifulSoup(html, "html.parser").find("table")
    assert table is not None and len(table.find_all("tr")) == 2
    assert table.find("a", class_="reference-link")  # citations inside cells still link


# --- snippet under each source


def test_best_snippet_picks_the_sentence_that_matches_the_claim():
    from just_os.references import best_snippet
    passage = ("## Methods\nWe surveyed researchers in three countries about their habits. "
               "Preregistration reduced questionable research practices by a third in our sample. "
               "Funding came from the **NWO**.")
    assert best_snippet("Preregistration reduces questionable research practices", passage) == (
        "Preregistration reduced questionable research practices by a third in our sample.")
    long = "Open data " * 60 + "."
    assert best_snippet("Open data", long).endswith(" …")  # long text is cut
    assert len(best_snippet("Open data", long)) <= 302


def test_broken_quotes_are_cleaned_or_withheld():
    from just_os.references import best_snippet
    # the converter's link debris from the screenshot of 12 Nov: withheld (starts mid-sentence)
    debris = "\\(2021\\]( page-7-27); for further discussion on which studies deserve replication attempts see [Heirene,]( page-7-26) [2021\\]( page-7-26)."
    assert best_snippet("which studies deserve replication", debris) == ""
    # links and anchors are cleaned when the sentence itself is fine
    linked = "Replication attempts should target studies with high [theoretical value]( page-3-2) and uncertain results."
    assert best_snippet("which studies to replicate", linked) == (
        "Replication attempts should target studies with high theoretical value and uncertain results.")
    # a row of numbers is not a quote
    assert best_snippet("effect sizes", "Table 2. 0.31 0.12 0.45 0.08 0.22 0.19 0.33 0.27 0.41 0.05 0.16 (n = 120).") == ""


def test_reference_list_snippet_follows_the_cited_chunk_and_the_licence():
    nodes = [
        chunk("Open", "10.1234/o", "Open data makes results easier to check for other researchers. Unrelated closing words here."),
        chunk("Closed", "10.1234/c", "Data sharing is common in genetics research nowadays.", licence="CC BY-NC-ND"),
    ]
    answer = "Open data helps others check results [0]. Sharing is common [1]."
    entries = qualle.ReferenceProcessor().reference_list(nodes, [0, 1], answer=answer)
    assert entries[0]["snippet"] == "Open data makes results easier to check for other researchers."
    assert entries[1]["snippet"] == ""  # licence does not allow showing a passage
    assert qualle.ReferenceProcessor().reference_list(nodes, [0])[0]["snippet"] == ""  # no answer, no snippet


@pytest.mark.parametrize("header", [
    "#### **Keywords**\n\nReplication; false positives; researcher flexibility; selective reporting\n\n"
    "Received: 1 May 2020; accepted: 2 June 2020\n\n# **Introduction**",
    "Keywords: Replication; false positives; researcher flexibility; selective reporting.",
    "Keywords: Open Science; U.S. Replication; Selective reporting; False positives; Preregistration.",
    "**Keywords**: Replication; false positives; selective reporting.",
    "**Keywords** Replication · False positives · Selective reporting.",
    "1 Department of Psychology, University of Example, City, Country.",
    "¹,² Department of Psychology, University of Example, City, Country.",
    "<sup>1,2</sup>Department of Psychology, University of Example, City, Country.",
    "1. Department of Psychology, University of Example, City, Country.",
    "A Department of Psychology, University of Example, City, Country.",
    "department of psychology, university of example, city, country.",
    "Replication and Selective Reporting: Why Do Studies Fail?\nA Meta-Analysis of Empirical Studies\n"
    "Alice Smith<sup>a</sup> and Bob Jones<sup>b</sup>\n<sup>a</sup> Department of Psychology\nAbstract",
    "Why Do Replication Studies Produce False Positives in Selective Reporting?\n"
    "Alice Smith<sup>1*</sup> and Bob Jones<sup>1,a</sup>\nDepartment of Psychology\nAbstract",
    "Why Do Replication Studies Produce False Positives in Selective Reporting?\n"
    "Alice M. Smith<sup>1</sup> and Bob Jones<sup>2</sup>\nCarol White, David Brown\n"
    "Department of Psychology, University of Example.\nAccepted: 1 May 2020\nAbstract",
    "# **Replication and False Positives in Selective Reporting**\n\n"
    "**Alice Smith[a](https://orcid.org/0000)1 · Bob Jones<sup>2</sup>**\n\n"
    "Accepted: 1 May 2020 / Published online: 2 June 2020 © The Authors\n\n# **Abstract**",
    "Replication and False Positives in Selective Reporting\nAlice Smith and Bob Jones\n"
    "Department of Psychology, University of Example.\nAbstract",
])
def test_snippets_skip_front_matter_even_when_it_matches_the_claim(header):
    from just_os.references import best_snippet

    claim = "Replication, false positives and selective reporting"
    evidence = "Selective reporting increased false positives in our simulations."
    assert best_snippet(claim, header) == ""
    passage = f"{header}\nWe simulated experiments under the null hypothesis. {evidence}"
    assert best_snippet(claim, passage) == evidence
    node = chunk("Reporting", "10.1234/r", passage)
    assert qualle.ReferenceProcessor().reference_data(node)["text"] == (
        "We simulated experiments under the null hypothesis. " + evidence)


def test_snippet_keeps_prose_after_inline_keywords_and_preserves_comparisons():
    from just_os.references import best_snippet

    evidence = "The researchers retained participants with scores > 10 on the first test."
    assert best_snippet("scores", "Keywords: scoring; participants; tests. " + evidence) == evidence
    assert best_snippet("scores", evidence.replace(" > ", "\n> ")) == evidence
    assert best_snippet("scores", "Keywords: scoring; participants; tests.\n" + evidence[:-1]) == ""


def test_flattened_keywords_after_prose_cannot_win_the_quote():
    from just_os.references import best_snippet

    claim = "Selective reporting and questionable research practices"
    keywords = "Keywords: selective reporting; questionable research practices."
    evidence = "Selective reporting increased false positives in our simulations."
    assert best_snippet(claim, f"{evidence} {keywords}") == evidence
    assert best_snippet(claim, f"We tested three methods. {keywords}") == ""


@pytest.mark.parametrize("prefix", [
    "Keywords: methods;\nStatistics; replication; selective reporting.\n\n",
    "#### **Keywords**\n\nMethods; statistics;\nReplication; selective reporting; false positives\n\n",
    "Keywords: methods;\nStatistics; replication; selective reporting. ",
    "Keywords: methods; scoring\n",
    "**Keywords** Peer review · Research funding · Grant proposal ## **Introduction** ",
    "**Introduction**\n",
    "**1. Introduction**\n",
    "## 1. Introduction\n",
    "## **1. Introduction**\n",
    "## **1. Overview** ",
    "## **1.1 Overview** ",
    "### **2. Findings from our survey**.\n",
    "## **1.** **Replication and False Positives in Selective Reporting**\n",
    "## **Study 1:** Replication and Selective Reporting\n",
    "## 1. Replication and False Positives in Selective Reporting.\n",
    "## Why Do Studies Fail? A Meta-Analysis\n",
    "#### **Schlüsselwörter:** Forschung, Methodik, Evaluation, Daten, Ethik.\n",
    "#### **Palabras clave**\n\nReplicación; metodología; investigación; datos.\n",
    "Schlüsselwörter: Forschung, Methodik,\nEvaluation, Daten, Ethik\n",
    "**Competing interests:** The authors declare that they have no competing interests.\n",
    "Competing interests. The authors declare no competing interests. ",
    "Conflict of interest statement: The authors declare no competing interests.\n",
    "Declaration of competing interests: The authors declare no competing interests.\n",
    "Competing interests: The authors declare none.\n",
    "**The authors declare no competing interests.** ",
    "Disclosure statement: No potential conflict of interest was reported by the authors.\n",
    "Keywords: Open science; J. Cohen; power analysis; selective reporting.\n",
    "Topics: open data, preregistration, replication,\nselective reporting, statistics.\n",
    "Topics: open data, preregistration, replication,\n",
    "Alice A. Example [ORCID](https://orcid.org/0000-0000-0000-0000)\n",
    "Alice Smith,<sup>1</sup> [ORCID](https://orcid.org/0000-0000-0000-0000)\n",
    "Methods\n",
    "> ",
])
def test_paragraph_boundaries_in_sources_and_popovers(prefix):
    from just_os.references import best_snippet

    evidence = "The researchers retained participants with scores > 10 on the first test."
    passage = prefix + evidence
    assert best_snippet("replication selective reporting scores", passage) == ""
    assert best_snippet("The replication retained participants with high scores.", passage) == evidence
    node = chunk("Test scores", "10.1234/s", passage)
    assert qualle.ReferenceProcessor().reference_data(node)["text"] == evidence


@pytest.mark.parametrize("marker", ["<sup>30,31</sup>", "<sup 30,31</sup"])
def test_superscripts_in_sources_and_popovers_preserve_the_cited_numbers(marker):
    sentence = f"The replication project{marker} gave students experience analysing real data."
    context = "All students worked in groups during the course."
    nodes = [chunk("Teaching", "10.1234/t", f"## Results\n{sentence} {context}")]
    answer = "Students gained experience analysing real data [0]."
    processor = qualle.ReferenceProcessor()
    html, used = processor.process_markdown_with_references(answer, nodes)
    cleaned = sentence.replace(marker, "³⁰,³¹")
    assert processor.reference_list(nodes, used, answer=answer)[0]["snippet"] == cleaned
    assert links(html)[0][1]["text"] == f"{cleaned} {context}"


def test_metadata_only_and_restricted_sources_have_no_quote():
    processor = qualle.ReferenceProcessor()
    keywords = "Keywords: Replication; open data; selective reporting; data analysis."
    evidence = "Open data helped researchers reproduce the original analysis."
    nodes = [
        chunk("Index terms", "10.1234/k", keywords),
        chunk("Restricted", "10.1234/r", f"{keywords}\n{evidence}", licence="CC BY-ND"),
    ]
    answer = "Open data helps with replication [0][1]."
    html, used = processor.process_markdown_with_references(answer, nodes)
    assert [entry["snippet"] for entry in processor.reference_list(nodes, used, answer=answer)] == ["", ""]
    assert [data["text"] for _, data in links(html)] == ["No readable passage is available.", ""]


def test_numbered_findings_can_start_with_a_circled_number_but_not_a_stray_citation():
    from just_os.references import best_snippet

    finding = "Sharing materials enables independent verification."
    for number in ("1", "①", "⑩"):
        assert best_snippet("sharing materials", f"{number} {finding}") == f"{number} {finding}"
    assert best_snippet("sharing materials", f"¹ {finding}") == ""


@pytest.mark.parametrize(("numbers", "raised"), [
    ("2,3", "²,³"), ("+30", "⁺³⁰"), ("-30", "⁻³⁰"), ("7 8", "⁷ ⁸"),
])
def test_snippet_splits_after_sentence_final_citations(numbers, raised):
    from just_os.references import best_snippet

    passage = ("Open data improves verification across studies. <sup>1</sup> "
               f"Preregistration reduces selective reporting in experiments.<sup>{numbers}</sup>")
    assert best_snippet("open data", passage) == "Open data improves verification across studies. ¹"
    assert best_snippet("selective reporting", passage) == f"Preregistration reduces selective reporting in experiments.{raised}"


@pytest.mark.parametrize("prose", [
    "In this study, we tested whether\npreregistration reduces selective reporting.",
    "Analysis plans limit flexibility; however, researchers must report all analyses.",
    "Preregistration, open data, and open materials\nimprove the credibility of empirical findings.",
    "A school of thought in metascience argues for sharing all research materials.",
    "In metascience, there is\na school of thought that argues for sharing all research materials.",
    "A Department of Health report showed that open data improves independent verification.",
    "A school of thought, however, argues for sharing all research materials openly.",
    "A Department of Health report, published in 2021, showed that open data improves verification.",
    "Note: in 2020, for example,\nwe tested whether preregistration reduces selective reporting.",
    "The survey was funded by the\nDepartment of Education and tested open data practices across schools.",
])
@pytest.mark.parametrize("header", ["Keywords: methods; scoring", "**Keywords: methods; scoring.**"])
def test_wrapped_prose_after_keywords(header, prose):
    from just_os.references import best_snippet

    passage = f"{header}\n{prose}"
    expected = prose.replace("\n", " ")
    assert best_snippet(prose, passage) == expected
    node = chunk("Methods", "10.1234/m", passage)
    assert qualle.ReferenceProcessor().reference_data(node)["text"] == expected


def test_blockquote_paragraph_separator():
    from just_os.references import best_snippet

    evidence = "Open data improves verification across laboratories."
    passage = f"> We surveyed researchers in three countries about their habits.\n>\n> {evidence}"
    assert best_snippet("open data", passage) == evidence


@pytest.mark.parametrize("prose", [
    "Researchers can register an identifier at https://orcid.org/ and link it to open datasets.",
    "Unlike traditional copyright (© All Rights Reserved), a CC BY licence permits reuse with attribution.",
    "Keywords such as replication, preregistration, and open data were used to search PsycINFO.",
    "Summary (FORRT): Preregistration reduces researcher degrees of freedom.",
])
def test_prose_before_an_abstract_survives_in_snippets_and_popovers(prose):
    from just_os.references import best_snippet

    abstract = "We tested three interventions across five hundred laboratories."
    passage = f"{prose}\n\nAbstract: {abstract}"
    assert best_snippet(prose, passage) == prose
    assert best_snippet("interventions", passage) == abstract
    node = chunk("Article", "10.1234/a", passage)
    assert qualle.ReferenceProcessor().reference_data(node)["text"] == f"{prose}\n\n{abstract}"


def test_title_and_byline_after_summary_do_not_displace_it():
    from just_os.references import best_snippet

    summary = "Summary (FORRT): Sharing data helps independent groups check findings."
    abstract = "We surveyed researchers across three laboratories."
    passage = f"{summary}\nOpen Data and Replication\nAlice M. Smith and Bob Jones\nAbstract\n{abstract}"
    assert best_snippet("sharing data", passage) == summary
    node = chunk("Open Data and Replication", "10.1234/o", passage)
    assert qualle.ReferenceProcessor().reference_data(node)["text"] == f"{summary}\n\n{abstract}"


@pytest.mark.parametrize(("claim", "passage"), [
    ("Publication bias in replication studies", "An unrelated laboratory compared four distinct species of bumblebees."),
    ("The researchers in this study found evidence of bias.", "The researchers in this study found wild birds at sunrise."),
    ("Forschung und Methodik", "Schlüsselwörter: Forschung, Methodik, Evaluation, Daten, Ethik."),
    ("métodos de replicación", "Palabras clave: métodos, replicación, reproducibilidad, validez."),
    ("publication bias", "Mots clés : publication bias, selective reporting, open science."),
    ("Researchers should disclose competing interests.", "The authors declare that they have no competing interests."),
    ("Research funding and conflicts of interest", "No conflicts of interest were reported by the authors."),
])
def test_abstain_without_evidence_even_for_fluent_text_and_matching_labels(claim, passage):
    from just_os.references import best_snippet

    assert best_snippet(claim, passage) == ""


@pytest.mark.parametrize(("claim", "evidence"), [
    ("errors fell", "Results: speed improved, errors fell, and trust grew."),
    ("usability increased", "Results: trust, satisfaction, and usability increased."),
    ("sharing materials", "Results: Participants shared data, code, and materials."),
    ("preregistration reduces bias", "Summary (FORRT): Preregistration reduces bias, noise, and error."),
    ("conflicts of interest", "Reviewers with conflicts of interest were more likely to recommend publication."),
    ("sesgo de publicación", "El sesgo de publicación distorsiona la estimación del efecto."),
    ("开放数据", "开放数据允许其他研究人员独立验证研究结果。"),
    ("Replikation", "Replication studies test whether the original finding recurs."),
    ("replication attempts", "Smith et al. (2019) described several replication attempts (Jones, 2020; Lee, 2021)."),
])
def test_evidence_survives_multilingual_labels_and_disclosures(claim, evidence):
    from just_os.references import best_snippet

    passage = ("Palabras clave: métodos, replicación, reproducibilidad, validez.\n"
               "The authors declare no conflicts of interest. " + evidence)
    assert best_snippet(claim, passage) == evidence


@pytest.mark.parametrize("name", ["Offene Daten", "Open data (Offene Daten)"])
def test_reference_list_matches_translated_glossary_concepts_without_changing_the_quote(name):
    english = "Open data allows independent teams to check the original findings."
    article = chunk("Sharing", "10.1234/s", "The study ran for two years in several cities. " + english)
    closed = chunk("Restricted", "10.1234/c", english, licence="CC BY-NC")
    term = SimpleNamespace(text="# Offene Daten", metadata={
        "title": "Offene Daten [Open Data] (FORRT Glossary, German)",
        "material_type": "FORRT Glossary", "en_title": "Open Data", "language": "german",
    })
    processor = qualle.ReferenceProcessor()
    processor.set_glossary_terms(qualle.glossary_entries({"de": term}))
    answer = f"{name} erleichtern die Überprüfung [0][1]."
    html, used = processor.process_markdown_with_references(answer, [article, closed])
    refs = processor.reference_list([article, closed], used, answer=answer)
    assert [ref["snippet"] for ref in refs] == [english, ""]
    assert [data["text"] for _, data in links(html)] == [article.text, ""]


def test_later_citation_can_supply_evidence_when_the_first_passage_is_unrelated():
    evidence = "Sharing code lets other teams check the published analysis."
    nodes = [chunk("Methods", "10.1234/s", "The survey was conducted in three countries over two years."),
             chunk("Methods", "10.1234/s", evidence)]
    answer = "Shared code lets others verify the analysis [0]. Sharing code helps other teams [1]."
    assert qualle.ReferenceProcessor().reference_list(nodes, [0], answer=answer)[0]["snippet"] == evidence


@pytest.mark.parametrize("prefix", [
    "# Does the experiment replicate? ",
    "## Materials The authors describe the original experiment. ",
    "## **Methods** ",
    "## **Influence on policy** ",
    "# Study documentation. ## Abstract ",
    "## Methods Data from U.S. hospitals were analysed. ",
    "How does publication bias affect replication?\nAlice Brown and Bob Lee\n# **Abstract** ",
])
def test_flattened_headings_do_not_hide_later_evidence(prefix):
    from just_os.references import best_snippet

    evidence = "The researchers published the raw materials for independent replication."
    assert best_snippet("materials for replication", prefix + evidence) == evidence


@pytest.mark.parametrize(("claim", "passage"), [
    ("Sensitive patient data should be anonymised before being shared.",
     "Patients receiving oxygen were assessed before and after treatment in the hospital."),
    ("Pre-registration helps constrain researcher flexibility.",
     "Registration for the conference took place in the main exhibition hall."),
    ("Blind reviewers should record detailed feedback independently.",
     "Reviewers received a certificate after attending the workshop."),
    ("Averaging independent ratings can improve reliability.",
     "The reliability of the instrument was excellent across the two waves."),
    ("Open science makes knowledge accessible.",
     "Alice Jones, Bob Smith, Carol Brown May 1, 2024  Open science makes knowledge accessible."),
    ("Registered reports", "[Publisher](https://doi.org/10.1234/test) Full Text ABC [Article Collection]: Registered Reports."),
])
def test_incidental_overlap_and_flattened_catalogue_entries_are_insufficient(claim, passage):
    from just_os.references import best_snippet

    assert best_snippet(claim, passage, aliases={"reliability": "reliability"}) == ""


@pytest.mark.parametrize(("claim", "evidence"), [
    ("Larger samples improve statistical precision.",
     "In our simulations, increasing sample size yielded more precise estimates."),
    ("Open-access articles reach more readers.", "Open access reduced the cost of reading journal articles."),
    ("Die Bedeutung der Replikation für wissenschaftliche Erkenntnisse.",
     "Replication plays a central part in the development of scientific knowledge."),
    ("Teams stellen ihre Manuskripte auf PsyArXiv zur Verfügung.",
     "Researchers can post their manuscripts on PsyArXiv prior to peer review."),
    ("Study protocols should be preregistered before recruitment starts.",
     "Pre-registered protocols reduce opportunities to change planned outcomes."),
])
def test_related_word_forms_and_cross_language_matches(claim, evidence):
    from just_os.references import best_snippet

    assert best_snippet(claim, evidence) == evidence


def test_aliases_do_not_count_as_ordinary_words():
    from just_os.references import best_snippet

    aliases = {"vorabdruck": "preprint", "preprint": "preprint", "data": "data", "daten": "data"}
    assert best_snippet("Glossary", "We posted a preprint about wild bumblebees.", aliases=aliases) == ""
    assert best_snippet("The data showed bias.", "Wild birds collect data in seasonal migration studies.",
                        aliases=aliases) == ""


@pytest.mark.parametrize("by_concept", [True, False])
def test_translated_glossary_labels_in_parentheses(by_concept):
    processor = qualle.ReferenceProcessor()
    term = SimpleNamespace(text="# Ön baskı", metadata={
        "title": "Ön baskı (Preprint) (FORRT Glossary, Turkish)", "material_type": "FORRT Glossary",
        "en_title": "Preprint", "language": "turkish",
    })
    processor.set_glossary_terms(qualle.glossary_entries({"tr": term}, by_concept))
    evidence = "Preprint servers accelerate sharing of research findings."
    nodes = [chunk("Sharing", "10.1234/s", evidence)]
    answer = "Ön baskı araştırmaları hızlandırır [0]."
    assert processor.reference_list(nodes, [0], answer=answer)[0]["snippet"] == evidence


@pytest.mark.parametrize(("answer", "evidence"), [
    ("开放数据提高独立验证[0]。预注册减少选择性报告[1]。", "开放数据允许其他研究人员独立验证研究结果。"),
    ("开放数据提高独立验证。[0]预注册减少选择性报告。[1]", "开放数据允许其他研究人员独立验证研究结果。"),
    ("Open data allows independent verification. [0] Blinding reduces bias. [1]",
     "Open data allows other teams to verify results independently."),
    ("- Open materials support independent verification [0]\n- Blinding reduces bias [1]",
     "Open materials make independent verification possible."),
    ("| Sharing | Open materials support independent verification [0] |\n| Trials | Blinding reduces bias [1] |",
     "Open materials make independent verification possible."),
    ("- Open materials support independent verification [0]\n\nBlinding reduces bias [1].",
     "Open materials make independent verification possible."),
    ("Open materials support independent verification [0] (see [1](https://example.org)).",
     "Open materials make independent verification possible."),
    ("Nosek et al. [0] showed that preregistration reduces selective reporting. Blinding reduces bias [1].",
     "Preregistration reduces selective reporting and false positives in experiments."),
    ("Smith, A. [0] found that open materials support independent verification. Blinding reduces bias [1].",
     "Open materials make independent verification possible."),
    ("Smith, A. B. [0] found that open materials support independent verification. Blinding reduces bias [1].",
     "Open materials make independent verification possible."),
    ("In the U.S. [0] open materials support independent verification. Blinding reduces bias [1].",
     "Open materials make independent verification possible."),
    ('“Open materials support independent verification.” [0] Blinding reduces bias. [1]',
     "Open materials make independent verification possible."),
])
def test_each_source_matches_its_own_claim(answer, evidence):
    nodes = [chunk("First", "10.1234/a", evidence), chunk("Second", "10.1234/b", evidence)]
    refs = qualle.ReferenceProcessor().reference_list(nodes, [0, 1], answer=answer)
    assert [entry["snippet"] for entry in refs] == [evidence, ""]


@pytest.mark.parametrize("gap", [" ", "\n", "\r\n  "])
def test_citation_group_after_punctuation_stays_with_preceding_claim(gap):
    evidence = "开放数据允许其他研究人员独立验证研究结果。"
    second = "预注册研究设计有助于减少选择性报告的风险。"
    nodes = [chunk(str(i), f"10.1234/{i}", text) for i, text in enumerate([evidence, evidence, second])]
    answer = f"开放数据提高独立验证。{gap}[0][1]预注册减少选择性报告！[2]"
    refs = qualle.ReferenceProcessor().reference_list(nodes, answer=answer)
    assert [entry["snippet"] for entry in refs] == [evidence, evidence, second]


def test_trailing_reference_can_wrap_but_cannot_cross_a_paragraph():
    from just_os.references import cited_claims

    claim = "Open data supports independent verification."
    assert list(cited_claims(claim + "\n[0]")) == [(claim, [0])]
    assert list(cited_claims(claim + "\r\n \r\n[0]")) == []


@pytest.mark.parametrize("first,second,space", [
    ("« Les enseignants ont participé. »", "« Les écoles ont été invitées. »", " "),
    ("«Participaron los docentes.»", "«Se invitó a las escuelas.»", " "),
    ("„Lehrkräfte nahmen teil.“", "„Schulen wurden eingeladen.“", " "),
    ("»Lehrkräfte nahmen teil.«", "»Schulen wurden eingeladen.«", " "),
    ("'Teachers took part.'", "'Schools were invited.'", " "),
    ("「志愿者报名了。」", "「访谈开始了。」", ""),
    ("『参加者を募集した。』", "『学校に連絡した。』", " "),
    ("Teachers took part.", "“Schools were invited.”", " "),
])
def test_closing_quotes_stay_with_the_cited_sentence(first, second, space):
    from just_os.claims import cited_clauses

    a, b = first + space + "[0]", second + space + "[1]"
    assert list(cited_clauses(a + space + b)) == [a, b]


@pytest.mark.parametrize("expression", [
    "2 * 35", "4*16", "2**3**4", "a * b * c", "mean_score + std_dev", "|r| > .3", "P(A | B) = .7",
])
def test_inline_operators_are_neither_table_cells_nor_emphasis(expression):
    from just_os.claims import cited_clauses

    answer = f"The result was {expression} [0]. The second result differed [1]."
    assert list(cited_clauses(answer)) == [f"The result was {expression} [0].", "The second result differed [1]."]


def test_wrapped_values_and_operators_retain_their_context():
    from just_os.claims import cited_clauses

    answer = "The median was\n25. [0] The mean was\n20. [1]\n\nThe total was 3\n* 15 [2]."
    assert list(cited_clauses(answer)) == ["The median was 25. [0]", "The mean was 20. [1]", "The total was 3 * 15 [2]."]
    assert list(cited_clauses("The score was:\n10. [0] The baseline was:\n5. [1]")) == [
        "The score was: 10. [0]", "The baseline was: 5. [1]"
    ]
    assert list(cited_clauses("The coefficient was\n- 0.25 SD units [0].")) == ["The coefficient was - 0.25 SD units [0]."]
    items = "Results:\n1. [0] The first measurement\n2. [1] The second measurement"
    assert list(cited_clauses(items)) == ["[0] The first measurement", "[1] The second measurement"]
    assert list(cited_clauses("- The mean was\n25. [0]\n- The median was\n22. [1]")) == [
        "The mean was 25. [0]", "The median was 22. [1]"
    ]


@pytest.mark.parametrize("expression", [
    "The product is 2\n* 3 = 6", "The difference is A\n- B",
    "The total is 4\n+ 5 = 9", "The product is 4\n* (2 + 3) = 20",
])
@pytest.mark.parametrize("ending", [" [0].", " [0][1].", ". [0]"])
def test_wrapped_calculation_keeps_its_sources_before_a_list(expression, ending):
    from just_os.claims import cited_clauses

    marker = expression.splitlines()[1][0]
    for heading in ("Results:", "**Key takeaways:**", "Findings"):
        answer = f"{expression}{ending}\n{heading}\n{marker} First [2]\n{marker} Second [3]"
        assert list(cited_clauses(answer)) == [expression.replace("\n", " ") + ending, "First [2]", "Second [3]"]


@pytest.mark.parametrize("sources", ["[0] and [1]", "[0], or [1]", "[0]–[1]", "[0]、[1]", "[0]；[1]"])
def test_a_jointly_cited_factor_keeps_the_expression_and_both_sources(sources):
    from just_os.claims import cited_clauses, cited_claims

    raw = f"The result is 4\n* 5 {sources}.\n* First finding [2]\n* Next finding [3]"
    assert list(cited_clauses(raw)) == [f"The result is 4 * 5 {sources}.", "First finding [2]", "Next finding [3]"]
    assert [ids for _, ids in cited_claims(raw)] == [[0, 1], [2], [3]]


@pytest.mark.parametrize("answer, expected", [
    ("The counts were 2\n- 12 [0], [1] participants\n- 13 [2] participants",
     [("12  participants", [0, 1]), ("13  participants", [2])]),
    ("The product is 2\n* 3 [0]. [1]\n* 7 [2]\n* 8 [4]",
     [("The product is 2 * 3 .", [0, 1]), ("7", [2]), ("8", [4])]),
    ("Replication matters [0]. [1]\n\nSharing helps [2].", [("Replication matters .", [0, 1]), ("Sharing helps .", [2])]),
    ("The counts were 2\n- 12 [0], and [1] participants\n- 13 [2] participants",
     [("12  participants", [0, 1]), ("13  participants", [2])]),
    ("The counts were 2\n- 12 [0], [1], or [2] participants\n- 13 [3] participants",
     [("12  participants", [0, 1, 2]), ("13  participants", [3])]),
    ("The result is 4\n* 5 [0], and [1].\n* 6 [2], as reported",
     [("The result is 4 * 5 .", [0, 1]), ("6 , as reported", [2])]),
])
def test_punctuation_between_sources_does_not_lose_their_claim(answer, expected):
    from just_os.claims import cited_claims

    assert list(cited_claims(answer)) == expected


@pytest.mark.parametrize("answer", [
    "Replication matters [0]. [1]:\n- First point\n- Second point",
    "Replication matters [0]. [1] → ∞",
    "```python\nx = 1\n```\n\nReplication matters [0]. [1] `osf.io`.",
])
def test_a_source_introducing_other_content_is_not_given_to_the_previous_claim(answer):
    from just_os.claims import cited_claims

    assert list(cited_claims(answer)) == [("Replication matters .", [0])]


def test_a_parenthesised_list_item_is_not_necessarily_an_operand():
    from just_os.claims import cited_clauses

    answer = "In Study 2\n* (a) Reported outcomes [0]\n* (b) Missing outcomes [1]"
    assert list(cited_clauses(answer)) == ["(a) Reported outcomes [0]", "(b) Missing outcomes [1]"]


@pytest.mark.parametrize("expression", ["The difference is A\n- B", "The product is 2\n* 3 = 6"])
@pytest.mark.parametrize("ending", [" [0]:", ": [0]", " [0][1]：", " [0]?", " [0]!"])
def test_an_equation_can_introduce_a_list(expression, ending):
    from just_os.claims import cited_clauses

    marker = expression.splitlines()[1][0]
    text = f"{expression}{ending}\n{marker} First [2]\n{marker} Second [3]"
    assert list(cited_clauses(text)) == [expression.replace("\n", " ") + ending, "First [2]", "Second [3]"]


@pytest.mark.parametrize("equation", ["The difference is A\n- B", "The product is 2\n* 3", "The sum is 4\n+ 5"])
@pytest.mark.parametrize("ending", [
    ". [0]", " [0].", " [0]!", " [0]?", ", as shown below [0]:", " [0], as reported above.", "; see the appendix [0].",
])
def test_completed_calculation_keeps_its_first_operand_before_a_numeric_list(equation, ending):
    from just_os.claims import cited_clauses

    for marker in ("-", "*", "+"):
        for gap in ("\n", "\n\n"):
            text = f"{equation}{ending}\n{marker} 7 [1]{gap}{marker} 8 [2]"
            assert list(cited_clauses(text)) == [equation.replace("\n", " ") + ending, "7 [1]", "8 [2]"]


@pytest.mark.parametrize("ending,first,second", [
    (". [0]", "7 participants [1]", "8 participants [2]"),
    (" [0]!", "7. [1]", "8. [2]"),
    (" [0], as reported.", "7, in March [1]", "8, in April [2]"),
])
def test_a_closed_operand_stays_with_its_calculation_before_a_list(ending, first, second):
    from just_os.claims import cited_clauses

    text = f"The result is 4\n* 5{ending}\n* {first}\n* {second}"
    assert list(cited_clauses(text)) == ["The result is 4 * 5" + ending, first, second]


@pytest.mark.parametrize("separator", [",", ";"])
def test_punctuation_between_a_value_and_its_sources_does_not_join_list_items(separator):
    from just_os.claims import cited_clauses

    for first, second in [
        (f"12{separator} [0]", f"13{separator} [1]"),
        (f"12 [0]{separator} [1]", f"13 [2]{separator} [3]"),
    ]:
        text = f"The counts were 2\n- {first}\n- {second}"
        assert list(cited_clauses(text)) == [first, second]


def test_qualified_values_under_a_numbered_heading_are_separate_items():
    from just_os.claims import cited_clauses

    text = "Round 2\n- 12, as reported above [0]\n- 7, as recorded below [1]"
    assert list(cited_clauses(text)) == ["12, as reported above [0]", "7, as recorded below [1]"]


@pytest.mark.parametrize("intro,first,second", [
    ("The survey [0] covered 2020", "2021, during the pandemic [1]", "2022, after reopening [2]"),
    ("The survey [0] covered 2020", "2021 [1], during the pandemic", "2022 [2], after reopening"),
    ("The review [0] compared Group A", "B, which used preregistration [1]", "C, which did not [2]"),
    ("The review [0] compared Group A", "B [1], which used preregistration", "C [2], which did not"),
    ("Key results from 2023", "12, mostly in psychology, replicated [1]", "8, mostly in economics, failed [2]"),
])
def test_parallel_qualified_bullets_are_not_wrapped_operands(intro, first, second):
    from just_os.claims import cited_clauses

    for gap in ("\n", "\n\n"):
        raw = f"{intro}\n- {first}{gap}- {second}"
        expected = [intro, first, second] if "[0]" in intro else [first, second]
        assert list(cited_clauses(raw)) == expected


@pytest.mark.parametrize("heading", ["## Model 1", "**Group A**"])
def test_a_heading_ending_with_a_scalar_is_separate_from_an_equation(heading):
    from just_os.claims import cited_clauses

    text = f"{heading}\n- y = a + b [0]\n- z = c + d [1]"
    assert list(cited_clauses(text)) == ["y = a + b [0]", "z = c + d [1]"]


@pytest.mark.parametrize("intro,marker,rest", [
    ("**Reporting bias**:", "-", ""),
    ("## Reporting bias", "+", ""),
    ("Reporting bias in 2024", "-", ""),
    ("Reporting bias:", "-", "\n- 17 studies assessed retention [1]"),
    ("Reporting bias", "+", "\n\n+ 17 studies assessed retention [1]"),
    ("Reporting bias", "-", "\n  * Including school studies [1]"),
    ("Reporting bias:", "*", ""),
])
def test_numeric_list_item_uses_its_own_evidence(intro, marker, rest):
    from just_os.claims import cited_clauses

    answer = f"{intro}\n{marker} 10 studies tracked attendance [0]{rest}"
    assert next(cited_clauses(answer)) == "10 studies tracked attendance [0]"
    evidence = "The studies recorded attendance in two classrooms."
    passage = "Reporting bias limits the interpretation of these results. " + evidence
    nodes = [chunk("Education", "10.1234/a", passage)]
    assert qualle.ReferenceProcessor().reference_list(nodes, [0], answer=answer)[0]["snippet"] == evidence


@pytest.mark.parametrize("sign", ["+", "-", "−"])
def test_lone_sign_after_unfinished_prose_stays_with_the_measurement(sign):
    from just_os.claims import cited_clauses

    text = f"The estimate was:\n{sign} .35 points [0]."
    assert list(cited_clauses(text)) == [text.replace("\n", " ")]
    second = f"The second estimate was\n{sign} 0.50 points [1]."
    assert list(cited_clauses(text + "\n" + second)) == [s.replace("\n", " ") for s in (text, second)]


def test_wrapped_numeric_item_before_a_sibling_starts_a_list():
    from just_os.claims import cited_clauses

    answer = "Results:\n- 10 studies tracked attendance across two\n  classrooms [0].\n- 17 assessed retention [1]."
    assert list(cited_clauses(answer)) == [
        "10 studies tracked attendance across two classrooms [0].", "17 assessed retention [1]."
    ]


@pytest.mark.parametrize("marker", ["-", "+", "*"])
@pytest.mark.parametrize("gap", ["\n", "\n\n"])
def test_independently_cited_list_values_survive_a_numeric_intro(marker, gap):
    from just_os.claims import cited_clauses

    for other in ("13!", "13%", "13 participants", "No response"):
        for first, second in (("12?", other), (other, "12?")):
            items = [f"{first} [0]", f"{second} [1]"]
            raw = "Round 2\n" + gap.join(f"{marker} {item}" for item in items)
            assert list(cited_clauses(raw)) == items
            assert list(cited_clauses("\n\n".join(items))) == items


def test_numbers_in_reference_groups_are_not_claims():
    from just_os.claims import cited_clauses

    assert list(cited_clauses("[0]\n\n[1] and [2].\n\n([3])")) == []
    assert list(cited_clauses("10. [0]\n\n20. [1]")) == ["10. [0]", "20. [1]"]
    assert list(cited_clauses("1. First claim [0]\n2. [1]\n3. Third claim [2]")) == [
        "First claim [0]", "Third claim [2]"
    ]


@pytest.mark.parametrize("value", ["12", "-.25", "13%", "2 + 2 = 4"])
def test_numeric_claims_allow_both_citation_positions(value):
    from just_os.claims import cited_claims, cited_clauses

    for claim in (f"[0] {value}", f"{value} [0]"):
        assert list(cited_clauses(claim)) == [claim]
        assert list(cited_claims(claim)) == [(value, [0])]


@pytest.mark.parametrize("text,expected", [
    ("[0] 12. [1] 13.", ["[0] 12.", "[1] 13."]),
    ("[0] 12\n[1] 13%", ["[0] 12", "[1] 13%"]),
    ("12 [0]\n13% [1]", ["12 [0]", "13% [1]"]),
])
def test_adjacent_cited_values_remain_separate(text, expected):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(text)) == expected


@pytest.mark.parametrize("marker", ["-", "+", "*"])
@pytest.mark.parametrize("gap", ["\n", "\n\n"])
def test_numbered_heading_can_introduce_cited_equations(marker, gap):
    from just_os.claims import cited_clauses

    for values in (("12", "2 + 2 = 4"), ("3 = 3", "12"), ("2 + 3 = 5", "3 + 4 = 7")):
        items = [f"{value} [{i}]" for i, value in enumerate(values)]
        raw = "Round 2\n" + gap.join(f"{marker} {item}" for item in items)
        assert list(cited_clauses(raw)) == items
        assert list(cited_clauses("\n\n".join(items))) == items


@pytest.mark.parametrize("text", [
    "The product is 2\n* 3 [0]\n* 4 = 24 [1].",
    "The result is 2\n+ 3 [0]\n+ 4 = 9 [1]",
    "The product is 2\n* 3 [0]\n* 4 = 24. [1]",
    "The result is 2\n* 3 [0]\n+ 4 = 10 [1]",
    "The result is 2\n+ 3 [0]\n- 1 = 4 [1]",
    "The result is 2\n+ 3 + 1 [0]\n+ 4 = 10 [1]",
    "The calculated value\nis 2\n* 3 [0]\n* 4 = 24 [1].",
    "The total sum\nequals 2\n+ 3 [0]\n+ 4 = 9 [1]",
])
def test_another_factor_is_not_a_list_sibling(text):
    from just_os.claims import cited_claims, cited_clauses

    assert list(cited_clauses(text)) == [text.replace("\n", " ")]
    assert [refs for _, refs in cited_claims(text)] == [[0, 1]]


@pytest.mark.parametrize("expression,bullet", [
    ("The product is 2\n* 3 [0]\n* 4 = 24 [1].", "* 5 [2]"),
    ("The result is 2\n+ 3 [0]\n+ 4 = 9 [1]", "+ 2 + 2 = 4 [2]"),
    ("The result is 2\n+ 3 [0]\n- 1 [1]!", "- 5 [2]"),
])
def test_a_completed_calculation_ends_before_a_numeric_bullet(expression, bullet):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(expression + "\n" + bullet)) == [expression.replace("\n", " "), bullet[2:]]


@pytest.mark.parametrize("prefix", ["", "Round 2\n- 12 [0]\n- "])
@pytest.mark.parametrize("width", [1, 2, 3])
def test_only_paired_code_delimiters_hide_bracketed_numbers(prefix, width):
    from just_os.claims import cited_clauses

    ticks = "`" * width
    for escapes in range(4):
        raw = "\\" * escapes + ticks + "array " + ticks + "` value [1] end" + ticks
        clauses = list(cited_clauses(prefix + raw))
        assert any("[1]" in clause for clause in clauses) == bool(escapes % 2)
        if prefix and escapes % 2:
            assert clauses == ["12 [0]", raw]


def test_inline_code_can_wrap_but_does_not_hide_citations_in_rendered_prose():
    from just_os.claims import cited_clauses

    assert list(cited_clauses("Example `array\n[1]` here. Evidence [2].")) == ["Evidence [2]."]
    assert list(cited_clauses(r"\` See [1] \`")) == [r"\` See [1] \`"]
    assert list(cited_clauses("` See [1] `", rendered=True)) == ["` See [1] `"]


@pytest.mark.parametrize("marker", ["-", "*", "+", "1."])
def test_wrapped_code_cannot_split_a_claim_at_an_example_bullet(marker):
    from just_os.claims import cited_clauses

    answer = f"The study measured bias `example\n{marker} dummy [0]` and enrollment [1]."
    assert list(cited_clauses(answer)) == ["The study measured bias and enrollment [1]."]


def test_unpaired_tick_cannot_hide_a_cited_heading_or_later_paragraph():
    from just_os.claims import cited_clauses

    answer = "An unmatched `tick\n## Data sharing [0]\nThe `other` paragraph [1]."
    assert list(cited_clauses(answer)) == ["Data sharing [0]", "The paragraph [1]."]
    assert list(cited_clauses("## An unmatched `tick\nClaim [0] about `things`")) == ["Claim [0] about"]


def test_backticks_across_bullets_follow_the_visible_markdown_blocks():
    from just_os.claims import cited_clauses

    answer = "- An unmatched `tick\n- Claim [0]\n- The `other` part [1]"
    soup = BeautifulSoup(qualle.render_markdown(answer), "html.parser")
    for tag in soup.select("code"):
        tag.decompose()
    expected = [" ".join(li.get_text().split()) for li in soup.select("li") if "[" in li.get_text()]
    assert list(cited_clauses(answer)) == expected


@pytest.mark.parametrize("fence", ["~~~", "```"])
def test_code_examples_cannot_supply_a_source_or_steer_a_quote(fence):
    from just_os.claims import cited_clauses

    evidence = "Sharing materials helps other teams reproduce the original procedure."
    example = "Blinding reduces the influence of observer expectations."
    answer = f"{fence}\nBlinding reduces observer expectations [0].\n\n- Blinding [1]\n{fence}\n\nSharing materials helps teams [1]."
    assert list(cited_clauses(answer)) == ["Sharing materials helps teams [1]."]
    nodes = [chunk(title, f"10.1234/{i}", f"{example} {evidence}") for i, title in enumerate(["Example", "Evidence"])]
    refs = qualle.ReferenceProcessor().reference_list(nodes, [0, 1], answer=answer)
    assert [ref["snippet"] for ref in refs] == ["", evidence]


@pytest.mark.parametrize("literal", ["`arr[1]`", r"\[1]", "[1](https://example.org)"])
def test_literal_indices_cannot_confirm_a_cited_list(literal):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(f"The sum is 2\n- 3 [0]\n- {literal}")) == ["The sum is 2 - 3 [0]"]
    assert list(cited_clauses(f"Round 2\n- 12 [0]\n- 2 + 2 = 4 {literal}")) == ["Round 2 - 12 [0]"]


def test_a_dash_between_cited_labels_is_not_joint_arithmetic():
    from just_os.claims import cited_clauses

    assert list(cited_clauses("Group A [0] - B [1].")) == []


@pytest.mark.parametrize("marker,value", [("-", "- 0.35 points"), ("+", "+ .15"), ("*", "* 15"), ("2.", "3.")])
def test_a_previous_list_does_not_consume_wrapped_values_in_a_new_paragraph(marker, value):
    from just_os.claims import cited_clauses

    intro = "The total was 3" if marker == "*" else "The estimate was:"
    answer = f"{marker} First point [0]\n\n{intro}\n{value} [1]"
    assert list(cited_clauses(answer)) == ["First point [0]", f"{intro} {value} [1]"]


@pytest.mark.parametrize("field", ["[0] |", "([0]).", "[0].", "（[0]）。 |"])
def test_trailing_source_field_accepts_the_same_punctuation_as_a_table_cell(field):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(f"- The mean was 25. | {field}")) == ["The mean was 25. [0]"]


def test_unframed_table_uses_header_separator_and_keeps_escaped_pipes():
    from just_os.claims import cited_clauses

    table = "First | Second\n:--- | ---:\n" + r"P(A \| B) [0] | P(B \| A) [1]"
    assert list(cited_clauses(table)) == ["P(A | B) [0]", "P(B | A) [1]"]


@pytest.mark.parametrize("value", ["|r| > .3", "P(A | B)", "P(Y | log(X))", "x | y | z"])
def test_prose_after_a_table_keeps_operators_before_and_after_rendering(value):
    from just_os.claims import cited_clauses, separate_tables

    table = "Study | Result\n--- | ---\nA | Enrollment [0]"
    prose = f"The test used {value} [1]."
    answer = table + "\n" + prose
    separated = table + "\n\n" + prose
    assert separate_tables(answer) == separate_tables(separated) == separated
    assert list(cited_clauses(answer)) == ["A Enrollment [0]", prose]
    rendered = qualle.render_markdown(separate_tables(answer), extensions=qualle.MARKDOWN_EXTENSIONS)
    soup = BeautifulSoup(rendered, "html.parser")
    assert soup.find("table") and soup.find("p").get_text() == prose


@pytest.mark.parametrize("value", [
    "|r|>.3", "|r|, adjusted", "|x - y| > 0", "|x−y|≥.2", "-|r| > -.3", "2|r| > .6",
    '"|r|"', "“|r|”", "«|x - y|»", "‘|r|’", "z=|r|",
])
def test_paired_bars_are_not_columns_even_when_their_count_matches(value):
    from just_os.claims import cited_clauses, separate_tables

    table = "Study|Group|Outcome\n---|---|---\nA|B (pilot)|Enrollment [0]"
    prose = f"The test used {value} [1]."
    assert separate_tables(table + "\n" + prose) == table + "\n\n" + prose
    assert list(cited_clauses(table + "\n" + prose)) == ["A B (pilot) Enrollment [0]", prose]


@pytest.mark.parametrize("formula", [
    "$|x[1]|$", "$2|r[1]|$", "$|x[1] - y|$", "$$|x[1]|$$", "$E[X[1] | Y]$", "$r[1] = P(A|B)$",
    "$|x[1]| = 1$", "$2|r[1]| > .6$", "$|x[1]|^2$", "$|x[1]| + 1$", "$$|x[1]| = 1$$",
    "$|x[1]| - |y[1]|$", "$P(A|B) = P(B|A)P(A[1])/P(B)$",
    "$ E[X | Y] $", "$ E[X[1] | Y] $", "$2|x| V$", "$2|x[1]| Hz$",
])
@pytest.mark.parametrize("bridge", ["", "The results follow.\n"])
def test_inline_math_after_a_table_keeps_bars_and_a_separate_source(formula, bridge):
    from just_os.claims import cited_clauses, separate_tables

    # Match the number of bars in the formula to the table's separators.
    count = formula.count("|")
    table = "Study|" + "Group|" * (count - 1) + "Data\n" + "---|" * count + "---\n" + "A|" * count + "Values [2]"
    prose = f"See {formula} [3]."
    answer = f"{table}\n{bridge}{prose}"
    separated = f"{table}\n\n{bridge}{prose}"
    assert separate_tables(answer) == separate_tables(separated) == separated
    rendered = qualle.render_markdown(separated, extensions=qualle.MARKDOWN_EXTENSIONS)
    # The inline statistics renderer can remove paired dollar delimiters.
    visible = BeautifulSoup(rendered, "html.parser").p.get_text()
    assert visible in (bridge + prose, bridge + prose.replace(formula, formula.strip("$").strip()))
    # Saved answers shield literal indices before extracting the cited prose.
    saved = answer.replace("[1]", "［1］")
    assert list(cited_clauses(saved, rendered=True)) == ["A " * count + "Values [2]", prose.replace("[1]", "［1］")]


@pytest.mark.parametrize("value", ["2|r| > .6", "-3|x|≥0.6", "0.5|y| < 1", "2|x - y| = 1"])
def test_line_initial_absolute_value_comparison_ends_a_table(value):
    from just_os.claims import cited_clauses, separate_tables

    table = "| n | x | y |\n|---|---|---|\n| 2 | z | data [0] |"
    prose = f"{value} [1]."
    raw = table + "\n" + prose
    assert list(cited_clauses(raw)) == ["2 z data [0]", prose]
    assert separate_tables(raw) == table + "\n\n" + prose
    rendered = qualle.render_markdown(separate_tables(raw), extensions=qualle.MARKDOWN_EXTENSIONS)
    assert BeautifulSoup(rendered, "html.parser").p.get_text() == prose


@pytest.mark.parametrize("table", [
    "| Study | Result | Notes |\n| --- | --- | --- |\n| A | Enrollment [0] |\n| B | Retention [1] | Good |",
    "Study | Note\n--- | ---\nA | 1) Enrollment [0]\nB | 2) Retention [1].",
    "Year|Topic|Effect\n---|---|---\n2024|Open data|-0.3 [0]\n2025|Blinding|+0.2 [1]",
    "Study|Group|Source\n---|---|---\nStudy 1|Pilot|[0]\nStudy 2|Control|[1]",
    "Rate|Pass|Source\n---|---|---\n10%|Yes|[0]\n20%|No|[1]",
    "Year|Group|Outcome\n---|---|---\n2024|A| Retained [0]\n2025|B| Enrolled [1]",
    "Year|Topic|Change\n---|---|---\n2024|Open data|<= 5% [0]\n2025|Blinding|> 10% [1]",
    "Year|Group|Change\n---|---|---\n2024|A|<= 5% [0]\n2025|B|> 10% [1]",
    "Year|Group|Delta|Note\n---|---|---|---\n2024|A|= 1|Stable [0]\n2025|B|> 2|Growing [1]",
    "N|Metric|Threshold|Outcome\n---|---|---|---\n100|p|< 0.05|Significant [0]\n200|p|< 0.01|Highly significant [1]",
    "N|Metric|Threshold\n---|---|---\n100|p | < 0.05 [0]\n200|p | < 0.01 [1]",
    "Fee|Study|Limit\n---|---|---\n$20|A|$30 [0]\nUS$|B|$500 [1]",
    "Fee | Study | Unit\n--- | --- | ---\n$500 | A [0] | US$\n$ | B [1] | $",
])
def test_framed_and_compact_rows_remain_in_the_table(table):
    from just_os.claims import cited_claims, separate_tables

    assert separate_tables(table) == table
    assert [refs for _, refs in cited_claims(table)] == [[0], [1]]
    rendered = qualle.render_markdown(separate_tables(table), extensions=qualle.MARKDOWN_EXTENSIONS)
    assert len(BeautifulSoup(rendered, "html.parser").select("tbody tr")) == 2


@pytest.mark.parametrize("header,row", [
    (["Cost ($)", "Fee ($)"], ["10 [0]", "2 [1]"]),
    (["Cost in $", "Fee in $"], ["10 [0]", "2 [1]"]),
    (["Cost [$]", "Fee [$]"], ["10 [0]", "2 [1]"]),
    (["Revenue ($M)", "Profit ($M)"], ["10 [0]", "2 [1]"]),
    (["Cost ($/yr)", "Fee ($/yr)"], ["10 [0]", "2 [1]"]),
    (["Fee", "Unit"], ["$10 [0]", "($/yr) [1]"]),
    (["Fee", "Note"], ["$10 [0]", "Cost ($) [1]"]),
    (["Change A", "Change B"], ["$10 [0]", "$-5 [1]"]),
    (["Fee", "Unit"], ["$10 [0]", "$ per year [1]"]),
    (["Fee", "Unit"], ["$10 [0]", "Paid in $ [1]"]),
    (["Fee", "Formula"], ["$10 [0]", "$x$ [1]"]),
    (["Fee", "Formula"], ["$10 [0]", "$(x + 1)$ [1]"]),
    (["Field", "Value"], ["Use `$a` [0]", "`$b` [1]"]),
])
def test_dollars_in_separate_cells_do_not_hide_columns(header, row):
    from just_os.claims import cited_clauses, separate_tables

    for sep in ("|", " | "):
        table = "\n".join([sep.join(["Study", *header]), sep.join(["---"] * 3), sep.join(["Alpha", *row])])
        assert separate_tables(table + "\nProse follows.") == table + "\n\nProse follows."
        assert list(cited_clauses(table)) == row


@pytest.mark.parametrize("formula", ["$2|x|$", "$E[X | Y]$", "$|r| > .3$", "$P(A|B)$ + 1", "$$2|x|$$", "$2|x|$-1"])
@pytest.mark.parametrize("framed", [True, False])
def test_a_formula_inside_a_table_cell_keeps_its_bars_and_source(formula, framed):
    from bs4 import BeautifulSoup
    from just_os import qualle
    from just_os.claims import cited_clauses, separate_tables

    rows = [["Study", "Result"], ["---", "---"], ["Alpha", "Control [3]"], ["Beta", f"{formula} [4]"]]
    table = "\n".join(f"| {' | '.join(row)} |" if framed else " | ".join(row) for row in rows)
    separated = separate_tables(table)
    assert separate_tables(separated) == separated
    assert list(cited_clauses(table)) == ["Alpha Control [3]", f"Beta {formula} [4]"]
    soup = BeautifulSoup(qualle.render_markdown(separated, extensions=qualle.MARKDOWN_EXTENSIONS), "html.parser")
    # The renderer may drop the dollar delimiters around inline formulas.
    cells = [[cell.get_text().replace("$", "") for cell in row.select("td")] for row in soup.select("tbody tr")]
    assert cells == [["Alpha", "Control [3]"], ["Beta", f"{formula} [4]".replace("$", "")]]


@pytest.mark.parametrize("row", [
    "$10 [0]|$20 [1]", "`$a|b$` [0]|Text [1]", "US$|Plan [1]", r"$2\|x\|$ [0]|Text [1]", "Plan [0]|Text [1]",
])
def test_only_formula_bars_in_a_table_are_escaped(row):
    from just_os.claims import separate_tables

    table = f"Left|Right\n---|---\n{row}"
    assert separate_tables(table) == table


def test_price_before_a_formula_across_multiple_cells_preserves_cited_columns():
    from just_os.claims import cited_clauses, separate_tables

    table = "Fee|Source|Type|Formula\n---|---|---|---\n$500|Report [3]|APC|$x$ [2]"
    assert separate_tables(table) == table
    assert list(cited_clauses(table)) == ["Report [3]", "$x$ [2]"]


@pytest.mark.parametrize("cell", ["$ x $ [1]", "$ per month [1]"])
def test_price_before_a_cited_dollar_cell_preserves_both_sources(cell):
    from just_os.claims import cited_clauses, separate_tables

    table = f"Fee|Source|Type|Detail\n---|---|---|---\n$500|Report [3]|APC|{cell}"
    assert separate_tables(table) == table
    assert list(cited_clauses(table)) == ["Report [3]", cell]


@pytest.mark.parametrize("example", [
    "Use `$$` for math.", "```\n$$\n```", "~~~\n$$\n\nExample\n~~~",
    "```python\n$$\n````", "~~~python\n$$\n~~~~~",
])
def test_literal_display_delimiters_do_not_mask_a_later_table(example):
    from just_os.claims import cited_clauses, separate_tables

    table = "Study | Result\n--- | ---\nA [0] | Open [1]"
    tail = "Trailing prose [2].\n\n$$x = 1$$"
    raw = f"{example}\n\n{table}\n{tail}"
    assert separate_tables(raw) == f"{example}\n\n{table}\n\n{tail}"
    assert list(cited_clauses(raw)) == ["A [0]", "Open [1]", "Trailing prose [2]."]


@pytest.mark.parametrize("marker", ["~", "`"])
def test_a_longer_closing_fence_keeps_literal_indices_out_of_cited_prose(marker):
    from just_os.claims import cited_clauses

    raw = f"Claim [1].\n\n{marker * 3}python\nz[2]\n{marker * 4}\n\nAnother claim [3]."
    assert list(cited_clauses(raw)) == ["Claim [1].", "Another claim [3]."]


def test_nested_and_inline_code_are_both_excluded_from_rendered_prose():
    from just_os.citation_prose import rendered_prose

    html = "<pre><code>array[2]</code></pre><p>Claim [1]. <code>array[3]</code></p>"
    assert rendered_prose(html) == "Claim [1]."


def test_rendered_table_delimiters_between_literal_backticks_still_separate_sources():
    from just_os.claims import cited_clauses

    table = "Col1|Col2|Col3\n---|---|---\nA `x [0]|y` B [1]|10 [2]"
    assert list(cited_clauses(table, rendered=True)) == ["A `x [0]", "y` B [1]", "10 [2]"]


def test_first_table_cell_does_not_start_a_markdown_list():
    from just_os.claims import cited_clauses

    table = "Effect | Outcome\n--- | ---\n- 0.3 | Lower bias [0]\n+ 0.2 | Higher bias [1]"
    assert list(cited_clauses(table)) == ["- 0.3 Lower bias [0]", "+ 0.2 Higher bias [1]"]
    step = "Step | Outcome\n--- | ---\n**1) Open data** | Verification [0]"
    assert list(cited_clauses(step)) == ["1) Open data Verification [0]"]


@pytest.mark.parametrize("fence", ["~~~", "````"])
def test_table_separation_leaves_fenced_examples_unchanged(fence):
    from just_os.claims import separate_tables

    table_and_text = "Study | Result\n--- | ---\nA | B\nP(A | B)"
    example = f"{fence}text\n{table_and_text}\n{fence}\n"
    assert separate_tables(example + table_and_text) == example + table_and_text.replace("\nP(", "\n\nP(")
    table = "Study | Result\n--- | ---\nA | B\n"
    assert separate_tables(table + example) == table + "\n" + example


@pytest.mark.parametrize("intro", ["**Key findings**", "Key findings (summary)"])
def test_numbered_sequence_after_a_heading_preserves_leading_markers(intro):
    from just_os.claims import cited_clauses

    answer = f"{intro}\n1. [0] Sharing materials enables verification\n2. [1] Blinding reduces observer bias"
    assert list(cited_clauses(answer)) == ["[0] Sharing materials enables verification", "[1] Blinding reduces observer bias"]


@pytest.mark.parametrize("child", ["- Child", "1. First child\n   2. Second child"])
def test_wrapped_and_nested_list_items_keep_their_sources(child):
    from just_os.claims import cited_clauses

    answer = f"**Findings**\n1. [0] First claim\n   continued\n   {child}\n2. [1] Second claim"
    assert list(cited_clauses(answer)) == ["[0] First claim continued", "[1] Second claim"]
    assert list(cited_clauses("In [0] Study 1\n- Blinding [1]\n- Reporting [2]")) == [
        "In [0] Study 1", "Blinding [1]", "Reporting [2]",
    ]


def test_tight_bold_text_cannot_strand_a_citation():
    from just_os.claims import cited_clauses

    assert list(cited_clauses("研究表明**开放数据提高独立验证。**[0]预注册减少选择性报告。[1]")) == [
        "研究表明开放数据提高独立验证。[0]", "预注册减少选择性报告。[1]"
    ]
    assert list(cited_clauses("Open data helps**[0]**. Blinding helps**[1]**.")) == [
        "Open data helps[0].", "Blinding helps[1]."
    ]
    assert list(cited_clauses("研究表明*开放数据提高独立验证。*[0]这是后续补充说明。")) == ["研究表明开放数据提高独立验证。[0]"]


def test_cited_lines_without_bullets_keep_their_own_sources_and_titles():
    from just_os.claims import cited_clauses

    lines = ["Prof. Green, education lead [0]", "Dr. Blue, outreach lead [1]", "Training team [0]"]
    assert list(cited_clauses("\n".join(lines))) == lines
    assert list(cited_clauses("**Prof. Green**, education lead [0]\n__Dr. Blue__, outreach lead [1]")) == lines[:2]


@pytest.mark.parametrize("identifier", ["β_value_δ", "α_β + γ_δ", "平均_得分_差", "mean_score"])
def test_underscores_in_identifiers_survive_next_to_emphasis(identifier):
    from just_os.claims import cited_clauses

    answer = f"The _estimate_ for {identifier} was __positive__ [1]."
    visible = BeautifulSoup(qualle.render_markdown(answer), "html.parser").get_text()
    assert visible == f"The estimate for {identifier} was positive [1]."
    assert list(cited_clauses(answer)) == [visible]


def test_no_at_the_end_of_a_sentence_is_not_a_number_label():
    from just_os.claims import cited_clauses

    answer = "We found [0] that the answer is no. Study No. 2 found the opposite [1]."
    assert list(cited_clauses(answer)) == ["We found [0] that the answer is no.", "Study No. 2 found the opposite [1]."]


@pytest.mark.parametrize("label", [
    "Protocol No. A12", "Study No. IV", "Trials Nos. A and B", "Grant No. ERC-42",
    "Report no. 12", "Studies Nos. 2 and 3", "Experiment No. B", "Trial no. C15",
    "Registration No. ISRCTN12345", "Case No. IV", "Record Nos. A and B", "Appendices Nos. C and D",
    "Appendix No. IV", "Dataset No. II", "Survey No. V", "Registry No. X", "Cohort no. B",
    "protocol no. A12", "studies Nos. A and B", "record nos. A and B", "nos. A12 and B14",
])
def test_number_labels_keep_their_identifiers_with_the_claim(label):
    from just_os.claims import cited_clauses

    claim = f"We registered {label} before collecting data [0]."
    assert list(cited_clauses(claim)) == [claim]
    assert list(cited_clauses(f"Data were shared. [1]; [2] {claim}")) == ["Data were shared. [1]; [2]", claim]


@pytest.mark.parametrize("prefix", ["We used", "See", "Compare"])
@pytest.mark.parametrize("label", ["study No. A", "study No. IV", "trial No. B", "dataset no. II", "survey No. V"])
def test_identifier_boundary_preserves_lowercase_labels(prefix, label):
    from just_os.claims import cited_clauses

    for name in (label, label[0].upper() + label[1:]):
        for suffix in (" [0].", ". [0]", ", as reported [0].", " in our analysis [0].", " before recruitment [0]."):
            claim = f"{prefix} {name}{suffix}"
            assert list(cited_clauses(claim)) == [claim]
            assert list(cited_clauses(f"Data were shared. [1]; [2] {claim}")) == ["Data were shared. [1]; [2]", claim]
            assert list(cited_clauses(f"{claim} Replication succeeded [1].")) == [claim, "Replication succeeded [1]."]


def test_plural_label_can_open_a_sentence_without_a_name():
    from just_os.claims import cited_clauses

    claim = "Nos. A and B showed improvements [0]."
    assert list(cited_clauses(claim)) == [claim]


@pytest.mark.parametrize("prefix", ["No.", "Nos."])
@pytest.mark.parametrize("identifier", ["A", "IV", "II", "C15", "42"])
def test_standalone_number_labels_before_punctuation_or_citations(prefix, identifier):
    from just_os.claims import cited_clauses

    for ending in (" [0].", ". [0]", ", as reported [0]."):
        claim = f"{prefix} {identifier}{ending}"
        assert list(cited_clauses(claim)) == [claim]
        assert list(cited_clauses(f"Data were shared. [1]; [2] {claim}")) == ["Data were shared. [1]; [2]", claim]


@pytest.mark.parametrize("claim", [
    "The grant was No. ERC-42 [0].", "The protocol is No. A12 [0].",
    "They said No. A12 was excluded [0].", "The record was No. OSF/25 [0].",
])
def test_an_explicit_number_code_can_follow_a_verb(claim):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(claim)) == [claim]


@pytest.mark.parametrize("label", [
    "(trial no. A)", "(trial no. A12)", '"study no. A"', "‘study no. A’", "«study no. IV»",
    "（study no. A）", "「study no. A」", "【study no. A】", "« study no. IV »",
])
def test_delimited_lowercase_number_labels_keep_their_cited_claim(label):
    from just_os.claims import cited_claims, cited_clauses
    from just_os.references import best_snippet

    claim = f"We registered the replication protocol {label} [3]."
    assert list(cited_clauses(f"Data were shared. [1]; [2] {claim}")) == ["Data were shared. [1]; [2]", claim]
    [(text, refs)] = cited_claims(claim)
    passage = "The team registered the replication protocol prior to data collection."
    assert refs == [3] and best_snippet(text, passage) == passage


@pytest.mark.parametrize("ending", ["would be", "has been", "remains", "is probably", "is still"])
def test_a_negative_answer_keeps_its_own_source_before_an_article(ending):
    from just_os.claims import cited_clauses

    first = f"We found [0] that the answer {ending} no."
    next_claim = "A replication failed [3]."
    assert list(cited_clauses(f"{first} {next_claim}")) == [first, next_claim]
    reply = f"[2] The answer {ending} no."
    assert list(cited_clauses(f"Data were shared. [1]; {reply} {next_claim}")) == [
        "Data were shared. [1]", reply, next_claim,
    ]


@pytest.mark.parametrize("reply,following", [
    ("The answer was no.", "Replication failed [0]."),
    ("The answer was no.", "IV estimates changed [0]."),
    ("The answer was no.", "COVID-19 studies varied [0]."),
    ("The answer was no.", "CO2 emissions increased [0]."),
    ("They said no.", "IV (instrumental variable) estimates changed [0]."),
    ("They voted no.", "OSF records were updated [0]."),
    ("The answer is probably no.", "CO2 emissions increased [0]."),
    ("The answer remains no.", "COVID-19 studies varied [0]."),
    ("The answer remains no.", "I've checked the data [0]."),
    ("Well, no.", "COVID-19 studies varied [0]."),
    ("They replied no.", "A new team replicated the finding [0]."),
    ("It depends on more than a simple yes or no.", "A large study found a difference [0]."),
    ("No.", "A replication failed [0]."),
    ("No.", "IV estimates changed [0]."),
    ("No.", 'A "replication" failed [0].'),
    ("Probably no.", "A “replication” failed [0]."),
    ("Probably no.", "A replication failed [0]."),
    ("Still no.", "IV estimates changed [0]."),
    ("Unfortunately no.", "OSF records were checked [0]."),
    ("Their answer was No.", "I found conflicting evidence [0]."),
    ("The response was No.", "IV estimates changed [0]."),
])
def test_no_before_an_independent_sentence_ends_the_answer(reply, following):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(f"{reply} {following}")) == [following]
    assert list(cited_clauses(f"Data were shared. [1]; [2] {reply} {following}")) == [
        "Data were shared. [1]", f"[2] {reply}", following,
    ]


@pytest.mark.parametrize("following", [
    "OSF [3] hosts the data.", "I, however, found evidence [3].",
    "COVID-19, however, increased rates [3].", 'A "replication" failed [3].',
])
def test_a_citation_or_comma_after_the_next_subject_cannot_extend_a_negative_reply(following):
    from just_os.claims import cited_clauses

    first = "We found [0] that the answer is no."
    assert list(cited_clauses(f"{first} {following}")) == [first, following]
    assert list(cited_clauses(f"Data were shared. [1]; [2] The answer is no. {following}")) == [
        "Data were shared. [1]", "[2] The answer is no.", following,
    ]


@pytest.mark.parametrize("reply", [
    "The answer remains no.", "Short answer: no.",
    "The study [0] found the answer remains no.", "The study [0] reported: no.", "The study [0] reported no.",
])
@pytest.mark.parametrize("following", [
    "OSF [1] hosts the data.", "LLM [1] failed.", "ML [1] failed.", "CI [1] was wide.",
    "OSF is a repository [1].", "OSF [1], however, hosts the data.", "WHO [1] (2024) reports gains.",
    "OSF, however, hosts the data [1].", "I, however, found evidence [1].", "COVID-19, however, increased rates [1].",
])
def test_a_cited_acronym_can_start_a_sentence_after_a_negative_reply(reply, following):
    from just_os.claims import cited_clauses

    expected = [reply, following] if "[0]" in reply else [following]
    assert list(cited_clauses(f"{reply} {following}")) == expected


@pytest.mark.parametrize("bullet", ["-", "*", "+"])
def test_intro_without_punctuation_does_not_belong_to_a_bullet(bullet):
    from just_os.claims import cited_clauses

    answer = f"Uncited introduction\n{bullet} Recruitment [0]\n{bullet} Results [1]"
    assert list(cited_clauses(answer)) == ["Recruitment [0]", "Results [1]"]
    assert list(cited_clauses(f"The total was 2\n{bullet} 16 [0].")) == [f"The total was 2 {bullet} 16 [0]."]


@pytest.mark.parametrize("second", [
    "Blinding reduced bias. [2]", "Blinding reduced bias [2].",
    "Smith et al. reduced bias. [2]", "A. Smith reduced bias [2].",
    "The U.S. team reduced bias. [2]", "The effect was 0.25. [2]",
    "Method A vs. Method B [2].", "Dr. Smith reduced bias. [2]", "Fig. 1 shows the result [2].",
    "Prof. Lee reported the estimate (cf. Eq. 2, pp. 3–4). [2]",
])
def test_a_joint_pair_cannot_shift_subsequent_post_sentence_citations(second):
    from just_os.claims import cited_claims

    answer = f"Data were shared. [0]; [1] {second} The team replicated the finding. [3]"
    assert [refs for _, refs in cited_claims(answer)] == [[0, 1], [2], [3]]


def test_uncited_sentence_after_a_semicolon_pair_still_takes_the_leading_marker():
    from just_os.claims import cited_claims

    answer = "Data were shared. [0]; [1] Smith et al. reduced bias. The team replicated the finding. [2]"
    assert list(cited_claims(answer)) == [
        ("Data were shared.", [0]), ("Smith et al. reduced bias.", [1]), ("The team replicated the finding.", [2]),
    ]


@pytest.mark.parametrize("prefix", ["Nosek et al.<sup>1</sup> showed that", "In the U.S.<sup>1</sup>"])
def test_superscript_after_abbreviation_does_not_end_the_quote(prefix):
    from just_os.references import best_snippet

    passage = prefix + " preregistration reduces selective reporting in empirical studies."
    assert best_snippet("preregistration reduces selective reporting", passage) == passage.replace("<sup>1</sup>", "¹")


def test_ambiguous_shortened_glossary_name_is_not_evidence():
    processor = qualle.ReferenceProcessor()
    terms = {name: SimpleNamespace(text=f"# {name}", metadata={
        "title": f"{name} [{concept}] (FORRT Glossary, German)", "material_type": "FORRT Glossary",
        "en_title": concept, "language": "german",
    }) for name, concept in [("Rechenmodell", "Model (computational)"), ("Denkmodell", "Model (philosophy)")]}
    processor.set_glossary_terms(qualle.glossary_entries(terms))
    nodes = [chunk("Models", "10.1234/m", "A model provides a simplified account of a phenomenon.")]
    for name in terms:
        assert processor.reference_list(nodes, answer=f"{name} [0].")[0]["snippet"] == ""


def test_inline_keyword_list_ends_at_chinese_full_stop():
    from just_os.references import best_snippet

    evidence = "开放数据允许其他研究人员独立验证研究结果。"
    assert best_snippet("开放数据", "关键词：开放数据，预注册，可重复性。" + evidence) == evidence


@pytest.mark.parametrize("evidence", [
    "研究表明：开放数据不仅提高了科学透明度，还促进了跨实验室合作，并显著降低了假阳性率。",
    "How can researchers verify these results without access to the original data?",
    "Other teams can now verify the published calculations independently!",
])
def test_prose_after_bold_heading_survives_in_sources_and_popovers(evidence):
    from just_os.references import best_snippet

    passage = "## **Evidence from the field** " + evidence
    assert best_snippet(evidence, passage) == evidence
    node = chunk("Finding", "10.1234/r", passage)
    assert qualle.ReferenceProcessor().reference_data(node)["text"] == evidence


@pytest.mark.parametrize("template", [
    "| Practice | Effect |\n|---|---|\n| {a} [0] | {b} [1] |",
    "| Practice | Source | Effect | Source |\n|---|---|---|---|\n| {a}. | [0] | {b} | [1] |",
    "| Source | Practice | Source | Effect |\n|---|---|---|---|\n| [0] | {a} | [1] | {b} |",
    "| Practice | Source | Effect | Source |\n|---|---|---|---|\n| {a}. | ([0]). | {b} | [1]. |",
    "| Source | Practice | Source | Effect |\n|---|---|---|---|\n| [0]. | {a} | ([1]) | {b} |",
    "[0] {a}. [1] {b}.",
    "1. [0] {a}.\n2. [1] {b}.",
    "{a} [0]. [1] {b}.",
    "{a}. [0]; [1] {b}.",
    "{a}. **[0]** {b}. _[1]_",
])
def test_independent_claims_do_not_borrow_each_others_evidence(template):
    a = "Sharing materials enables independent verification"
    b = "Blinding reduces observer bias in clinical trials"
    answer = template.format(a=a, b=b)
    first, second = a + ".", b + "."
    processor = qualle.ReferenceProcessor()
    for passages, expected in [
        ([first, first], [first, ""]),
        ([second, first], ["", ""]),
        ([second + " " + first, first + " " + second], [first, second]),
    ]:
        nodes = [chunk(str(i), f"10.1234/{i}", text) for i, text in enumerate(passages)]
        html, used = processor.process_markdown_with_references(answer, nodes)
        refs = processor.reference_list(nodes, used, answer=answer)
        assert [entry["snippet"] for entry in refs] == expected
        assert [data["text"] for _, data in links(html)] == passages


# Words alone do not show reliably which part belongs to which source. No quote is better than a wrong one.
@pytest.mark.parametrize("passage", [
    "We tested hypothesis # 1. Preregistration reduces bias. Open data helps verification.",
    "The dataset contains items # 1 through # 10. Preregistration reduces bias.", "We analyzed condition  # A in our study. Data help.", "We analyzed sample \t#  1 in our study. Data help.",
    "We analyzed condition # A in our study. Data help.",
    "We ran study # 2.1. Results were mixed.", "Answers to questions (see item # 3) were mixed.",
])
def test_a_number_sign_does_not_cut_the_passage(passage):
    assert list(" ".join(p.split()) for p in references.passage_paragraphs(passage)) == [" ".join(passage.split())]


@pytest.mark.parametrize("sentence", [
    "Präregistrierung (z. B. auf OSF) reduziert Verzerrungen in empirischen Studien.", "Präregistrierung wird i. d. R. früh veröffentlicht und reduziert Verzerrungen.",
    "Präregistrierung wird z. T. bereits vorab veröffentlicht und reduziert Verzerrungen.", "Präregistrierung, d. h. Festlegung der Analyse, reduziert Verzerrungen.",
    "Präregistrierung bzw. Registrierung reduziert Verzerrungen in empirischen Studien.", "Am 19. Dezember 2020 hieß es, dass Präregistrierung Verzerrungen reduziert.",
    "Wie Abb. 3 zeigt, reduziert Präregistrierung Verzerrungen in empirischen Studien.", "The results in Tab. 1 show that preregistration reduces reporting bias.",
    "The results in Sec. 2 show that preregistration reduces reporting bias.", "See App. A for evidence that preregistration reduces reporting bias.",
    "Der Workshop (3. bis 5. Mai) zeigte, dass Präregistrierung Verzerrungen reduziert.", "Die Tagung (3. – 5. Mai) zeigte, dass Präregistrierung Verzerrungen reduziert.", "Die Tagung (1. Juli 2026) zeigte, dass Präregistrierung Verzerrungen reduziert.", "Die Tagung (30. Juni – 2. Juli) zeigte, dass Präregistrierung Verzerrungen reduziert.", "Der Workshop am 3.–5. Mai zeigte, dass Präregistrierung Verzerrungen reduziert.", "As tab. A shows, preregistration reduces reporting bias.", "As Tbl. B shows, preregistration reduces reporting bias.", "The results (app. C) show that preregistration reduces reporting bias.",
    "The results in Tab. a show that preregistration reduces reporting bias.", "The results in Tab. a1 show that preregistration reduces reporting bias.",
    "As Suppl. Table 1 shows, preregistration reduces reporting bias in studies.", "Preregistration, open data etc. together reduce reporting bias in studies.",
    "Preregistration, e. g. Registered Reports, reduces reporting bias in studies.", "Preregistration (e. g., Registered Reports) reduces reporting bias.",
    "Präregistrierung, z. B., reduziert Verzerrungen in empirischen Studien.", "Präregistrierung (z. B.) reduziert Verzerrungen in empirischen Studien.",
    "Präregistrierung, z. B.: Registered Reports, reduziert Verzerrungen in Studien.", "Präregistrierung hilft, d. h., Verzerrungen in Studien werden reduziert.",
    "Präregistrierung (s. o.) reduziert Verzerrungen in empirischen Studien.", "Vom 3. bis 5. Mai hieß es, dass Präregistrierung Verzerrungen reduziert.",
    "See Secs. 2 and 3 for evidence that preregistration reduces reporting bias.", "See Tab. VIII for evidence that preregistration reduces reporting bias.",
    "Preregistration, p. ex. Registered Reports, reduces reporting bias in studies.",
])
def test_an_abbreviation_or_an_ordinal_does_not_end_a_sentence(sentence):
    claim = "Präregistrierung reduziert Verzerrungen" if "Prä" in sentence else "preregistration reduces reporting bias"
    assert references.best_snippet(claim, f"Data help. {sentence} Data help.") == sentence
    assert list(references.cited_claims(f"{sentence[:-1]} [0].")) == [(f"{sentence[:-1]} .", [0])]


@pytest.mark.parametrize("first", ["We built an app.", "We ran one tab.", "This is their art.", "We shared data, code etc.", "Let us estimate x.", "It took place in May.", "I am 25.", "It took 5 sec.", "Open the tab."])
def test_a_sentence_still_ends_after_a_word_that_looks_like_an_abbreviation(first):
    second = "Preregistration reduces reporting bias in empirical studies."
    assert references.best_snippet("preregistration reduces reporting bias", f"{first} {second}") == second
    assert [claim for claim, _ in references.cited_claims(f"{first[:-1]} [0]. {second[:-1]} [1].")] == [f"{first[:-1]} .", f"{second[:-1]} ."]


@pytest.mark.parametrize("answer", [
    "Claim [0]. " + " ".join(f"[{i}]" for i in range(1, 400)) + " Next sentence.", "Claim [0]. [1]" + ")" * 400 + " next [2].",
    "See Dr. " * 2000 + "Smith [0].", "We share data etc. " * 1000 + "Smith [0].",
])
def test_repetitive_answers_are_read_in_linear_time(answer):
    assert list(references.cited_claims(answer))


@pytest.mark.parametrize("before,kept", [
    # A title keeps its first word or is left out as a whole.
    ("## Abstract Screening. ", ""), ("## Abstract Screening and Selection of Empirical Studies. ", ""), ("## Abstract Coding. ", ""),
    ("## Abstract Coding of open answers. ", ""), ("## Abstract screening. ", ""), ("# Abstract Objective Bayesian Methods. ", ""),
    ("## Abstract Methods for open science studies\n", ""), ("## Abstract Methods for screening empirical studies. ", ""), ("## Abstract Results of open science studies\n", ""),
    ("## Abstract Introduction to open science practices\n", ""), ("## Abstract Screening using Machine Learning\n", ""), ("## Abstract Selection criteria\n", ""),
    ("## Abstract Coding procedure for open answers\n", ""), ("# Abstract A systematic review\n", ""), ("# Abstract The present study\n", ""),
    ("# Abstract Objective\n", ""), ("# Abstract A Systematic Review\n", ""), ("# Abstract Results indicate\n", ""),
    ("Methods  Abstract Coding. ", "Methods  Abstract Coding. "), ("Methods  Abstract Screening. ", "Methods  Abstract Screening. "),
    # A label goes.
    ("# Abstract ", ""), ("# ABSTRACT ", ""), ("# Abstract Objective: ", "Objective: "), ("# Abstract We found that\n", "We found that "),
    ("# Abstract Results significantly improve reproducibility. ", "Results significantly improve reproducibility. "), ("# Abstract Objectives ", "Objectives "),
    ("# Abstract We found in\n", "We found in "),
    ("Title of the Study  ABSTRACT ", "Title of the Study|"), ("Title of the Study  Abstract ", "Title of the Study|"), ("The study ends.  Abstract Objective: ", "The study ends.|Objective: "),
])
def test_abstract_is_removed_only_as_a_label(before, kept):
    sentence = "Preregistration reduces reporting bias in empirical studies."
    assert "|".join(references.passage_paragraphs(before + sentence)) == kept + sentence


@pytest.mark.parametrize("passage", ["## Abstract Screening: Preregistration reduces reporting bias in empirical studies.", "## Abstract Screening: How Does It Reduce Reporting Bias in Studies?"])
def test_a_title_with_a_colon_is_not_quoted(passage):
    assert references.best_snippet("preregistration reduces reporting bias in studies", passage) == ""


@pytest.mark.parametrize("sentence", [
    "开放数据, etc. (Smith, 2020) 提高可重复性。", "Do researchers share data, code, etc. (Smith, 2020)?", "Practices, etc. (Smith, 2020) — all reduce bias.",
    "Practices, etc. (Open Science Framework (OSF)) reduce bias.", "Practices, etc. (“open” ones) reduce bias.", "Practices, etc. (‘open’ ones) reduce bias.",
    "Practices, etc. (Smith, 2020) (see Table 1) reduce bias.", "Practices (data, etc. (Smith, 2020)) reduce bias.",
])
def test_a_sentence_continues_after_etc_and_a_parenthesis(sentence):
    assert list(references.cited_claims(f"{sentence} [0]")) == [(sentence, [0])]


def test_a_long_paragraph_is_read_in_linear_time():
    sentence = "Preregistration reduces reporting bias in empirical studies."
    assert references.best_snippet("preregistration reduces reporting bias", f"{sentence} " * 2000) == sentence
    assert references.best_snippet("preregistration reduces reporting bias", f"{' ' * 20_000}\n{sentence}") == sentence
    assert references.best_snippet("preregistration reduces reporting bias", f"--- | ---{' ' * 20_000}x\n\n{sentence}") == sentence
    assert references.best_snippet("preregistration reduces reporting bias", sentence.replace(" ", " " * 10_000, 2)) == sentence


@pytest.mark.parametrize("before,after", [
    ("## Abstract Screening\n", ""), ("## Abstract and Title Screening\n", ""), ("### Abstract Coding\n\n", ""), ("# Abstract ", " More text follows."),
    ("# ABSTRACT ", ""), ("Title of the Study  Abstract ", ""), ("Method | Outcome\r\n--- | ---\r\nBlinding | Less bias\r\n", ""), ("Underlined Title\r\n---\r\n", ""), ("## Abstract Screening. ", ""), ("| Result |\n| --- |\n| Less bias |\n", ""),
    ("## Abstract Screening of All Titles and Full Texts\n", ""), ("| Method | Outcome |\n| --- | --- |\n| Blinding | Less bias |\n", ""),
    ("Method|Outcome\n---|---\nBlinding|Less bias\n\n", ""), ("", "\n| A | B |\n|:-:|---|\n| c | d |"), ("Underlined Title\n---\n", ""), ("We use |r| = .3 here.\n", ""),
])
def test_headings_and_tables_do_not_run_into_a_quote(before, after):
    sentence = "Preregistration reduces reporting bias in empirical studies."
    assert references.best_snippet("preregistration reduces reporting bias", before + sentence + after) == sentence


@pytest.mark.parametrize("passage,quote", [
    ("We read 50 papers.  Abstract Screening revealed that preregistration reduces reporting bias.", "Abstract Screening revealed that preregistration reduces reporting bias."),
    ("Does It Work?  Abstract We show that preregistration reduces reporting bias.", "We show that preregistration reduces reporting bias."),
    ("Methods:  Abstract Screening revealed that preregistration reduces reporting bias.", "Methods: Abstract Screening revealed that preregistration reduces reporting bias."),
    ("We read 50 papers.<sup>1</sup>  Abstract Coding revealed that preregistration reduces reporting bias.", "Abstract Coding revealed that preregistration reduces reporting bias."),
    ("# Abstract Screening tools show that preregistration reduces reporting bias.", "Abstract Screening tools show that preregistration reduces reporting bias."),
    ("# Abstract We found that\nPreregistration reduces reporting bias in studies.", "We found that Preregistration reduces reporting bias in studies."),
    ("# Abstract We tested\nwhether preregistration reduces reporting bias in studies.", "We tested whether preregistration reduces reporting bias in studies."),
    ("| Method | Outcome |\n| --- | --- |\n| Preregistration | Reduces reporting bias in empirical studies. |", ""),
    ("Practices, etc. (such as preregistration) reduce reporting bias in studies.", "Practices, etc. (such as preregistration) reduce reporting bias in studies."),
])
def test_an_abstract_keeps_its_words_and_a_table_gives_no_quote(passage, quote):
    assert references.best_snippet("preregistration reduces reporting bias", passage) == quote


def test_an_article_after_a_lowercase_word_is_not_a_label():
    assert [claim for claim, _ in references.cited_claims("Open the tab. A study found this [0].")] == ["A study found this ."]


@pytest.mark.parametrize("answer,expected", [
    ("Das gilt, d. h. [0] Studien zeigen Verzerrungen [1].", []), ("Open practices, etc. (包括预注册) reduce bias [0].", [("Open practices, etc. (包括预注册) reduce bias .", [0])]),
    ("开放数据（共享数据, etc. [0]）提高可重复性 [1]。", []), ("We share data, etc. (Smith, 2020) and code [0].", [("We share data, etc. (Smith, 2020) and code .", [0])]),
    ("We share data, etc. (See the appendix.) Replication helps [0].", [("Replication helps .", [0])]),
    ("We share data, etc. [0] (see Table 1) and reduce bias [1].", []), ("We share data, etc. [0] (Table 1) and reduce bias [1].", []),
    ("Data help (with code, etc. [0]) [1]. Replication helps [2].", [("Data help (with code, etc. ) .", [0, 1]), ("Replication helps .", [2])]),
    ("Open practices (preregistration, open data, etc. [0]) reduce reporting bias [1].", []),
    ("Open data, code, etc. [0] reduce bias, whereas small samples remain common [1].", []),
    ("Open practices (data, code, etc.) reduce reporting bias [0].", [("Open practices (data, code, etc.) reduce reporting bias .", [0])]),
    ("We share data, code, etc. [0] Replication matters [1].", [("We share data, code, etc.", [0]), ("Replication matters .", [1])]),
    ("Sharing helps, e. g. [0] (2020), and reduces bias [1].", []), ("开放数据，e. g. [0]，提高可重复性 [1]。", []),
    ("Wie in Abb. [0], reduziert Präregistrierung Verzerrungen [1].", []), ("Präregistrierung, bzw. [0] Registrierung reduziert Verzerrungen [1].", []),
    ("As shown in Ref. [0], preregistration reduces reporting bias; however, small samples remain common [1].", []),
    ("As shown in Ref. [0], preregistration reduces bias.", [("As shown in Ref. , preregistration reduces bias.", [0])]),
    ("See Refs. [0] and [1] for evidence on bias.", [("See Refs.  for evidence on bias.", [0, 1])]),
    ("In Ref. [0] Smith shows that bias is common.", [("In Ref.  Smith shows that bias is common.", [0])]),
    ("Data reduce bias (e. g. [0]) and save time [1].", []), ("Daten helfen (vgl. [0]).", [("Daten helfen (vgl. ).", [0])]),
    ("We share data, code etc. [0] Sharing helps [1].", [("We share data, code etc.", [0]), ("Sharing helps .", [1])]),
])
def test_an_abbreviation_before_a_source_keeps_its_sentence_whole(answer, expected):
    assert [(" ".join(claim.split()), ids) for claim, ids in references.cited_claims(answer)] == [(" ".join(c.split()), ids) for c, ids in expected]


@pytest.mark.parametrize("first", ["我们进行了三项实验。", "Data help. "])
def test_a_lowercase_name_after_a_chinese_full_stop_starts_a_sentence(first):
    sentence = "p‑hacking and preregistration are reporting topics." if " " in first else "python 是一种语言，开放数据提高了研究的可重复性和透明度，也有助于其他研究人员独立验证研究结果。"
    assert len(list(references._sentence_ends(first + sentence))) == 2


@pytest.mark.parametrize("passage", ["Preregistration ![icon](i.png) reduces reporting bias in studies.", "Preregistration![icon](i_(1).png)reduces reporting bias in studies.",
                                     "Preregistration reduces reporting bias in studies ![icon](i.png).",
                                     "Preregistration reduces reporting bias in studies [![ORCID](o.png)](https://orcid.org/0)."])
def test_an_image_leaves_nothing_in_a_quote(passage):
    assert references.best_snippet("preregistration reduces reporting bias", passage) == "Preregistration reduces reporting bias in studies."


@pytest.mark.parametrize("second", ["p-hacking is another problem.", "eLife published the results.", "iPhone users took part."])
def test_a_sentence_can_start_with_a_lowercase_letter(second):
    first = "Preregistration reduces reporting bias in empirical studies."
    assert references.best_snippet("preregistration reduces reporting bias", f"{first} {second}") == first


def test_an_unknown_abbreviation_does_not_end_a_quote_before_a_lowercase_word():
    sentence = "Preregistration, open materials esp. in psychology, reduce reporting bias."
    assert references.best_snippet("preregistration reduces reporting bias", sentence) == sentence


@pytest.mark.parametrize("numbers,shown", [("1, 2", "¹, ²"), ("1 2", "¹ ²"), ("1–3", "¹–³")])
def test_a_chinese_sentence_keeps_all_its_raised_numbers(numbers, shown):
    sentence = "开放数据提高了研究的可重复性和透明度，也有助于其他研究人员独立验证研究结果。"
    assert references.best_snippet("开放数据提高可重复性", f"{sentence}<sup>{numbers}</sup>我们进行了三项实验。") == sentence + shown


def test_a_long_sentence_without_spaces_is_cut_near_the_limit():
    passage = "Open Science 开放数据提高了研究的可重复性" + "和透明度的研究" * 60 + "。"
    snippet = references.best_snippet("开放数据提高可重复性", passage)
    assert snippet.endswith(" …") and references.SNIPPET_MAX - 5 < len(snippet) <= references.SNIPPET_MAX + 2 < len(passage)


@pytest.mark.parametrize("heading", ["# 1 Introduction", "# Introduction", "## 2. Methods", "### A Results",
                                     "# 1. **Introduction**", "# 1 **Introduction**", "# 1. _Introduction_", "# 1. Überblick", "# 1. 引言"])
def test_a_flattened_heading_still_starts_a_new_paragraph(heading):
    assert list(references.passage_paragraphs(f"The first part ends. {heading}")) == ["The first part ends."]


@pytest.mark.parametrize("before,sentence", [
    ("We ran three experiments. (See Appendix A for details.) ", "开放数据提高了研究的可重复性和透明度，也有助于其他研究人员独立验证研究结果。"),
    ("我们进行了三项实验。(见附录。)", "开放数据提高了研究的可重复性和透明度，也有助于其他研究人员独立验证研究结果。"),
    ("我们进行了三项实验。<sup>1</sup>", "开放数据提高了研究的可重复性和透明度，也有助于其他研究人员独立验证研究结果。"),
    ("我们进行了三项实验。（见附录。）", "开放数据提高了研究的可重复性和透明度，也有助于其他研究人员独立验证研究结果。"),
    ("We ran three experiments. (See Appendix A for details.) ", "البيانات المفتوحة تعزز إمكانية إعادة إنتاج نتائج البحوث العلمية."),
])
def test_a_sentence_in_another_script_can_follow_a_bracketed_one(before, sentence):
    claim = "开放数据提高可重复性" if "开" in sentence else "البيانات المفتوحة تعزز إعادة إنتاج البحوث"
    assert references.best_snippet(claim, before + sentence) == sentence


@pytest.mark.parametrize("template", [
    "{a} [0]; {b} [1].",
    "{a} [0], whereas {b} [1].",
    "{a} [0] but {b} [1].",
    "{a} [0] while {b} [1].",
    "[0] {a}; [1] {b}.",
    "{a} [0]؛ {b} [1].",
    "{a} [0]; [1] {b}.",
    "{a} [0], [1] {b}.",
    "In summary, while {a} [0], {b} [1].",
    "[0] {a}； {b} [1].",
    "According to Allen [0], {a}; according to Baker [1], {b}.",
    "Allen [0] reported {a}, whereas Baker [1] reported {b}.",
    "According to the reference [0], {a}, and {b} [1].",
    "{a} [0] compared with {b} [1].",
    "**{a} [0]**, whereas **{b} [1]**.",
    "{a} **[0]**, whereas {b} **[1]**.",
    "{a} [0] (Allen), whereas {b} [1] (Baker).",
    "{a} [0], {b} [1].", "{a} [0], and {b} [1].", "{a} [0]; {b} [1]; and data are open [0].",
])
def test_a_sentence_with_different_sources_gives_no_quote(template):
    from just_os.claims import cited_claims, cited_clauses

    a = "Sharing materials enables independent verification"
    b = "Blinding reduces observer bias in clinical trials"
    sentence = template.format(a=a, b=b)
    nodes = [chunk(str(i), f"10.1234/{i}", f"{a}. {b}.") for i in range(2)]
    assert [entry["snippet"] for entry in qualle.ReferenceProcessor().reference_list(nodes, [0, 1], answer=sentence)] == ["", ""]
    answer = f"Preregistration reduces bias [0]. {sentence} Replication takes longer [1]."
    assert [refs for _, refs in cited_claims(answer)] == [[0], [1]]
    assert len(list(cited_clauses(answer, shared=True))) == 3


@pytest.mark.parametrize("answer", [
    "Sharing materials; independent verification [0][1].",
    "Sharing materials, independent verification [0] and [1].",
    "Sharing materials, independent verification.\n[0], [1]",
    "Sharing materials and independent verification. [0], and [1]",
    "[0], [1] Sharing materials and independent verification go together.",
    "Sharing materials and independent verification ([0], [1]) are linked.",
    "Sharing materials and independent verification [0], [1] are linked.",
    "Sharing materials and independent verification [0]; [1].",
    "Sharing materials and independent verification ([0]; [1]).",
    "“Sharing materials and independent verification [0]; [1]”.",
    "Sharing materials and independent verification [0]–[1].",
    "[0] and [1] Sharing materials and independent verification go together.",
    "| Sharing materials and independent verification | **[0], [1]** |",
    "| Sharing materials and independent verification | [0][1] |",
    "| Sharing materials and independent verification | [0] | [1] |",
    r"| Sharing materials \| independent verification [0][1] |",
    "| Sharing materials `a | b` independent verification [0][1] |",
])
def test_shared_citations_retain_the_whole_claim(answer):
    from just_os.references import cited_claims

    [(claim, refs)] = list(cited_claims(answer))
    assert refs == [0, 1]
    assert "Sharing materials" in claim and "independent verification" in claim


def test_cited_clauses_retain_markers_for_their_local_claims():
    from just_os.claims import cited_clauses

    answer = ("According to the reference [0], the centre offers fellowships and workshops. "
              "A community group runs reading sessions [1], and [2].")
    assert list(cited_clauses(answer)) == [
        "According to the reference [0], the centre offers fellowships and workshops.",
        "A community group runs reading sessions [1], and [2].",
    ]
    repeated = "Reference [0] describes how sharing materials enables independent verification [0]."
    assert list(cited_clauses(repeated)) == [repeated]
    assert not list(cited_clauses("Allen [0], sharing materials helps independent verification [1]."))
    assert not list(cited_clauses("According to Allen [0], sharing materials helps independent verification [1]."))


def test_unspaced_sentences_keep_their_own_sources():
    from just_os.claims import cited_claims

    a = "开放数据允许其他研究人员独立验证研究结果"
    b = "预注册研究设计有助于减少选择性报告的风险"
    assert list(cited_claims(f"{a}[0]。{b}[1]。")) == [(a + "。", [0]), (b + "。", [1])]
    assert list(cited_claims(f"{a}[0]，{b}[1]。")) == []


def test_sentence_final_labels_are_distinct_from_initials():
    from just_os.claims import cited_claims

    answer = "A. Smith used version A. [0] Teachers used version B. [1]"
    assert list(cited_claims(answer)) == [("A. Smith used version A.", [0]), ("Teachers used version B.", [1])]
    assert list(cited_claims("A. [0] B. [1]")) == [("A.", [0]), ("B.", [1])]


@pytest.mark.parametrize("prefix", ["", "- ", "1. "])
def test_only_line_initial_list_markers_are_removed(prefix):
    from just_os.claims import cited_clauses

    answer = "**Open data** became mandatory in 2020. [0] Blinding reduces observer bias (version 2) [1]."
    assert list(cited_clauses(prefix + answer)) == [
        "Open data became mandatory in 2020. [0]", "Blinding reduces observer bias (version 2) [1]."
    ]


@pytest.mark.parametrize("answer", [
    "研究人员 [0]，[1] 报告了结果。",
    "الطلاب [0]، [1] شاركوا في الدراسة.",
    "शोधकर्ताओं [0], [1] ने परिणाम बताए।",
])
def test_caseless_continuations_preserve_joint_sources(answer):
    from just_os.claims import cited_clauses

    assert list(cited_clauses(answer)) == [answer]


@pytest.mark.parametrize("gap", ["\u202f", "\u00a0", "\t"])
def test_nonbreaking_spaces_in_source_cells_and_abbreviations(gap):
    from just_os.claims import cited_claims

    claim = "Sharing materials enables independent verification"
    row = f"| {claim} |{gap}([0]).{gap}| Blinding reduces bias |{gap}[1]{gap}|"
    assert list(cited_claims(row)) == [(claim, [0]), ("Blinding reduces bias", [1])]
    [(text, refs)] = cited_claims(f"{claim} according to Allen et{gap}al. (2018){gap}[0][1].")
    assert claim in text and refs == [0, 1]


@pytest.mark.parametrize("row", [
    "| Sharing materials enables independent verification | Yes | [0] |",
    "| [0] | Sharing materials | Enables independent verification |",
    "| Sharing materials | Enables independent verification [0] |",
    "| **資料共有 (sharing materials)** | 可能 | [0] |",
])
def test_single_cited_table_row_keeps_the_subject_column(row):
    evidence = "Sharing materials enables independent verification."
    node = chunk("First", "10.1234/a", evidence)
    refs = qualle.ReferenceProcessor().reference_list([node], [0], answer=row)
    assert refs[0]["snippet"] == evidence


@pytest.mark.parametrize("row,claims", [
    ("| $p < 0.05$ [0] | $(n=10)$ [1] |", ["$p < 0.05$", "$(n=10)$"]),
    ("| $10 for $|x|$ [0] | $|y|$ [1] |", ["$10 for $|x|$", "$|y|$"]),
    ("$x_1$ [0] | $|y|$ [1]", ["$x_1$", "$|y|$"]),
])
def test_each_formula_cell_keeps_its_own_claim(row, claims):
    from just_os.claims import cited_claims

    header = "| Metric | Result |\n| --- | --- |\n" if row.startswith("|") else "Metric | Result\n--- | ---\n"
    assert list(cited_claims(header + row)) == [(claim, [n]) for n, claim in enumerate(claims)]


@pytest.mark.parametrize("code", ["```x[0]```", "````x[0]````", "``` `a` ```"])
def test_a_line_starting_with_inline_backticks_does_not_hide_the_next_table(code):
    from just_os.claims import cited_claims, separate_tables

    answer = f"{code} [1].\n\nStudy | Result\n--- | ---\nA | B [2]\nThe threshold was |r|>.3 [3]."
    assert separate_tables(answer) == answer.replace("\nThe threshold", "\n\nThe threshold")
    assert [refs for _, refs in cited_claims(answer)] == [[1], [2], [3]]


@pytest.mark.parametrize("opening", ["```text", "~~~a`b"])
def test_an_open_code_block_still_hides_its_table(opening):
    from just_os.claims import separate_tables

    answer = f"{opening}\nStudy | Result\n--- | ---\nA | B [2]\nThe threshold was |r|>.3 [3]."
    assert separate_tables(answer) == answer


@pytest.mark.parametrize("answer,refs", [
    ("Replication matters [0]. [1]. [2]", [[0, 1, 2]]), ("Replication matters. [0]. [1]. [2].", [[0, 1, 2]]),
    ("Replication matters [0]. Sharing helps [1]. [2]. [3]", [[0], [1, 2, 3]]),
    ("Replication matters [0]. [1]. [2] Sharing helps.", [[0, 1], [2]]), ("Replication matters [0]. [1]. [2]:", [[0, 1]]),
])
def test_every_source_after_the_last_sentence_supports_it(answer, refs):
    from just_os.claims import cited_claims

    assert [found for _, found in cited_claims(answer)] == refs


def test_cached_answers_with_older_excerpts_are_not_sent_again(monkeypatch):
    from just_os import answer_cache
    from test_answer_cache import cache

    with monkeypatch.context() as previous:
        previous.setattr(answer_cache, "EXCERPT_FORMAT", answer_cache.EXCERPT_FORMAT - 1)
        older = cache()
        older.store("What is open data?", {"message": "Keywords: open data"}, "Keywords: open data")
        assert older.lookup("What is open data?") is not None
    current = cache()
    current.redis = older.redis
    assert current.lookup("What is open data?") is None


@pytest.mark.parametrize("mark", ["```", "~~~"])
@pytest.mark.parametrize("quote", ["> ", ">", " > "])
def test_numbers_in_quoted_code_are_not_sources(mark, quote):
    from just_os.claims import cited_claims

    answer = f"Sharing helps [0].\n\n{quote}{mark}\n> x[1]\n{quote}{mark}\n\nReplication matters [2]."
    assert [refs for _, refs in cited_claims(answer)] == [[0], [2]]


@pytest.mark.parametrize("answer,expected", [
    ("(Data help [0]. [1]) Code helps [2].", [[0, 1], [2]]), ("“Data help [0]. [1]” Code helps [2].", [[0, 1], [2]]),
    ("(Data help [0]. [1]) Code helps.", [[0, 1]]), ("Data help [0]. [1]. Code helps [2].", [[0, 1], [2]]),
    ("Data help [0]. [1]. [2]. Code helps [3].", [[0, 1, 2], [3]]), ("Data help [0]. [1]. Code helps.", [[0, 1]]),
    ("Data help [0]! [1]! [2]!", [[0, 1, 2]]), ("Data help [0]. [1] Code helps.", [[0], [1]]),
    ("「数据有用 [0]。[1]」代码有用 [2]。", [[0, 1], [2]]), ("« Data help [0]. [1] » Code helps [2].", [[0, 1], [2]]),
    ("« Data help [0]. [1] »", [[0, 1]]),
    ("هل تساعد البيانات [0]؟ [1]؟ [2]؟", [[0, 1, 2]]), ("डेटा मदद करता है [0]। [1]। [2]।", [[0, 1, 2]]),
    ("Data help [0]. [1] »Code helps.«", [[0], [1]]), ("« Data help [0]. [1] », Code helps [2].", [[0, 1], [2]]),
    ("(Data help. [0]. [1]) Code helps.", [[0, 1]]), ("“Data help. [0]. [1]” Code helps [2].", [[0, 1], [2]]),
    ("« Data help. [0]. [1] » Code helps [2].", [[0, 1], [2]]), ("(Data help [0]. [1]. [2]) Code helps [3].", [[0, 1, 2], [3]]),
    ("(“Data help. [0]. [1]”) Code helps.", [[0, 1]]), ("“They say ‘data help. [0]. [1]’” Code helps [2].", [[0, 1], [2]]),
    ("Data help. [0] “‘Open’ code helps” [1].", [[0], [1]]), ("(« Data help [0]. [1] ») Code helps [2].", [[0, 1], [2]]),
    ("(Data help. [0]. [1])", [[0, 1]]), ("“Data help. [0]. [1]”", [[0, 1]]), ("« Data help. [0]. [1] ».", [[0, 1]]),
])
def test_a_source_that_ends_a_sentence_supports_it(answer, expected):
    from just_os.claims import cited_claims

    assert [refs for _, refs in cited_claims(answer)] == expected


@pytest.mark.parametrize("answer", [
    "> | Practice | Effect |\n> | --- | --- |\n> | Data help [0] | Code helps [1] |", "> - Data help [0]\n> - Code helps [1]",
    "> 1. Data help [0]\n> 2. Code helps [1]", "> 1) Data help [0]\n> 2) Code helps [1]",
    "| Metric |\n| --- |\n| $|x|$ [0] |\nCode helps [1].",
    "> ~~~python\n> x[5] = 1\n> ~~~\n\nData help [0].\n\nCode helps [1].",
    "Data help [0].\n\n<code>x[5]</code>\n\nCode helps [1].",
])
def test_quotations_and_code_do_not_merge_or_add_sources(answer):
    from just_os.claims import cited_claims

    assert [refs for _, refs in cited_claims(answer)] == [[0], [1]]


@pytest.mark.parametrize("answer,claims", [
    ("Both open data [0] and open code [1] are required.", []), ("Data [0], code [1], and preprints [2] help.", []),
    ("Data [0], and code [1] help.", []), ("Both data [0], and code [1] are required.", []),
    ("Data [0], code [1] and preprints [2] help.", []), ("Data [0] and code [1] and preprints [2] help.", []),
    ("Data [0] and code [1] (see Table 1) are required.", []), ("Trust requires both data [0] and code [1].", []),
    ("Data [0], code [1] and preprints [2] and reviews [3] help.", []),
    ("Both data [0] and improved code [1] help.", []), ("Trust requires both data [0] and code that is documented [1].", []),
    ("Open data [0] and code, which is documented [1], are required.", []),
    ("Open data [0] and code, which is documented [1], improve reproducibility.", []),
    ("Data help [0] and code is rare [1] in practice.", []),
    ("Open data [0] and results not yet published [1] are required.", []),
    ("Data [0] and code [0] help.", [("Data  and code  help.", [0])]),
    ("According to Smith [0] and Jones [1], open data improves reproducibility.", []),
    ("In psychology [0] and medicine [1], preregistration reduces reporting bias.", []),
    ("When sharing data [0] and code [1], researchers should include a licence.", []),
    ("Open data [0], which is widely available, and code [1] improve reproducibility.", []),
    ("Open data [0] and code, documented openly [1], improve reproducibility.", []),
    ("Data [0], and code [1], and preprints [2] help.", []), ("Neither data [0], nor code [1] helps.", []),
    ("Open data [0]; open code [1]; and preprints [2] help.", []),
])
def test_sources_that_share_a_verb_are_not_quoted_separately(answer, claims):
    from just_os.claims import cited_claims

    assert list(cited_claims(answer)) == claims


@pytest.mark.parametrize("sentence", [
    "Preregistration reduces reporting bias (see Fig. 1 for details across published studies).",
    "Preregistration bias is computed from Eq. 2 using standard statistical power assumptions.",
    "As shown in Figs. 2 and 3, preregistration bias decreased steadily after journal mandates.",
    "Study No. 4 tested whether preregistration reduces selective reporting bias in clinical trials.",
    "See pp. 10-15 for the full table of preregistration bias across psychology journals.",
    "Dr. Nosek showed that preregistration reduces reporting bias in empirical psychology.",
    "Preregistered studies vs. exploratory studies showed less preregistration bias overall.",
    "Preregistration reduces bias in published research by approx. 20 percent overall.",
])
def test_an_abbreviation_does_not_cut_the_quoted_sentence(sentence):
    from just_os.references import best_snippet

    assert best_snippet("preregistration reduces bias", sentence) == sentence


def test_a_reply_still_ends_before_the_next_quoted_sentence():
    from just_os.references import best_snippet

    passage = "The short answer is no. We found that preregistration reduces bias between fields of psychology."
    assert best_snippet("preregistration reduces bias", passage) == passage.split("no. ")[1]


@pytest.mark.parametrize("passage,quote", [
    ("The parameter H<sub>0</sub> represents the <i>null</i> hypothesis in significance testing.",
     "The parameter H0 represents the null hypothesis in significance testing."),
    ("See [the null hypothesis](https://en.wikipedia.org/wiki/Null_(statistics)) for details on significance testing.",
     "See the null hypothesis for details on significance testing."),
    ("See [the null hypothesis](https://forrt.org/a_(b_(c))) for details on significance testing.",
     "See the null hypothesis for details on significance testing."),
])
def test_markup_does_not_reach_the_quote(passage, quote):
    from just_os.references import best_snippet

    assert best_snippet("null hypothesis significance testing", passage) == quote


@pytest.mark.parametrize("passage", [
    "The replication project<sup>30,31 gave students experience with preregistration reducing bias.",
    "Preregistration bias scales with 2<sup>n</sup> across empirical sample size replications.",
    "The replication project<sup>a</sup> showed that preregistration reduces reporting bias.",
])
def test_a_remaining_superscript_is_not_flattened_into_the_quote(passage):
    from just_os.references import best_snippet

    assert best_snippet("preregistration reduces bias", passage) == ""


@pytest.mark.parametrize("passage,quote", [
    ("> 2020 studies showed that preregistration reduces reporting bias across fields.",
     "2020 studies showed that preregistration reduces reporting bias across fields."),
    ("We ran three experiments. (See Appendix A for details.) Preregistration reduces reporting bias in empirical studies.",
     "Preregistration reduces reporting bias in empirical studies."),
    ("We ran three experiments. (See Appendix A for details.) 2020 studies showed that preregistration reduces reporting bias.",
     "2020 studies showed that preregistration reduces reporting bias."),
    ("We ran three experiments. (Siehe Anhang.) Änderungen zeigen, dass preregistration reduces reporting bias.",
     "Änderungen zeigen, dass preregistration reduces reporting bias."),
    ("We ran three experiments. (See Appendix A for details.) 2020–2024 studies showed that preregistration reduces reporting bias.",
     "2020–2024 studies showed that preregistration reduces reporting bias."),
    ("We ran three experiments. (Ek bölümüne bakınız.) İstanbul researchers found that preregistration reduces reporting bias.",
     "İstanbul researchers found that preregistration reduces reporting bias."),
    ("We tested hypothesis # 1. Preregistration reduces reporting bias in empirical studies.",
     "Preregistration reduces reporting bias in empirical studies."),
    ("The dataset contains items # 1 through # 10. Preregistration reduces reporting bias in empirical studies.",
     "Preregistration reduces reporting bias in empirical studies."),
    ("We analyzed sample # 1 in our replication study of preregistration and reporting bias.",
     "We analyzed sample 1 in our replication study of preregistration and reporting bias."),
    ("***Results***\n> 2020 studies showed that preregistration reduces reporting bias.",
     "2020 studies showed that preregistration reduces reporting bias."),
    ("We ran three experiments. (See Appendix A for details.) 2020–2024, a period of reform, saw preregistration reduce reporting bias.",
     "2020–2024, a period of reform, saw preregistration reduce reporting bias."),
    ("We ran three experiments. (See Appendix A for details.) Čapek and Đorđević showed that preregistration reduces reporting bias.",
     "Čapek and Đorđević showed that preregistration reduces reporting bias."),
    ("We ran three experiments. (See Appendix A for details.) Đorđević showed that preregistration reduces reporting bias.",
     "Đorđević showed that preregistration reduces reporting bias."),
    ("**Results**\n> 2020 studies showed that preregistration reduces reporting bias.",
     "2020 studies showed that preregistration reduces reporting bias."),
    ("The authors discussed this finding.\n> 2020 studies showed that preregistration reduces reporting bias.",
     "2020 studies showed that preregistration reduces reporting bias."),
    ("The authors note:\n> 2020 studies showed that preregistration reduces reporting bias.",
     "The authors note: 2020 studies showed that preregistration reduces reporting bias."),
    ("Preregistration reduces bias in studies with scores\n> 10 on the reporting scale.",
     "Preregistration reduces bias in studies with scores > 10 on the reporting scale."),
])
def test_quotations_and_bracketed_sentences_keep_the_useful_sentence(passage, quote):
    from just_os.references import best_snippet

    assert best_snippet("preregistration reduces reporting bias", passage) == quote


@pytest.mark.parametrize("answer,claims", [
    ("The review notes [0]:\n> 1) Data help [1]\n> 2) Code helps [2]",
     [("The review notes :", [0]), ("Data help", [1]), ("Code helps", [2])]),
    ("Two points matter\n> 1) Data help [0]\n> 2) Code helps [1]", [("Data help", [0]), ("Code helps", [1])]),
    ("They agree. [0]\n> 2020 data help [1]", [("They agree.", [0]), ("2020 data help", [1])]),
    ("Bias falls for scores\n> 10 [0].", [("Bias falls for scores > 10 .", [0])]),
    ("Bias falls for scores (approx.\n> 10) [0].", [("Bias falls for scores (approx. > 10) .", [0])]),
    ("**Results**\n\nData help. [0]\n> 2020 data help [1]", [("Data help.", [0]), ("2020 data help", [1])]),
    ("Bias falls for scores\n> -10 [0].", [("Bias falls for scores > -10 .", [0])]),
])
def test_a_quotation_directly_below_text_is_not_a_comparison(answer, claims):
    from just_os.claims import cited_claims

    assert list(cited_claims(answer)) == claims
