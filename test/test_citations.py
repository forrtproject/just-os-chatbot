"""Citation decisions from raw writer output through saved history and repeat edits."""

import json
from types import SimpleNamespace

from bs4 import BeautifulSoup
import pytest

from just_os import citations, forrt_checks, qualle
from just_os.citation_math import SOURCE_MARK, cell_breaks
from test_forrt_pages import make_pages
from test_qualle import FakeClient, FakeStream, chunk, completion
from test_query_embeddings import CountingEmbed, full_turn_qualle
from test_transform_followup import MemoryChatManager


PAGES = {n: {"title": f"Page {n}", "url": f"https://forrt.org/{n}/"} for n in range(1, 5)}


def shown(saved):
    """Saved sources beside a dollar sign carry an invisible mark."""
    return saved.replace(SOURCE_MARK, "")


@pytest.mark.parametrize("marker", ["[3][1]", "[ 3, 1 ]", "[3; 1]", "【3, 1】", "【3†source】[1]",
                                    "[cite:3][cite:1]", "[cite:3, cite:1]", "[cite: 3; cite: 1]"])
def test_markers_survive_two_edits_without_reinterpreting_intervals(marker):
    processor = qualle.ReferenceProcessor()
    literals = r"95% CI [0, 1]. Bounds [10, 13] and [1, 4]. Literal \[1\]. Use `x[2]`."
    result = processor.render_forrt_answer(f"Result {marker}. {literals}", PAGES)
    for _ in range(3):
        html, _, refs, saved, snapshot = result
        soup = BeautifulSoup(html, "html.parser")
        assert soup.get_text() == "Result [1][2]. 95% CI [0, 1]. Bounds [10, 13] and [1, 4]. Literal [1]. Use x[2]."
        badges = soup.select("a.reference-link")
        assert [json.loads(a["data-reference"])["url"] for a in badges] == [PAGES[n]["url"] for n in (3, 1)]
        assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (3, 1)]
        assert snapshot["pages"] == {"1": PAGES[3], "2": PAGES[1]}
        assert citations.citation_ids(saved, {1, 2}) == [1, 2]
        result = processor.render_from_snapshot(saved, snapshot)


@pytest.mark.parametrize("literal", [
    "95% CI [0, 1]", "99% CrI [2; 4]", "Range [2, 3]", "limits [10, 13]", "[1, 4]",
    r"\[2\]", "&#91;3&#93;", "$CI=[1,2]$", "[2](https://forrt.org/)",
    "$$a[1] = 0$$", "$$\nx \\in [1, 2]\n$$", "Vector x = [1, 2, 3]",
    '> Quote\n>\n>     data[1] = 0', "Example:\r\n\r\n    x = data[1]\r\n\r\n",
    '<a href="https://forrt.org/">See [1]</a>',
])
def test_literal_numbers_cannot_supply_evidence(literal):
    assert not citations.citation_ids(literal, range(5))
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snap = processor.render_forrt_answer(literal + "\n\nDetails [3].", PAGES)
    assert [r["title"] for r in refs] == ["Page 3"]
    assert processor.render_from_snapshot(saved, snap)[0] == html


def test_explicit_markers_keep_other_brackets_literal():
    text = "Labels [2] and [3, 1] are examples [cite:4]. See [cite:99].\n\nThe label is [1]."
    html, _, refs, saved, snap = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert BeautifulSoup(html, "html.parser").get_text().startswith("Labels [2] and [3, 1] are examples [1].")
    assert [r["title"] for r in refs] == ["Page 4"] and "99" not in saved
    assert qualle.ReferenceProcessor().render_from_snapshot(saved, snap)[0] == html


def test_currency_and_streamed_groups():
    text = "The fee is $500 [cite: 1, cite:2] (in US$). More [cite:3]."
    assert citations.citation_ids(text, PAGES) == [1, 2, 3]
    assert citations.preview(text + " [cite:1,") == "The fee is $500 [1][2] (in US$). More [3]. "
    for suffix in ("(in US$)", "($p < .05$)"):
        clean = forrt_checks.clean_citations(text.replace("(in US$)", suffix), len(PAGES))
        html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(clean, PAGES)
        assert len(refs) == 3
        assert qualle.ReferenceProcessor().render_from_snapshot(saved, snapshot)[0] == html


@pytest.mark.parametrize("price", ["$500", "**$500**", "($500)", "$500/year", "$500; see details", "$500+"])
def test_prices_leave_saved_citations_outside_math(price):
    for suffix in (" (in CAD$)", " (x$)", " (in R$)", " ($p < .05$)", "; symbol “$”", " — prices in NZ$"):
        text = f"Fee {price} [cite:2]{suffix}."
        clean = forrt_checks.clean_citations(text, len(PAGES))
        assert citations.citation_ids(clean, PAGES) == [2]
        assert citations.for_editor(clean, PAGES) == text


def test_editor_distinguishes_numeric_formulas_from_prices():
    text = ("Fee $500[1] (x$). Use $2x[1]$, $2 + [1]$, $2 [1] - 3$, $2x[1] = CI$, "
            r"$CI=[1]$, $\mathrm{array}[1]$ and $95% CI [1, 2]$.")
    assert citations.for_editor(text, {1, 2}) == text.replace("$500[1]", "$500[cite:1]")


@pytest.mark.parametrize("gap", ["", " ", "  ", "\t"])
def test_formula_indices_are_literal_across_operators_and_edits(gap):
    for op in "=+−-*/≤≥×÷±":
        for operand in ("CI", "SD", "beta", "coef2", "X", "beta_t", "theta_{i}", "αβ", r"\beta", "(beta)"):
            for tail in ("", " + 3", " + gamma_t"):
                formula = f"$2x {op} {operand}{gap}[1]{tail}$"
                text = f"{formula} [2]."
                assert citations.citation_ids(text, {1, 2}) == [2]
                assert citations.for_editor(text, {1, 2}) == f"{formula} [cite:2]."


@pytest.mark.parametrize("formula", [
    "$x[1]$foo", r"$\beta[1]$(estimate)", "$2x + coef[1]$2", "$f(x[1])$th term",
    "$0.5*x[1] + beta y$", "$1-x[1] + alpha y$", "$2(x[1]) + beta y$", "$(x, y)[1] + alpha z$",
    "$2 [1]$2", "$2 [1] - 3$2", "$2 [1] CI$2",
    "$2 [1] + x$2", "$2 [1] - a$2", "$2 [1] + x'$2",
    "($|x[1]|$) and ($y[2]=0$)", "**$|x[1]|$** and **$|y[2]|$**",
    "($x[1]'$) and ($y[2]=0$)", "($2 [1]$)，见$y[2]=0$",
    "$2 [1] + | X$", "$2 [1] + | US$", "$2 | x [1] US$", "$x[1]'$—$x[1]$",
    "$2xy[1] US$", "$2.5ab[1] USD$", "$3beta[1] CA$", "$2(x+y)[1] NZ$",
    "$2x + beta [1]$", r"$2x[1] \approx CI$", r"$2x[1] \leq SD$", "$2x[1] ≈ CI$",
    "$2x + x[1] y$", "$2x[1] Y$", r"$2x[1] \cdot \beta$", "$2x[1] (y + z)$",
    "$2 [1] Y$", "$2x[1]'$", r"$2x[1] \approx 2 CI$", "$2x[1] + beta CI$",
    "$2 + x[1] RR$", "$2 [1] CI$", "$2 [1] SD$", "$2 [1] OR$", "$2 [1] Hz$", "$2 [1] AB$",
    "$2 + x[1] - CI$", "($2x[1]'$)", "*$2x[1]'$*", "$2x[1]'$，见",
    r"$2x[1] \in (0, 1]$", r"$1 - x[1], \text{where } x > 0$",
    r"$2 \cdot x[1], \text{for } i \ge 1$", r"$2\beta[1], \text{for } i = 1$",
    "$2 * beta[1] - gamma * SD$", "$1 + x[1] - alpha CI$",
])
def test_rebased_source_does_not_turn_a_formula_index_into_a_link(formula):
    processor = qualle.ReferenceProcessor()
    assert citations.citation_ids(f"{formula} [2].", PAGES) == [2]
    assert citations.for_editor(f"{formula} [2].", PAGES) == f"{formula} [cite:2]."
    html, _, refs, saved, snapshot = processor.render_forrt_answer(f"{formula} [2].", PAGES)
    assert [r["title"] for r in refs] == ["Page 2"]
    assert len(BeautifulSoup(html, "html.parser").select(".reference-link")) == 1
    assert shown(saved) == f"{formula} [1]."
    edited = citations.for_editor(saved, {1})
    assert edited == f"{formula} [cite:1]."
    assert processor.render_from_snapshot(edited, snapshot)[0] == html


@pytest.mark.parametrize("text", [
    "Fee $500 [cite:3] for students—$x[2]=0$.", "Fee $500 [cite:3]/year—$x[2]=0$.",
    "Fee $500 [cite:3] (members)—$［2］+x$.", "Fee $500 [cite:3] (2024), **$x[2]=0$**.",
    "费用为$500[cite:3]（学生），$x[2]=0$。", "Fee $500 [cite:3], see **$x[2]$**.",
    "For *$x'$* [cite:3], prices in US$ or CA$.", "（$|t|$）[cite:3]，见$y[2]=0$。",
    "For ($x[1]!$) [cite:3] and ($y[2]=0$).", "Fee $500—$x[2]$ [cite:3].",
    "费用为$500[cite:3]，$α[2]=0$。", "Fee $500 [cite:3]—$-x[2]$.", "Fee $500 [cite:3]—$|x[2]|$.",
    "Fee $500 [cite:3]—$α[2]$.", "Fee $500 [cite:3]-$[2]+x$.",
    "Fee $500 (2024) [cite:3]—$x[2]=0$.", "Fee $500 a year [cite:3] **$x[2]=0$**.",
    "Fee $500 + VAT [cite:3]—$x[2]=0$.", "费用为$500（2024）[cite:3]，$x[2]=0$。",
    "Prices in US$—$x[2]=0$ [cite:3].", "Prices in US$**$x[2]=0$** [cite:3].",
    "Fee $500 [cite:3] (US$)—$x[2]=0$.", "费用为$500[cite:3]（US$），$x[2]=0$。",
    "Fee $500 [cite:3]$x[2]=0$.",
    "Fee $500 - 600 [cite:3] - US$.", "Fee $20.50 – 30.50 (tax included) [cite:3] in CA$.",
    "Fee $1,250 — 1,500 per article [cite:3] (in US$).",
    "Fee $500 (tax included) [cite:3] in US$.", "Fee **$500** (incl. 20% VAT) [cite:3] US$.",
    "Fee $2,000 (students only) [cite:3]—$α[2]$.", "$500 per article [cite:3] US$.", "$10/month [cite:3] (in USD$).", "$2k [cite:3] — NZ$.",
    "$500 [cite:3] - in US$.", "$500 [cite:3] *in US$*.", "$500 [cite:3] _in US$_.",
    "**$500**[cite:3] (in US$).", "($500)[cite:3] (in US$).", "费用为$500美元[cite:3]（US$）。",
    "$500 [cite:3]/year (in US$).", "$500 [cite:3]/year in US$.", "$500 [cite:3]/article in US$.",
    'Fee "$500 [cite:3]" in US$.', "Fee $500 [cite:3] + tax in US$.", "Fee $500 [cite:3] NZD$.",
    "Fee $500 [cite:3] (2024) US$.", "Fee $500 [cite:3] 2024 US$.", "Fee $500 [cite:3] as of 2020/21 R$.",
    "Fee $500 [cite:3] **$x[2]=0$**.", "费用为$500[cite:3]，$x[2]=0$。", "Fee $500 [cite:3]-$x[2]=0$.",
    "Fees (US$) are waived [cite:3] (not CA$).", "Fee in US$. Waivers apply [cite:3] for US$.",
    "|Currency|Note|\n|---|---|\n|US$|Waived [cite:3] (CA$)|", "Fee $.50 [cite:3] (in US$).",
    "Fee $500 [cite:3] (n = 5) in US$.", "Fee $500 [cite:3], where n = 2 in US$.",
    "Fee $500 [cite:3] - US$.", "Fee $500 [cite:3] *in* US$.",
    "Fee $500 [cite:3]. Prices are in 2024 US$.",
    "Fee $500 [cite:3], expressed in constant **2020** NZ$.",
    "Fee $500 [cite:3]. The comparison price was 1,250.50 R$.",
    "费用为$500美元[cite:3]，以 2024 US$ 计。",
    "The APC is $2,000 per article [cite:3]. Prices are in 2024 US$.",
    "Registration is $500 for open access [cite:3], in US$.",
    "APCs range from $500–1,000 [cite:3] in US$.", "The fee is **$500 [cite:3]** — US$.",
    "Funding of $1.5M [cite:3] in Can$.", "Grants of $500k [cite:3]. Amounts in 2024 US$.",
    "Fee $500 [cite:3] US$.", "Fee $500 [cite:3] CA$.",
    'Fee $500 [cite:3], "$x[2]=0$".', "Fee $500 [cite:3]（$x[2]=0$）。", "Fee $500 [cite:3]—$x[2]=0$.",
    r'Fee $500 [cite:3] "$\beta[2]$".', 'Fee $500 [cite:3] "$(x[2])$".',
])
def test_price_notes_preserve_the_cited_page_on_render_and_edit(text):
    processor = qualle.ReferenceProcessor()
    clean = forrt_checks.clean_citations(text, len(PAGES))
    html, _, refs, saved, snapshot = processor.render_forrt_answer(clean, PAGES)
    assert [r["title"] for r in refs] == ["Page 3"]
    assert BeautifulSoup(html, "html.parser").select_one(".reference-link").text == "[1]"
    edited = citations.for_editor(saved, {1})
    assert edited == text.replace("[cite:3]", "[cite:1]")
    assert processor.render_from_snapshot(edited, snapshot)[0] == html


@pytest.mark.parametrize("text", ["Fee $500 [cite:3][cite:2] - US$.", "费用为$500美元[cite:3][cite:2]，以 2024 US$ 计。"])
def test_price_keeps_both_adjacent_sources(text):
    saved = forrt_checks.clean_citations(text, len(PAGES))
    assert citations.citation_ids(saved, PAGES) == [3, 2]
    assert citations.for_editor(saved, PAGES) == text


@pytest.mark.parametrize("example", [
    "In R use `df$x` [cite:3] (the `$` operator extracts columns).",
    "Anchors like `foo$` [cite:3] match `bar$`.",
    "Use `export VAR=$1` [cite:3] and `$` in bash.",
    "Access `df$score` [cite:3] (APC in US$).",
    "See [R](https://forrt.org/x$y) [cite:3] (APC in US$).",
    "See <https://forrt.org/x$y> [cite:3] (APC in US$).",
])
def test_dollars_in_code_and_links_stay_literal_during_citation_cleanup(example):
    processor = qualle.ReferenceProcessor()
    clean = forrt_checks.clean_citations(example, len(PAGES))
    assert shown(clean) == example.replace("[cite:3]", "[3]")
    result = processor.render_forrt_answer(clean, PAGES)
    for _ in range(3):
        html, _, refs, saved, snapshot = result
        assert [r["title"] for r in refs] == ["Page 3"]
        assert "&#36;" not in html and "&amp;#36;" not in html
        assert shown(saved) == example.replace("[cite:3]", "[1]")
        edited = citations.for_editor(saved, {1})
        assert edited == example.replace("[cite:3]", "[cite:1]")
        result = processor.render_from_snapshot(edited, snapshot)


def test_verification_scores_the_original_dollars_before_serialization():
    from test_pipeline_options import checker, node

    retriever = checker([])
    scored = []
    retriever.reranker.predict = lambda pairs: scored.extend(pairs) or [1.0]
    answer = "The fee is $500 [cite:0] A$."
    assert retriever.unsupported_citations(answer, [node("Fees", "Cost per article")]) == set()
    assert [claim for claim, _ in scored] == [answer.replace("[cite:0]", "")]
    saved = citations.markdown(citations.tag(answer, {0}))
    assert citations.citation_ids(saved, {0}) == [0]


def test_explicit_marker_survives_ambiguous_dollars_in_saved_markdown():
    text = "Fee $500 [cite:3] A$. Estimate $2x[1]$."
    processor = qualle.ReferenceProcessor()
    result = processor.render_forrt_answer(forrt_checks.clean_citations(text, len(PAGES)), PAGES)
    for _ in range(3):
        html, _, refs, saved, snapshot = result
        assert [r["title"] for r in refs] == ["Page 3"]
        assert BeautifulSoup(html, "html.parser").get_text() == text.replace("[cite:3]", "[1]")
        edited = citations.for_editor(saved, {1})
        assert "[cite:1]" in edited and "$2x[1]$" in edited
        result = processor.render_from_snapshot(edited, snapshot)


def test_unrecognized_price_separator_cannot_expose_a_following_formula_index():
    draft = "Cost $500 [cite:3] per student →$x[2]=0$."
    saved = forrt_checks.clean_citations(draft, len(PAGES))
    assert "$x[2]=0$" in saved
    assert citations.citation_ids(saved, PAGES) == [3]
    assert citations.for_editor(saved, PAGES).endswith("[cite:3] per student →$x[2]=0$.")


@pytest.mark.parametrize("separator", [" - ", " – ", "—", "\u00a0–\u00a0"])
def test_saved_price_range_retains_its_source_but_subtraction_keeps_literal_indices(separator):
    text = f"Fee $500{separator}600 [1] - US$. Formula $2 - 3x[2] - CI$."
    assert citations.citation_ids(text, PAGES) == [1]
    assert citations.for_editor(text, PAGES) == text.replace("[1]", "[cite:1]")


@pytest.mark.parametrize("text", [
    "$500 [1]–$600 [2]", "$500 [1]-$600 [2]", "$500 [1]/$600 [2]",
    "Fees are **$500** [1] and **$600** [2].", "The fee is $500 [1]. The grant is **$600** [2].",
    "$500 [1] (members)—$600 [2] (non-members).", "$500 [1]/year—$600 [2]/year.",
    "$500 [1] (~$600 [2]).", "$500 [1] (<$600 [2]).", "$500 [1] (>$600 [2]).",
    "The fees are $500 [1] and *~$.75* [2].", "The fees are $500 [1] and ~_CA$800_ [2].",
    "$500 [1] and **≤$600 per article** [2].", "$500 [1] and ≥__US$600 (tax included)__ [2].",
    "|$500 [1]|$600 [2]|", "A$500 [1], A$600 [2].", "C$500 [1], C$600 [2].",
    "R$500 [1], R$600 [2].", "$500 (2024) [1]—$.50 [2].",
])
def test_successive_prices_keep_each_source_during_edits(text):
    explicit = text.replace("[1]", "[cite:1]").replace("[2]", "[cite:2]")
    assert citations.citation_ids(text, PAGES) == [1, 2]
    assert shown(forrt_checks.clean_citations(explicit, len(PAGES))) == text
    assert citations.for_editor(text, PAGES) == explicit


@pytest.mark.parametrize("draft", [
    "Fee $500 for *members* [cite:1]—$600 for *others* [cite:2] in US$.",
    "Fee $500 (n = 20) [cite:1]—$600 (n = 30) [cite:2] in US$.",
    "Cost $500 [cite:1] per student →$600 [cite:2] A$.",
    "Cost $500 (n = 20) [cite:1]—$600 (n = 30) [cite:2]—$x[3]$.",
])
def test_consecutive_cited_prices_survive_serialization(draft):
    processor = qualle.ReferenceProcessor()
    text = forrt_checks.clean_citations(draft, len(PAGES))
    result = processor.render_forrt_answer(text, PAGES)
    for _ in range(2):
        html, _, refs, saved, snapshot = result
        assert [r["title"] for r in refs] == ["Page 1", "Page 2"]
        assert len(BeautifulSoup(html, "html.parser").select(".reference-link")) == 2
        edited = citations.for_editor(saved, {1, 2})
        assert edited == draft
        result = processor.render_from_snapshot(edited, snapshot)


def test_unpaired_emphasis_does_not_split_a_formula_before_a_number():
    for op in ("*≤", "_≥", "≈_", "≤*"):
        formula = f"$2 [1] {op}$2"
        assert citations.for_editor(formula, PAGES) == formula
        assert citations.citation_ids(formula, PAGES) == []


@pytest.mark.parametrize("separator", ["-", "—", "–", "，", "；", "。", " **", " /", "「"])
def test_followup_protection_keeps_the_price_citation_on_every_pass(separator):
    # A follow-up discussion protects indices with full-width brackets before validation.
    processor = qualle.ReferenceProcessor()
    for index in ("[2]", "［2］"):
        text = f"Fee $500 [1]{separator}${index}+x$."
        assert citations.citation_ids(text, PAGES) == [1]
        result = processor.render_forrt_answer(text, PAGES)
        for _ in range(2):
            _, _, _, saved, snapshot = result
            edited = citations.for_editor(saved, {1})
            assert edited == text.replace("[1]", "[cite:1]")
            result = processor.render_from_snapshot(edited, snapshot)
            assert shown(result[3]) == text
            assert [r["url"] for r in result[2]] == [PAGES[1]["url"]]


def test_price_displays_and_adjacent_formula_citations():
    price = "Fee $500 [0][1]. Fees are listed in €/$ for authors."
    assert citations.citation_ids(price, range(3)) == [0, 1]
    assert citations.for_editor("$x[1]$[2].", PAGES) == "$x[1]$[cite:2]."


@pytest.mark.parametrize("row", [
    "| $500 | [3] | APC | US$ |", "| $500 (2024) | Report[3] | APC | US$ |",
    "|$500|报告[3]|APC|CA$|", "|$500|Report [3]|APC|$600|",
    "$500 | Report [3] | CA$ | 2025",
    "|$2,000 per article|APC [3]|US$|2025|",
    "|US$|APC|Report [3]|**$350**|",
    "|$500|[3]|APC|$x[2]$|", "$500|Report [3]|APC|$x[2]$", "$500|[3]|APC|$-5",
    "$500|[3]|APC|($/yr)", "|$500|Report [3]|APC|$ x[2] $|", "$500|Report [3]|APC|$ x[2] $",
])
def test_table_price_and_source_in_different_columns(row):
    text = "| A | B | C | D |\n| --- | --- | --- | --- |\n" + row
    assert list(cell_breaks(text)) == [i for i, char in enumerate(text) if char == "|"]
    assert citations.citation_ids(text, PAGES) == [3]
    assert citations.for_editor(text, PAGES) == text.replace("[3]", "[cite:3]")
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, PAGES)
    assert [ref["title"] for ref in refs] == ["Page 3"]
    soup = BeautifulSoup(html, "html.parser")
    assert len(soup.select("tbody td")) == 4
    assert [a.text for a in soup.select("td .reference-link")] == ["[1]"]
    assert shown(saved) == text.replace("[3]", "[1]")
    assert processor.render_from_snapshot(citations.for_editor(saved, {1}), snapshot)[0] == html


@pytest.mark.parametrize("middle", [[], ["Report [3]"], ["Report [3]", "APC"]])
@pytest.mark.parametrize("sep", ["|", " | "])
@pytest.mark.parametrize("unit", ["$ per year", "$ x[2] $", "$x[2]$", "note $ x[2] $",
                                  "Note—$x[2]$", "**$x[2]$**", "$ x[2] $ note"])
def test_cited_fee_and_unit_cells_keep_distinct_sources(middle, sep, unit):
    row = ["$10", *middle, f"{unit} [1]"] if middle else ["$10 [3]", f"{unit} [1]"]
    text = "\n".join(sep.join(cells) for cells in [
        ["Study", "Cost in $", *["Source", "Type"][:len(middle)], "Unit in $"],
        ["---"] * (len(row) + 1), ["Alpha", *row],
    ])
    assert list(cell_breaks(text)) == [i for i, char in enumerate(text) if char == "|"]
    assert citations.citation_ids(text, PAGES) == [3, 1]
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, PAGES)
    assert [r["title"] for r in refs] == ["Page 3", "Page 1"]
    soup = BeautifulSoup(html, "html.parser")
    assert [a.text for a in soup.select("td .reference-link")] == ["[1]", "[2]"]
    edited = citations.for_editor(saved, {1, 2})
    assert edited == text.replace("[1]", "[cite:2]").replace("[3]", "[cite:1]")
    assert processor.render_from_snapshot(edited, snapshot)[0] == html


@pytest.mark.parametrize("border", ["", "|"])
@pytest.mark.parametrize("row", [
    "$500 [3] | Paid in US$", "$500 [3] | (in US$)", "$500 [3]. | US$",
    "$500 [3] (annual) | US$", "$500 [3]|approx. US$600 [2]", "$500 [3] | $x[1]$",
    r"$500 [3] | $x[1] \| y$",
])
def test_table_cells_cannot_share_dollar_delimiters(row, border):
    text = "\n".join(border + line + border for line in ("Fee | Note", "--- | ---", row))
    explicit = text.replace("[3]", "[cite:3]").replace("[2]", "[cite:2]")
    expected = [3, 2] if "[2]" in text else [3]
    assert shown(forrt_checks.clean_citations(explicit, len(PAGES))) == text
    assert citations.citation_ids(text, PAGES) == expected
    assert citations.for_editor(text, PAGES) == explicit
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, PAGES)
    assert [r["title"] for r in refs] == [PAGES[n]["title"] for n in expected]
    assert len(BeautifulSoup(html, "html.parser").select("td .reference-link")) == len(expected)
    assert processor.render_from_snapshot(citations.for_editor(saved, {1, 2}), snapshot)[0] == html


@pytest.mark.parametrize("literal", [
    "$$\n|x[1]|\n$$", "$$\n|a| = |b[1]|\n$$",
    "| <code>$x[1] | y$</code> |", "| <pre>$x[1] | y</pre> |",
    '| <a href="https://forrt.org/">$x[1] | y</a> |',
])
def test_literal_bars_are_not_cell_boundaries(literal):
    borders = [0, len(literal) - 1] if literal.startswith("|") else []
    assert list(cell_breaks(literal)) == borders
    text = literal + "\n\nDetails [2]."
    assert citations.citation_ids(text, PAGES) == [2]
    edited = citations.for_editor(text, PAGES)
    assert edited == literal + "\n\nDetails [cite:2]."
    assert shown(forrt_checks.clean_citations(edited, len(PAGES))) == text


@pytest.mark.parametrize("gap", ["", "The results follow.\n", "~~~\nexample\n~~~\n", "\n"])
def test_formula_bars_after_a_table_do_not_reopen_it(gap):
    table = "A | B | C\n--- | --- | ---\nStudy | A | Data [2]\n"
    for expression in ("|x[1]|", "2|r[1]|", "P(A | B)[1]", "P(A|B)[1]",
                       "|x[1]| = 1", "2|r[1]| > .6", "|x[1]|^2", "|x[1]| + 1",
                       "x[1] = |y|", "x + |y[1]| + 2", r"|x[1]| \leq 1",
                       "r[1] = P(A|B)", "E[X[1] | Y]", "2|r[1]| + X", "2|r[1]| = CI",
                       "2x[1] | Y", " E[X[1] | Y] ", "2|x[1]| V", " 2|x[1]| kg ", "2|x[1]| Hz"):
        text = table + gap + f"See ${expression}$ [3]."
        assert list(cell_breaks(text)) == list(cell_breaks(table))
        assert citations.citation_ids(text, PAGES) == [2, 3]
        assert citations.for_editor(text, PAGES) == text.replace("[2]", "[cite:2]").replace("[3]", "[cite:3]")
    for tail in ("—$E[X[1]|B]$", " and $ E[X[1] | B] $", " and $ 600"):
        fee = table + gap + f"Fee $500 [3]{tail} [4]."
        assert citations.citation_ids(fee, PAGES) == [2, 3, 4]
    if gap:
        assert list(cell_breaks(table + gap + "One | two")) == list(cell_breaks(table))


@pytest.mark.parametrize("row", ["US$|A|$500", "$20|A|$30", "$20|A|$.50", "$500|[1]|Paid in US$",
                                 "|$|A [1]|$|"])
def test_compact_price_columns_are_not_absolute_values(row):
    table = "Price|Plan|Note\n---|---|---\n" + row
    assert list(cell_breaks(table)) == [i for i, char in enumerate(table) if char == "|"]
    assert citations.citation_ids(table, PAGES) == ([1] if "[1]" in row else [])
    assert citations.for_editor(table, PAGES) == table.replace("[1]", "[cite:1]")


def test_quoted_price_table_preserves_the_source():
    text = "> | Fee | Note |\n> | --- | --- |\n> | $500 [1] | Paid in US$ |"
    assert citations.for_editor(text, PAGES) == text.replace("[1]", "[cite:1]")
    html = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)[0]
    assert BeautifulSoup(html, "html.parser").select_one("blockquote td .reference-link").text == "[1]"


def test_table_boundaries_precede_link_and_code_masking():
    header = "Plan | Fee | Note\r\n:--- | ---: | ---\r\n"
    row = r"[Plan](https://forrt.org/1/) and `code` \| option | $500 [3] | Paid in US$"
    text = header + row + "\r\n\r\nOutside the table, $|x[1]|$."
    assert list(cell_breaks(text)) == [
        i for i, char in enumerate(header + row) if char == "|" and text[i - 1] != "\\"
    ]
    assert citations.for_editor(text, PAGES) == text.replace("[3]", "[cite:3]")


def test_legacy_price_groups_and_table_cells_survive_edits():
    text = "Fee $500 [1, 2] (in US$).\n\n| Plan | $500 [0] | US$ |"
    assert citations.citation_ids(text, {0, 1, 2}) == [1, 2, 0]
    assert citations.for_editor(text, {0, 1, 2}) == (
        "Fee $500 [cite:1][cite:2] (in US$).\n\n| Plan | $500 [cite:0] | US$ |"
    )


@pytest.mark.parametrize("note", ["Amounts in 2020/21 US$.", "Currency: 2025 R$.",
                                  "Montants en T1 2024 NZ$.", "Prices in 2023 (constant) US$."])
@pytest.mark.parametrize("price_first", [True, False])
def test_price_and_formula_keep_distinct_sources_through_two_edits(note, price_first):
    price = f"Fee **$1,200** [cite:3]. {note}"
    formula = r"Estimate $2x[1] \approx CI$ [cite:2]."
    text = f"{price} {formula}" if price_first else f"{formula} {price}"
    order = (3, 2) if price_first else (2, 3)
    expected = text.replace(f"[cite:{order[0]}]", "[cite:1]").replace(f"[cite:{order[1]}]", "[cite:2]")
    processor = qualle.ReferenceProcessor()
    result = processor.render_forrt_answer(forrt_checks.clean_citations(text, len(PAGES)), PAGES)
    for _ in range(3):
        html, _, refs, saved, snapshot = result
        assert [r["title"] for r in refs] == [PAGES[n]["title"] for n in order]
        assert len(BeautifulSoup(html, "html.parser").select(".reference-link")) == 2
        edited = citations.for_editor(saved, {1, 2})
        assert edited == expected
        result = processor.render_from_snapshot(edited, snapshot)


def test_unfinished_label_cannot_hide_later_paragraphs_in_stream():
    start = "Type an opening [ here.\n \nMore prose."
    assert citations.preview(start) == start
    assert citations.preview(start + " Details [cite:2].") == start + " Details [2]."


def test_streamed_markers_leave_code_and_link_labels_literal_across_chunks():
    group = "[cite:1, cite:2]"
    example = f"Use `{group}`, [Label {group}](https://forrt.org/) or {group}(https://forrt.org/)."
    raw = f"{example} Result {group}."
    # The client can only append to previously sent text.
    shown = ""
    for end in range(1, len(raw) + 1):
        visible = citations.preview(raw[:end])
        assert visible.startswith(shown)
        shown = visible
    assert shown == f"{example} Result [1][2]."


@pytest.mark.parametrize("indent", [2, 3, 4])
def test_list_citations_follow_rendered_blocks_in_saved_and_edited_answers(indent):
    # Some renderers treat a loose list item as code. Only actual code can
    # keep literal tokens, including the separate indented example at the end.
    text = ("Results:\n1. Plan [cite:1]\n" + " " * indent + "- Method [cite:2]\n\n"
            + " " * (2 * indent) + "- Details [cite:3]\n2. Results [cite:4]"
            + "\n\nExample:\n\n    x = [cite:2]")
    blocks = BeautifulSoup(qualle.render_markdown(text, extensions=["tables", "fenced_code"]), "html.parser")
    expected = [1, 2, 3, 4] if blocks.select_one("li li li") else [1, 2, 4]
    processor = qualle.ReferenceProcessor()
    result = processor.render_forrt_answer(text, PAGES)
    for _ in range(2):
        html, _, refs, saved, snapshot = result
        soup = BeautifulSoup(html, "html.parser")
        assert [r["title"] for r in refs] == [f"Page {n}" for n in expected]
        assert len(soup.select(".reference-link")) == len(expected)
        assert "x = [cite:2]" in soup.select("pre code")[-1].text
        for code in soup.select("pre code"):
            code.decompose()
        assert "[cite:" not in soup.get_text()
        edited = citations.for_editor(saved, range(1, len(expected) + 1))
        result = processor.render_from_snapshot(edited, snapshot)


@pytest.mark.parametrize("link", [
    '[outer [inner [1]]](https://forrt.org/1/)',
    r'[Label [1]](https://forrt.org/1/ "a \"test\"")',
    '[1][]\n\n[1]: https://forrt.org/1/',
])
def test_link_label_numbers_stay_inside_the_link(link):
    processor = qualle.ReferenceProcessor()
    for text in (link, forrt_checks.strip_unsupported_links(link, list(PAGES.values()), strict=True)[0]):
        html, _, refs, saved, snapshot = processor.render_forrt_answer("Claim [3]. See " + text, PAGES)
        assert [r["title"] for r in refs] == ["Page 3"]
        for rendered in (html, processor.render_from_snapshot(saved, snapshot)[0]):
            soup = BeautifulSoup(rendered, "html.parser")
            assert "1" in soup.find("a", href=PAGES[1]["url"]).get_text()
            assert "\ue002" not in rendered and len(soup.select("a.reference-link")) == 1


def test_numeric_shortcuts_and_nested_labels_do_not_create_extra_anchors():
    draft = ("See [1] for teams [cite:2]. Also [Label [1]][ref].\n\n"
             "[1]: https://forrt.org/1/\n[ref]: https://forrt.org/3/")
    processor = qualle.ReferenceProcessor()
    clean = forrt_checks.clean_citations(draft, len(PAGES))
    html, _, refs, saved, snapshot = processor.render_forrt_answer(clean, PAGES)
    assert [r["title"] for r in refs] == ["Page 2"]
    for result in (html, processor.render_from_snapshot(saved, snapshot)[0]):
        soup = BeautifulSoup(result, "html.parser")
        assert [(a["href"], a.text) for a in soup.select("a:not(.reference-link)")] == [
            (PAGES[1]["url"], "1"), (PAGES[3]["url"], "Label [1]")]
        assert len(soup.select(".reference-link")) == 1


@pytest.mark.parametrize("boundary", ["## Title", "> Quoted claim", "---\nNext paragraph"])
def test_unmatched_backtick_before_a_block_does_not_hide_its_source(boundary):
    text = f"An unmatched `tick\n{boundary} [3]\nThe `other [2]` paragraph [1]."
    assert citations.citation_ids(text, range(4)) == [3, 1]
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, PAGES)
    assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (3, 1)]
    assert BeautifulSoup(html, "html.parser").select_one("code").text == "other [2]"
    edited = citations.for_editor(saved, {1, 2})
    assert edited == f"An unmatched `tick\n{boundary} [cite:1]\nThe `other [2]` paragraph [cite:2]."
    assert processor.render_from_snapshot(edited, snapshot)[0] == html


@pytest.mark.parametrize("start", ["Start", "- Start", "1. Start"])
def test_multiline_code_follows_actual_list_item_boundaries(start):
    text = f"{start} `example\n- Hidden [3] example` end [1]."
    # A marker-looking line inside one code span stays literal. A separate
    # list item has a visible citation even if the previous tick never closed.
    # Shared list normalization decides which applies, so ask the site renderer.
    html = qualle.render_markdown(text, extensions=["tables", "fenced_code"])
    code = BeautifulSoup(html, "html.parser").select_one("code")
    expected = [1] if code and "[3]" in code.text else [3, 1]
    if start == "Start":
        assert expected == [1]
    assert citations.citation_ids(text, range(4)) == expected
    assert citations.for_editor(text, PAGES).count("[cite:") == len(expected)


def test_inline_backticks_do_not_open_a_later_fenced_block():
    draft = "``` `a` ``` [cite:1].\n\nProse [cite:2].\n\n```python\nx[cite:3]\n```"
    prefix = ""
    for end in range(1, len(draft) + 1):
        preview = citations.preview(draft[:end])
        assert preview.startswith(prefix)
        prefix = preview
    assert citations.citation_ids(draft, PAGES) == [1, 2]
    html, _, refs, saved, _ = qualle.ReferenceProcessor().render_forrt_answer(draft, PAGES)
    assert [r["title"] for r in refs] == ["Page 1", "Page 2"]
    soup = BeautifulSoup(html, "html.parser")
    assert [a.text for a in soup.select(".reference-link")] == ["[1]", "[2]"]
    assert soup.select_one("pre code").get_text().strip() == "x[cite:3]"
    assert citations.for_editor(saved, {1, 2}) == draft


@pytest.mark.parametrize("mark", ["~", "`"])
@pytest.mark.parametrize("indent", ["", "   "])
def test_longer_closing_fence_keeps_code_out_of_the_source_snapshot(mark, indent):
    code = f"{indent}{mark * 3}python\nz[2]\n{indent}{mark * 5}"
    text = f"Claim [1].\n\n{code}\n\nAnother claim [3]."
    assert citations.citation_ids(text, PAGES) == [1, 3]
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snap = processor.render_forrt_answer(text, PAGES)
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select_one("pre code").get_text().strip() == "z[2]"
    assert [a.text for a in soup.select(".reference-link")] == ["[1]", "[2]"]
    assert [r["title"] for r in refs] == ["Page 1", "Page 3"]
    assert saved == text.replace("[3]", "[2]")
    assert snap["pages"] == {"1": PAGES[1], "2": PAGES[3]}
    edited = citations.for_editor(saved, {1, 2})
    assert edited == f"Claim [cite:1].\n\n{code}\n\nAnother claim [cite:2]."
    assert processor.render_from_snapshot(edited, snap)[0] == html


@pytest.mark.parametrize("fence", ["~~~", "   ~~~", "```"])
def test_crlf_code_keeps_literal_indices_in_saved_markdown(fence):
    code = f"{fence}python\r\nx = data[1]\r\n\r\ny = data[2]\r\n{fence}\r\n\r\n"
    text = code + "Details [3]."
    assert citations.citation_ids(text, PAGES) == [3]
    html, _, refs, saved, _ = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert [r["title"] for r in refs] == ["Page 3"]
    assert "data[1]" in BeautifulSoup(html, "html.parser").select_one("pre code").text
    assert saved == code + "Details [1]."


@pytest.mark.parametrize("label, key", [("Guide [2]", "ref"), ("Guide", "ref"), ("Guide", "2")])
def test_rejected_reference_after_a_citation_keeps_only_the_visible_label(label, key):
    draft = f"Claim [1] [{label}][{key}].\n\n[{key}]: https://example.org/invented"
    text, removed = forrt_checks.strip_unsupported_links(draft, list(PAGES.values()), strict=True)
    assert removed == ["https://example.org/invented"]
    assert citations.citation_ids(text, PAGES) == [1]
    html = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)[0]
    assert BeautifulSoup(html, "html.parser").get_text().strip() == f"Claim [1] {label}."


def test_reference_definition_and_nested_label_share_whitespace_normalization():
    text = "See [Guide [1]][my\tref]. Claim [2].\n\n[my\tref]: https://forrt.org/1/"
    assert citations.citation_ids(text, PAGES) == [2]
    html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert [r["title"] for r in refs] == ["Page 2"]
    for result in (html, qualle.ReferenceProcessor().render_from_snapshot(saved, snapshot)[0]):
        soup = BeautifulSoup(result, "html.parser")
        assert soup.find("a", href=PAGES[1]["url"]).text == "Guide [1]"
        assert len(soup.select(".reference-link")) == 1


@pytest.mark.parametrize("dash", ["—", "–"])
def test_formula_follows_bare_address_without_becoming_part_of_the_link(dash):
    url = "https://forrt.org/about/teams"
    text = f"See {url}{dash}$a[2]=0$ [3]."
    assert citations.citation_ids(text, PAGES) == [3]
    checked, removed = forrt_checks.strip_unsupported_links(text, [{"url": url}], strict=True)
    assert not removed and checked == text.replace(url, f"<{url}>")
    assert citations.for_editor(checked, PAGES) == checked.replace("[3]", "[cite:3]")
    path = f"{url}{dash}$score"
    assert forrt_checks.autolink(path) == f"<{path}>"
    for suffix in ("**$a[2]=0$**", "_$a[2]=0$_", "($a[2]=0$)", " a hub", "(see note)", '"quoted"', "「hub」"):
        text = f"See {url}{dash}{suffix} [3]."
        assert citations.citation_ids(text, PAGES) == [3]
        assert forrt_checks.autolink(text) == text.replace(url, f"<{url}>")


def test_unchecked_link_label_with_an_autolink_renders_once():
    url = "https://forrt.org/nexus/"
    text = forrt_checks.autolink(f"[<{url}>]({url})")
    soup = BeautifulSoup(qualle.render_markdown(text), "html.parser")
    assert [(a["href"], a.text) for a in soup.select("a")] == [(url, url)]


def test_legacy_group_after_an_italic_claim_keeps_its_interval_literal():
    for mark in ("*", "_", "**", "__", "***", "___"):
        text = f"See {mark}Teams{mark} [1, 2]. {mark}CI{mark} [2, 3]."
        assert citations.citation_ids(text, PAGES) == [1, 2]
        assert citations.citation_ids(f"Conjugate x{mark} [1, 2].", PAGES) == []


def test_dollar_in_bare_url_survives_serialization_and_link_checks():
    url = "https://forrt.org/df$score"
    text = f"See {url} [cite:3] (APC in US$)."
    saved = forrt_checks.clean_citations(text, len(PAGES))
    assert shown(saved) == text.replace("[cite:3]", "[3]")
    assert citations.for_editor(saved, PAGES) == text
    checked, removed = forrt_checks.strip_unsupported_links(saved, [{"url": url}], strict=True)
    assert not removed and checked == saved.replace(url, f"<{url}>")
    html = qualle.ReferenceProcessor().render_forrt_answer(checked, PAGES)[0]
    soup = BeautifulSoup(html, "html.parser")
    assert soup.find("a", href=url).text == url
    assert len(soup.select(".reference-link")) == 1


def test_deep_link_label_fallback_writes_plain_text_into_html():
    draft = "See [a [b [c [d [e $500 [cite:1] A$]]]]](https://forrt.org/1/) and [cite:2]."
    html, _, refs, _, _ = qualle.ReferenceProcessor().render_forrt_answer(draft, PAGES)
    soup = BeautifulSoup(html, "html.parser")
    label, marker = soup.select("a")
    assert label["href"] == PAGES[1]["url"] and "$500 [1] A$" in label.text
    assert not label.find("a")
    assert soup.select("a.reference-link") == [marker]
    assert [r["url"] for r in refs] == [json.loads(marker["data-reference"])["url"]] == [PAGES[2]["url"]]


def test_rejected_definition_with_extra_spaces_cannot_create_a_citation():
    text = "See [Guide [1]][my   ref]. Claim [2].\n\n[my   ref]: https://example.org/bad"
    checked, removed = forrt_checks.strip_unsupported_links(text, [], strict=True)
    assert removed == ["https://example.org/bad"]
    assert citations.citation_ids(checked, PAGES) == [2]


def test_rejected_shortcut_does_not_cite_the_same_numbered_page():
    draft = "See [1] for details. Actual claim [2].\n\n[1]: https://example.org/invented"
    text, removed = forrt_checks.strip_unsupported_links(draft, list(PAGES.values()), strict=True)
    assert removed == ["https://example.org/invented"]
    assert citations.citation_ids(text, PAGES) == [2]
    html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert [r["title"] for r in refs] == ["Page 2"]
    assert qualle.ReferenceProcessor().render_from_snapshot(saved, snapshot)[0] == html


def test_rejected_reference_label_cannot_create_a_paper_citation(tmp_path):
    draft = "See [Guide [1]][9] and claim [cite:2].\n\n[9]: https://evil.example/fake"
    q = full_turn_qualle(tmp_path, CountingEmbed(), draft)
    q.config.update(EVIDENCE_ROUTING=True, CHECK_LIBRARY_ANSWERS=True, FORRT_IN_PAPERS=False)
    q.chat_manager = MemoryChatManager()
    result = list(q.get_response("How do FORRT teams teach open science?", "chat"))[-1]
    soup = BeautifulSoup(result["message"], "html.parser")
    assert "Guide [1]" in soup.get_text() and "evil.example" not in result["message"]
    assert len(soup.select("a.reference-link")) == 1
    assert list(q.chat_manager.messages[-1]["citations"]["chunks"]) == ["2"]


@pytest.mark.parametrize("example", [r"[Guide \] [1]](https://forrt.org/1/)", r"\\`code [1]`"])
def test_escaped_delimiters_keep_literal_brackets_in_history(example):
    processor = qualle.ReferenceProcessor()
    for claims in ("Claim [2].", "Claim [2] and [1]."):
        html, _, refs, saved, snapshot = processor.render_forrt_answer(f"See {example}. {claims}", PAGES)
        assert [r["title"] for r in refs] == (["Page 2", "Page 1"] if "and" in claims else ["Page 2"])
        for rendered in (html, processor.render_from_snapshot(saved, snapshot)[0]):
            protected = BeautifulSoup(rendered, "html.parser").select_one("code, a[href^=https]")
            assert "[1]" in protected.get_text()


def test_editor_uses_only_stored_ids_and_keeps_literal_numbers():
    prior = r"Label [3], escaped \[2\], CI [1, 2]. Claim [1]."
    assert citations.for_editor(prior, {1, 2}) == r"Label \[3\], escaped \[2\], CI \[1, 2\]. Claim [cite:1]."


def test_stale_link_format_cannot_replay_a_cached_answer(monkeypatch):
    from test_answer_cache import cache

    current = cache()
    with monkeypatch.context() as previous:
        previous.setattr(current, "LINK_FORMAT", current.LINK_FORMAT - 1)
        current.store("What is open data?", {"message": "Plain [1]"}, "Plain [1]")
        assert current.lookup("What is open data?") is not None
    assert current.lookup("What is open data?") is None


def test_legacy_groups_after_claims_and_links_keep_only_supported_ids():
    text = "Exploration is hypothesis-generating and curiosity-driven [2, 3]. See [Teams](https://forrt.org/) [1, 2]."
    assert citations.citation_ids(text, PAGES) == [2, 3, 1, 2]
    assert citations.citation_ids("Result [3]. The confidence interval was [1, 4].", PAGES) == [3]
    assert citations.citation_ids("The value was 2 [1, 4].", PAGES) == []
    assert citations.citation_ids("An unsupported group [1, 9].", PAGES) == []
    assert citations.citation_ids("开放科学促进透明度[1, 2]。 See [Teams](https://forrt.org/)[3, 4].", PAGES) == [1, 2, 3, 4]


def test_legacy_groups_follow_claims_even_when_the_sentence_continues():
    text = ("The scale has high reliability [2, 3] and predicts outcomes [1, 3]. "
            "The vector and array methods agree [1, 2]. "
            "The 95% CIs were [1, 2] and [2, 3] for both groups [3, 4].")
    assert citations.citation_ids(text, PAGES) == [2, 3, 1, 3, 1, 2, 3, 4]
    assert not citations.citation_ids("Use the vector [1, 2] on a scale of [1, 4].", PAGES)
    assert not citations.citation_ids("The CI for the effect was [1, 4].", PAGES)


def test_validated_source_discussion_numbers_keep_their_display_order():
    soup = BeautifulSoup("<p>Second [2] and first [1].</p>", "html.parser")
    qualle.ReferenceProcessor._link_citations(soup, soup.find_all(string=True), {1: 1, 2: 2}, PAGES.get)
    assert [a.text for a in soup.select("a.reference-link")] == ["[2]", "[1]"]


def test_inline_code_does_not_split_reference_labels_or_create_new_line_starts():
    url = PAGES[1]["url"]
    assert citations.citation_ids("Pay $5 [cite:1] or $10 [cite:2].", PAGES) == [1, 2]
    assert citations.citation_ids(f"See [1] [Guide][2].\n\n[2]: {url}", PAGES) == [1]
    for target in (url, "https://example.org/rejected"):
        text = f"See [the `teams` page][1] and details [2].\n\n[1]: {target}"
        safe, _ = forrt_checks.strip_unsupported_links(text, list(PAGES.values()))
        html, _, refs, saved, snap = qualle.ReferenceProcessor().render_forrt_answer(safe, PAGES)
        assert [r["title"] for r in refs] == ["Page 2"]
        assert ("rejected" not in saved) and ("teams" in saved)
        assert qualle.ReferenceProcessor().render_from_snapshot(saved, snap)[0] == html
        safe, _ = forrt_checks.strip_unsupported_links(f"Use `forrt` [1]: {target}\n\n[other]: {url}", list(PAGES.values()))
        assert citations.citation_ids(safe, PAGES) == [1]


def test_single_link_across_prose_and_markdown_boundaries():
    for url in ["https://forrt.org/a_(b_(c))", "https://forrt.org/你好/", "https://osf.io/th254/?a=1&b=2#part"]:
        for form in ("See [{0}] [1].", "[Nexus: {0}] [1].", "[{0}]: a resource hub [1].",
                     "[Use `cmd` at {0}]({0})", "[<{0}>][1].\n\n[1]: {0}",
                     "See ({0}).", "Link: {0}，谢谢。", "Visit {0}…", "使用（{0}）。", "详情见{0}。",
                     "「{0}」", "See {0}【1】", "See {0}—a hub.", "See {0}(see note) for details.",
                     "See _{0}_ or read on.", "See __{0}__.", "Fee $500, see {0} (in US$)."):
            text = form.format(url)
            checked, removed = forrt_checks.strip_unsupported_links(text, [{"url": url}], strict=True)
            soup = BeautifulSoup(qualle.render_markdown(forrt_checks.autolink(checked)), "html.parser")
            assert not removed and [a["href"] for a in soup.select("a")] == [url], text
            assert url in soup.a.get_text() and ("谢谢。" not in text or "谢谢。" in soup.get_text())


def test_compact_table_keeps_links_citations_and_cell_boundaries():
    url = PAGES[1]["url"]
    text = f"|Page|URL|Source|\n|---|---|---|\n|Teams|{url}|[cite:3]|"
    processor = qualle.ReferenceProcessor()
    for draft in (text, forrt_checks.autolink(text)):
        checked, removed = forrt_checks.strip_unsupported_links(draft, list(PAGES.values()), strict=True)
        assert not removed
        html, _, refs, saved, snapshot = processor.render_forrt_answer(checked, PAGES)
        cells = BeautifulSoup(html, "html.parser").select("tbody td")
        assert [cell.text for cell in cells] == ["Teams", url, "[1]"]
        assert cells[1].a["href"] == url and refs[0]["title"] == "Page 3"
        assert processor.render_from_snapshot(saved, snapshot)[0] == html


def test_escaped_and_angle_delimited_destinations():
    pages = [{"url": "https://forrt.org/a_b"}, {"url": "https://forrt.org/a)b"}, {"url": "https://forrt.org/a)b(c"}]
    text = r"See https://forrt.org/a\_b. Also [link](https://forrt.org/a\)b) and [next](<https://forrt.org/a)b(c>)."
    checked, removed = forrt_checks.strip_unsupported_links(text, pages, strict=True)
    soup = BeautifulSoup(qualle.render_markdown(checked), "html.parser")
    assert not removed and [a["href"] for a in soup.select("a")] == [p["url"] for p in pages]
    assert soup.get_text() == "See https://forrt.org/a_b. Also link and next."
    processor = qualle.ReferenceProcessor()
    html, _, _, saved, snapshot = processor.render_forrt_answer(checked + " [1]", PAGES)
    assert processor.render_from_snapshot(saved, snapshot)[0] == html


@pytest.mark.parametrize("dash", ["—", "–"])
@pytest.mark.parametrize("mark", ["_", "__", "___", "*", "**", "***"])
def test_emphasis_can_end_before_or_after_url_description(dash, mark):
    for url in ("https://forrt.org", "https://forrt.org/", "https://forrt.org/cite_us/",
                "https://forrt.org/replication-handbook/field_specific_mri.html"):
        for label, tail in ((url, f"{dash}a resource"), (f"{url}{dash}a resource", ""),
                            (f"See {url}", "."), (f"{url} for details", "."), (url + ".", "")):
            text = f"{mark}{label}{mark}{tail}"
            linked = forrt_checks.autolink(text)
            for draft in (text, linked):
                checked, removed = forrt_checks.strip_unsupported_links(draft, [{"url": url}], strict=True)
                assert not removed and checked == linked
            soup = BeautifulSoup(qualle.render_markdown(linked), "html.parser")
            assert [a["href"] for a in soup.select("a")] == [url]
            assert soup.a.find_parent(["em", "strong"]).get_text() == label
            assert soup.a.text == url and soup.get_text() == label + tail


@pytest.mark.parametrize("dash", ["—", "–"])
@pytest.mark.parametrize("base", ["https://forrt.org/a", "https://forrt.org/osf.io"])
def test_dashes_in_allowed_paths_and_following_prose(dash, base):
    url = f"{base}{dash}b"
    pages = [{"url": base, "excerpt": f"See {url}."}]
    text = f"Visit {url} and {url}{dash}a hub."
    for draft in (text, forrt_checks.autolink(text)):
        checked, removed = forrt_checks.strip_unsupported_links(draft, pages, strict=True)
        soup = BeautifulSoup(qualle.render_markdown(checked), "html.parser")
        assert not removed and [a["href"] for a in soup.select("a")] == [url, url]
        assert soup.get_text() == text


@pytest.mark.parametrize("dash", ["—", "–"])
def test_prose_dashes_after_normalized_addresses_and_between_urls(dash):
    osf = "https://osf.io/th254/"
    base = "https://forrt.org/about/teams"
    pages = [{"url": base + "/", "excerpt": f"Visit {osf}{dash}our OSF project."}]
    text = f"See {osf}{dash}a hub. {osf}{dash}{base}/"
    for draft in (text, forrt_checks.autolink(text)):
        checked, removed = forrt_checks.strip_unsupported_links(draft, pages, strict=True)
        for rendered in (checked, forrt_checks.autolink(draft)):
            soup = BeautifulSoup(qualle.render_markdown(rendered), "html.parser")
            assert not removed and [a["href"] for a in soup.select("a")] == [osf, osf, base + "/"]
            assert soup.get_text() == text
    for url in (base, base + "/#credit", base.replace("forrt", "www.forrt")):
        draft = f"See {url}{dash}a hub."
        checked, removed = forrt_checks.strip_unsupported_links(draft, pages, strict=True)
        assert not removed and checked == f"See <{url}>{dash}a hub."
    rejected = "https://example.invalid/missing/"
    checked, removed = forrt_checks.strip_unsupported_links(f"{base}{dash}{rejected}", pages, strict=True)
    assert removed == [rejected] and checked == f"<{base}>{dash}"


def test_rejected_links_preserve_code_and_remove_reference_ids():
    raw = "Read [Use `x[1]`](https://example.org/bad) or [Guide][1]. Details [2].\n\n[1]: <https://example.org/a)b>"
    clean, removed = forrt_checks.strip_unsupported_links(raw, list(PAGES.values()), strict=True)
    assert len(removed) == 2 and clean.strip() == "Read Use `x[1]` or Guide. Details [2]."
    assert citations.citation_ids(clean, PAGES) == [2]


@pytest.mark.parametrize("route", ["forrt", "open_science", "both"])
@pytest.mark.parametrize("draft", [
    "95% CI [0, 1]. `x[0]` and [0](https://forrt.org/).",
    "See [1] for details.\n\n[1]: https://example.org/invented",
])
def test_real_routing_validation_cache_and_two_edits(tmp_path, route, draft):
    # Force only the inputs to the router (local vectors) and external model replies.
    # Keep route(), evidence selection, retry decisions, cache and rephrase parsing live.
    embed = CountingEmbed()
    q = full_turn_qualle(tmp_path, embed)
    q.config.update(EVIDENCE_ROUTING=True, CHECK_LIBRARY_ANSWERS=True, FORRT_IN_PAPERS=False)
    if route == "forrt":
        q.config["COSINE_PAPER_MIN"] = 0.99
    elif route == "both":
        q.config["ROUTER"] = "none"  # library + pages
    q.chat_manager = MemoryChatManager()
    question = "How do FORRT teams teach open science?"
    source = {"forrt": 1, "open_science": 2, "both": 3}[route]
    revised = f"95% CI [0, 1]. Example [0]. Fee $2,000 per article [cite:{source}]. Prices in 2024 US$."
    if route == "forrt":
        q.forrt_pages, writer = make_pages(tmp_path, [draft, revised], [0.95, 0.1])
    else:
        writer = FakeClient(completion(content=draft), completion(content=revised))
        q.response_generator.client_manager = writer
    evidence = {}
    first = list(q.get_response(question, "first", evidence=evidence))[-1]
    assert evidence["prediction"] == route and len(writer.calls) == 2
    assert "[cite:" in writer.calls[0]["messages"][0]["content"]
    saved = q.chat_manager.messages[-1]
    assert len(first["metadata"]["references"]) == 1
    url = first["metadata"]["references"][0]["url"]
    q.chat_manager = MemoryChatManager()
    hit = list(q.get_response(question, "second"))[-1]
    assert hit["message"] == first["message"] and q.chat_manager.messages[-1] == saved

    mode = completion(tool_arguments=json.dumps({"mode": "transform_only", "reformulated_query": "Shorter"}))
    q.query_processor = qualle.QueryProcessor(FakeClient(mode, mode), q.config, q.chat_manager)
    editor = FakeClient(completion(content="Citation dropped."), completion(content=revised), completion(content=revised))
    q.response_generator.client_manager = editor
    for question in ["Make it shorter", "Put that into a bullet"]:
        result = list(q.get_response(question, "second"))[-1]
        prompt = editor.calls[-1]["messages"][-1]["content"]
        assert f"[cite:{source}]" in prompt and r"Example \[0\]" in prompt
        if question == "Make it shorter":
            assert len(editor.calls) == 2 and "preserve the original citation tokens" in prompt
        soup = BeautifulSoup(result["message"], "html.parser")
        assert soup.get_text() == "95% CI [0, 1]. Example [0]. Fee $2,000 per article [1]. Prices in 2024 US$."
        assert [json.loads(a["data-reference"])["url"] for a in soup.select("a.reference-link")] == [url]
        snapshot = q.chat_manager.messages[-1]["citations"]
        assert list(snapshot.get("pages") or snapshot["chunks"]) == [str(source)]


def test_same_paper_cited_twice_retains_both_chunks(tmp_path):
    draft = "Waivers exist [cite:0]. The APC is $500 [cite:1]/year in US$."
    q = full_turn_qualle(tmp_path, CountingEmbed(), draft)
    q.config.update(EVIDENCE_ROUTING=True, CHECK_LIBRARY_ANSWERS=True, FORRT_IN_PAPERS=False, VERIFY_CITATIONS=True)
    q.chat_manager = MemoryChatManager()
    nodes = q.document_retriever._retriever.nodes
    for node in nodes:
        node.node.metadata = dict(nodes[0].metadata)
    result = list(q.get_response("How much does publication cost?", "chat"))[-1]
    assert len(result["metadata"]["references"]) == 1
    soup = BeautifulSoup(result["message"], "html.parser")
    assert [a.text for a in soup.select(".reference-link")] == ["[1]", "[1]"]
    assert list(q.chat_manager.messages[-1]["citations"]["chunks"]) == ["0", "1"]


def test_private_use_characters_in_an_answer_are_not_read_as_code_offsets():
    text = "A `tick\n\n```\n`\ue0003\ue001\n```\n## Title [3]\nThe `other` paragraph [1]."
    assert citations.citation_ids(text, range(4)) == [3, 1]


@pytest.mark.parametrize("term", ["**open_science**", "_open_science_", "***open_science***"])
def test_underscores_inside_emphasis_do_not_hide_grouped_sources(term):
    assert citations.citation_ids(f"See {term} [1, 2].", range(4)) == [1, 2]


def rendered_table(rows, framed=True, separator=" | "):
    def line(cells):
        row = separator.join(cells)
        return f"|{row}|" if framed else row

    width = len(rows[0])
    return "\n".join(map(line, [rows[0], ["---"] * width, *rows[1:]]))


@pytest.mark.parametrize("separator", ["|", " | "])
@pytest.mark.parametrize("framed", [True, False])
@pytest.mark.parametrize("formula", ["$2|x|$", "$E[X | Y]$", "$2|x[1]|$", "$|x[2]|$", "$$2|x|$$", "$2|X|$"])
@pytest.mark.parametrize("suffix", ["", "-1", " + 1"])
def test_formula_bars_inside_a_table_cell_do_not_split_it(formula, suffix, framed, separator):
    text = rendered_table([["Study", "Result"], ["A", "Control [1]"], ["B", f"{formula}{suffix} [3]"]],
                          framed, separator)
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, PAGES)
    assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (1, 3)]
    soup = BeautifulSoup(html, "html.parser")
    assert [[c.text for c in row.select("td")] for row in soup.select("tbody tr")] == [
        ["A", "Control [1]"], ["B", f"{formula}{suffix} [2]"]]
    assert [a.text for a in soup.select(".reference-link")] == ["[1]", "[2]"]
    # Reopening or editing the saved answer shows the same table and links.
    assert processor.render_from_snapshot(citations.for_editor(saved, {1, 2}), snapshot)[0] == html


@pytest.mark.parametrize("separator", ["|", " | "])
@pytest.mark.parametrize("framed", [True, False])
@pytest.mark.parametrize("cells", [
    ["$10", "Plan", "$-5 [3]"], ["$20", "A", "$-5 [3]"], ["$500", "Plan [3]", "$"],
    ["$", "Plan [3]", "$"], ["$500", "Plan [3]", "$x[2]$"], ["`$a|b`", "Plan [3]", "`c$`"],
    ["https://forrt.org/$a", "Plan [3]", "https://forrt.org/b$"],
    ["HTTPS://forrt.org/$a", "Plan [3]", "HTTPS://forrt.org/b$"],
])
def test_dollars_in_cells_do_not_join_the_columns(cells, framed, separator):
    text = rendered_table([["Fee", "Plan", "Change"], cells], framed, separator)
    html, _, refs, *_ = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert [r["url"] for r in refs] == [PAGES[3]["url"]]
    shown = [c.text for c in BeautifulSoup(html, "html.parser").select("tbody td")]
    assert shown == [cell.replace("[3]", "[1]").replace("`", "") for cell in cells]


@pytest.mark.parametrize("formula", [r"$E[X \| Y]$", r"$2\|x\|$", r"$2\|x|$"])
def test_an_escaped_formula_bar_does_not_show_its_backslash(formula):
    text = rendered_table([["Study", "Result"], ["A", f"{formula} [3]"]])
    cells = BeautifulSoup(qualle.citation_code.render_answer(text), "html.parser").select("td")
    # Shared normalization may also drop the dollars around a simple formula.
    assert [c.text.replace("$", "") for c in cells] == ["A", formula.replace("\\", "").replace("$", "") + " [3]"]


def test_hidden_formula_bars_return_inside_code_and_prose():
    text = "Prose $|x|$.\n\n    | $|x|$ |\n\n`$|x|$` [1]"
    html = qualle.citation_code.render_answer(text)
    assert html.count("$|x|$") == 3 and "\ue000" not in html


@pytest.mark.parametrize("text", [
    "Fees are **$500 [3]** and **$600 [1]**.", "Fees are *$500 [3]* and *$600 [1]*.",
    "Fees are **$500** [3] and **$600 [1]**.", "Fees are $500 [3] and __$600 [1]__.",
    "$500 [3] (+$100 [1])", "$500 [3] and ±$100 [1]", "$500 [3], −$100 [1]", "$500 [3] (**+$100 [1]**)",
])
def test_emphasis_or_a_sign_around_the_next_fee_keeps_both_sources(text):
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snapshot = processor.render_forrt_answer(text, PAGES)
    assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (3, 1)]
    assert [a.text for a in BeautifulSoup(html, "html.parser").select(".reference-link")] == ["[1]", "[2]"]
    assert processor.render_from_snapshot(citations.for_editor(saved, {1, 2}), snapshot)[0] == html


@pytest.mark.parametrize("quote", ["> ", ">", "> > "])
@pytest.mark.parametrize("opener,closer", [("~~~python", "~~~"), ("```", "```"), ("```", "`````")])
def test_fenced_code_in_a_quotation_stays_literal(quote, opener, closer):
    code = f"{quote}Quoted [3]\n{quote}{opener}\n{quote}z[2]\n{quote.rstrip()}\n{quote}  y[2]\n{quote}{closer}"
    text = f"Claim [1].\n\n{code}\n\nNext [3]."
    indent = "  " if quote.endswith(" ") else " "  # the quote marker takes one space
    assert citations.citation_ids(text, range(4)) == [1, 3, 3]
    html, _, refs, *_ = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (1, 3)]
    assert BeautifulSoup(html, "html.parser").select_one("blockquote pre code").text == f"z[2]\n\n{indent}y[2]\n"


@pytest.mark.parametrize("lines", [
    ["> {}", " > z[2]", "> {}"], ["> {}", ">z[2]", "> {}"], [">    {}", "> z[2]", ">    {}"],
    [" > {}", "> z[2]", "  > {}"], ["> > {}", ">> z[2]", "> > {}"],
])
@pytest.mark.parametrize("mark", ["```", "~~~"])
def test_quoted_fence_lines_can_space_their_markers_differently(lines, mark):
    text = "Claim [1].\n\n" + "\n".join(lines).format(mark, mark) + "\n\nNext [3]."
    assert citations.citation_ids(text, range(4)) == [1, 3]
    html = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)[0]
    assert BeautifulSoup(html, "html.parser").select_one("blockquote pre code").text == "z[2]\n"


def test_fence_in_one_quotation_does_not_close_in_another():
    text = "> ~~~\n> a\n\nBetween [3].\n\n> b\n> ~~~\n\nNext [1]."
    assert citations.citation_ids(text, range(4)) == [3, 1]


@pytest.mark.parametrize("separator", ["|", " | "])
@pytest.mark.parametrize("framed", [True, False])
@pytest.mark.parametrize("cells", [
    ["$p < 0.05$ [1]", "$(n=10)$ [3]"], ["$x_1$ [1]", "$|y|$ [3]"], ["$10 [1]", "$(X|Y)$ [3]"],
    ["$10 [1]", "$E[X|Y]$ [3]"], ["$10", "Plan [1]", "$|x|$ [3]"], ["$10 for $|x|$ [1]", "$|y|$ [3]"],
    ["Fee $500", "Plan [1]", "Paid in $ [3]"], ["$USD", "Plan [1]", "$EUR [3]"], ["$$", "Plan [1]", "$$ [3]"],
    ["`a|b`", "$10 [1]", "$-5 [3]"], ["`a|b`", "$10 [1]", "$|x|$ [3]"],
])
@pytest.mark.parametrize("explicit", [True, False])
def test_prices_units_and_formulas_keep_their_cells_and_sources(cells, framed, separator, explicit):
    def plain(cell):  # Shared normalization may drop the dollars around a formula and show x_1 as a subscript.
        return cell.translate(str.maketrans("", "", "$`_ "))

    text = rendered_table([["H"] * len(cells), cells], framed, separator)
    processor = qualle.ReferenceProcessor()
    draft = text.replace("[1]", "[cite:1]").replace("[3]", "[cite:3]") if explicit else text
    html, _, refs, saved, snapshot = processor.render_forrt_answer(draft, PAGES)
    assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (1, 3)]
    soup = BeautifulSoup(html, "html.parser")
    assert [plain(c.text) for c in soup.select("tbody td")] == [plain(c.replace("[3]", "[2]")) for c in cells]
    assert [a.text for a in soup.select(".reference-link")] == ["[1]", "[2]"]
    assert processor.render_from_snapshot(citations.for_editor(saved, {1, 2}), snapshot)[0] == html


def test_dollars_in_indented_code_do_not_hide_a_table():
    text = f"Code:\n\n    echo $$\n\n{rendered_table([['Study', 'Result'], ['A', 'Control [1]']])}\n\nMore:\n\n    echo $$"
    html = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)[0]
    assert [c.text for c in BeautifulSoup(html, "html.parser").select("td")] == ["A", "Control [1]"]


@pytest.mark.parametrize("scheme", ["https", "HTTPS", "Https"])
def test_autolinks_are_recognized_in_any_case(scheme):
    html, _, refs, *_ = qualle.ReferenceProcessor().render_forrt_answer(f"See <{scheme}://forrt.org/a[1]> and [2].", PAGES)
    assert [r["url"] for r in refs] == [PAGES[2]["url"]]
    assert BeautifulSoup(html, "html.parser").a["href"] == f"{scheme}://forrt.org/a[1]"
    nested = f"[<{scheme}://forrt.org/1/>](https://forrt.org/1/)"
    pages = [PAGES[1]]
    html = qualle.render_markdown(forrt_checks.strip_unsupported_links(nested, pages)[0])
    assert len(BeautifulSoup(html, "html.parser").select("a")) == 1
    assert forrt_checks.strip_unsupported_links(f"See <{scheme}://evil.example/bad>.", pages)[0] == "See ."


@pytest.mark.parametrize("marker", ["[cite: {}]", "[{}]"])
def test_cited_papers_show_their_excerpts_for_either_marker(tmp_path, marker):
    """Excerpts are matched to claims after the writer's markers have been resolved."""
    from types import SimpleNamespace

    passages = ["Direct replications of social priming studies failed in most laboratories.",
                "Registered reports reduce publication bias because journals accept them before results are known."]
    nodes = [SimpleNamespace(text=text, metadata={"title": f"Study {n}", "creators": "A", "doi": f"10.1234/{n}",
                                                  "conditions_of_use": "CC BY 4.0"}) for n, text in enumerate(passages)]
    answer = ("For $x[1]$, social priming replications failed in most laboratories {}. "
              "Registered reports reduce publication bias {}.").format(*(marker.format(n) for n in (0, 1)))
    refs = qualle.ReferenceProcessor().reference_list(nodes, [0, 1], answer=answer)
    assert [ref["snippet"] for ref in refs] == passages


@pytest.mark.parametrize("answer", [
    "- Tier $$ is budget {}.\n- Tier $$ is premium {}.", "Tier $$ is budget {}, while tier $$ is premium {}.",
    "$$ {} and $$ {}.", "Plans cost $$ (see {}) or $$ {}.", "- Budget: $$ ({})\n- Premium: $$ ({})", "Plans cost $$ {}, $$ {}.",
    "| Plan | Price |\n| --- | --- |\n| Both | $$ {}, $$ {} |", "- Tier $$ is budget{}.\n- Tier $$ is premium{}.",
    "- 等级 $$ 便宜{}。\n- 等级 $$ 贵{}。", "Tier $$ is budget **{}**. Tier $$ is premium **{}**.",
    "Fees are **$500 {}** and **$600 {}.**", "Fees are $500 {} and *$600 {}.*", "Fees are $500 {} and **$600 {} per year**.",
    "The change was $-5 {} and $-10 {}.", "The fee was $10 {} with a $-5 {} discount.", "The change was $+5 {} and $+10 {}.", "The range was $500 {}–$-10 {}.",
    "The fee is $500 {} and +$x[3]$ {}.", "The fee is $500 {} and -$x[3]$ {}.",
    r"Tier $$ is \$50 {}, tier $$ is \$100 {}.", "Tier $$ (around \\$50) {}.\n$$x = 1$$ {}",
    "| Plan | Model | Tier |\n| --- | --- | --- |\n| $$ | $$|x| in [0, 1]$$ ({}) | $$ **{}** |",
    r"$$\alpha = 0.05$$ {} and $$\beta = 0.20$$ {}.", "- One: $$\\alpha = 0.05$$ {}\n- Two: $$\\beta = 0.20$$ {}",
    r"$$p \in [3, 4]$$ {} and $$q \in [3, 4]$$ {}.", "- One: $$x[3] = 0$$ {}\n- Two: $$y[4] = 1$$ {}",
    "| A | B |\n| --- | --- |\n| $$x[3]$$ {} and $$y[4]$$ {} | C |",
    "The fee is $500 ({}), with $|x[3]| < 1$ {} and $|y| < 1$.", "The fee is $500 **{}**, with $(x[3] = 0)$ {} and $(y = 1)$.",
    "| A | B |\n| --- | --- |\n| A | Fee $500 ({}), $|r| > 0.3$ {}, and $(n = 50)$ |", "The fee is $500 ({}), where $|x[3]| < 1$ {} (in US$).",
    "$2|x|${} and $-x[3]$ **{}**.", "$2|x|${} $y[3]$ {}.", "Fee $500 {} $[3]$ and more {}.", "A rate of $5/h, $|r| > 0.3$ **{}**, $(x[3] = 0)$ {}.", "$500 (n = 20) and $|r| > 0.3$ ({}) and US$600 {}.",
    "Fees (in US$) and $|x[3]| < 1$ ({}) and $|r| > 0.3$ {}.",
])
@pytest.mark.parametrize("markers", [("[cite:1]", "[cite:2]"), ("[1]", "[2]")])
def test_price_tiers_signs_and_emphasis_keep_both_sources(answer, markers):
    processor = qualle.ReferenceProcessor()
    # The page route cleans the draft once before rendering it.
    for draft in (answer.format(*markers), forrt_checks.clean_citations(answer.format(*markers), len(PAGES))):
        html, _, refs, saved, snapshot = processor.render_forrt_answer(draft, PAGES)
        assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (1, 2)]
        assert "cite:" not in saved
        assert processor.render_from_snapshot(citations.for_editor(saved, {1, 2}), snapshot)[0] == html


@pytest.mark.parametrize("formula", ["$$x = [1, 2]$$", "$$\nSMD = [1, 2]\n$$", "$$x[1] + y[2]$$", "$$ mean[1] - mean[2] $$",
                                     r"$$\text{mean}[1]$$", r"$$p \in [0, 1] \text{ for all } n$$", r"$$mean \in [1, 2]$$",
                                     r"$$x \in [1, 2] \text{ and } y \in [2, 3]$$", "$$mean ∈ [1, 2]$$", "$$mean([1, 2])$$",
                                     "$$mat = [[1], [2]]$$", "$$95% CI: [1, 2]$$", r"$$cost = \$5 + x[1]$$"])
def test_display_math_keeps_its_brackets(formula):
    for marker in ("[cite:3]", "[3]"):
        _, _, refs, saved, _ = qualle.ReferenceProcessor().render_forrt_answer(f"{formula}\n\nResult {marker}.", PAGES)
        assert [r["url"] for r in refs] == [PAGES[3]["url"]]
        assert saved.startswith(formula)


def test_random_mixes_of_tiers_formulas_and_prices_keep_every_source():
    import random

    formulas = [r"$$\alpha = 0.05$$", r"$$p \in [1, 2]$$", "$$x[1] = 0$$", "$$|x| in [0, 1]$$", "$$mat = [[1], [2]]$$", r"$$\text{cost} = \$5$$"]
    prose = ["the tier is $$", "Tier $$ is cheap", "costs $$ (around \\$50)", "costs \\$100", "costs $500", "about **$$**", "US$20"]
    inline = ["$|r| > 0.3$", "$(n = 50)$", "$|x[2]| < 1$", "$-x[1]$", "$(x[2] = 0)$", r"$\alpha$", "$2|x|$", "$p < .05$"]
    amounts = ["Fee $500", "the fee is $500 (n = 20)", "$1,200", "US$600", "fees (in US$)", "a rate of $5/h", "$10–20", "$5k"]
    rng = random.Random(98)
    for i in range(600):
        sources = [rng.randint(1, 4) for _ in range(rng.randint(2, 4))]
        items = [rng.choice(rng.choice([formulas, prose] if i % 2 else [inline, amounts])) + rng.choice([" [cite:{}]", " ([cite:{}])", " **[cite:{}]**"]).format(n)
                 for n in sources]
        if rng.random() < .3:
            draft = "\n".join("| " + " | ".join(row) + " |" for row in ("ABCD"[:len(items)], ["---"] * len(items), items))
        else:
            draft = rng.choice([" and ", ", ", "\n", ". "]).join(items)
        # Older answers wrote [1]. Beside prices and single dollars that is still clear.
        for text in (draft,) if i % 2 else (draft, draft.replace("[cite:", "[")):
            html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
            assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in dict.fromkeys(sources)], text
            edited = citations.for_editor(saved, set(range(1, len(refs) + 1)))
            assert qualle.ReferenceProcessor().render_from_snapshot(edited, snapshot)[0] == html, text


def test_random_mixes_with_uncited_prices_keep_every_formula_and_source():
    import random
    from collections import Counter

    formulas = ["$|r| > 0.3$", "$(n = 50)$", "$|x[2]| < 1$", "$-x[1]$", "$2|x|$", "$[0, 1]$", "$ 2|x| $", "$x[1] = 0 $", "$p < .05$", "$.05 < p[3]$", r"$\alpha$", r"$\{1\}$"]
    amounts = ["Fee $500", "$500 (2024)", "$500 (USD)", "$500 (approx.)", "**$500**", "($500)", "$500+", "$5 million", "$ 500",
               "$500 per year", "costs in US$", "**US$**", "$500–$600", "$1,200"]
    joins = [" and ", ", ", ". ", ", with ", ". Here ", ": see ", " — see ", "; ", " (see ", "? ", "\n"]
    markers = [" [cite:{}]", "[cite:{}]", " ([cite:{}])", "([cite:{}])", " **[cite:{}]**"]
    rng = random.Random(110)
    for i in range(600):
        draft, sources, kept = "", [], Counter()
        for part in range(rng.randint(2, 4)):
            formula = rng.random() < .5
            item = rng.choice(formulas if formula else amounts)
            kept[item] += formula
            if formula and rng.random() < .4:
                mark = rng.choice(["**", "*", "_", "__", "***", "'", '"'])
                item = mark + item + mark
            draft += (rng.choice(joins) if part else "") + item
            if rng.random() < (.8 if formula else .5):
                sources.append(rng.randint(1, 4))
                draft += rng.choice(markers).format(sources[-1])
        if not sources:
            continue
        if i % 3 == 0:
            draft = "| A | B |\n| --- | --- |\n| A | " + draft.replace("\n", " ") + " |"
        cleaned = forrt_checks.clean_citations(draft, len(PAGES))
        html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(cleaned, PAGES)
        assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in dict.fromkeys(sources)], draft
        assert all(saved.count(item) >= n for item, n in kept.items()), (draft, saved)
        edited = citations.for_editor(saved, set(range(1, len(refs) + 1)))
        assert qualle.ReferenceProcessor().render_from_snapshot(edited, snapshot)[0] == html, draft


@pytest.mark.parametrize("price", ["$500 (2024), with", "$500 (USD), with", "**$500**. Here", "($500). Here", "$500: see", "$500 — see",
                                   "$500+ and", "costs in US$, with", "costs in US$. Here", "costs in **US$** and", "$ 500 and"])
def test_an_older_answer_with_an_uncited_price_keeps_its_formula_and_sources(price):
    for mark in ("", "**", "_", "'"):
        answer = f"{price} {mark}$|x[3]| < 1${mark} [1] and {mark}$|y| < 1${mark} [2]."
        _, _, refs, saved, _ = qualle.ReferenceProcessor().render_forrt_answer(answer, PAGES)
        assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (1, 2)]
        assert "$|x[3]| < 1$" in saved and "&#36;" not in saved


@pytest.mark.parametrize("draft", [
    "费用为$500，以$|x[3]| < 1$ [cite:1] 和$|y| < 1$ [cite:2]。", "费用为$500，以**$|x[3]| < 1$** [cite:1] 和**$|y| < 1$** [cite:2]。",
    "Fee $500 (2024), with <sup>$ |x[3]| $</sup> [cite:1] and $|y| < 1$ [cite:2].", "Fee $500 (2024), with ~$|x[3]| < 1$ [cite:1] and $|y| < 1$ [cite:2].",
    "Fee $500 [cite:1], $_x[2]$ and $|y| < 1$ [cite:2].", "费用为$500 [cite:1]，$2[1]=变量$ [cite:2]。",
    "$0 < |x[3]| < ∞$ [cite:1] (~$500) [cite:2].", "$2|x[3]| $ [cite:1], costs in US$ [cite:2].",
    "$2|x[3]| = Maß$ [cite:1], in US$ [cite:2].", "$2|x[3]| = 变量$ [cite:1]，费用以US$计 [cite:2]。",
    "Bound $2|x[3]|$[cite:1] - paid in US$ [cite:2].", "Bound $ 2|x[3]| $ [cite:1]/US$500 [cite:2].",
    "费用以US$，以$|x[3]| < 1$ [cite:1]，以$500 [cite:2]。", "Fees in US$/year—$|x[3]| > 0.3$ [cite:1] in US$ [cite:2].",
    "„$ |x[3]| < 1 $“ [cite:1], in US$ [cite:2].", "Fee $500[cite:1] = total, paid in $ [cite:2].",
    "the $ 2|x[3]| $ threshold [cite:1] vs. US$ [cite:2].", "“'$|x[3]| < 1$'” [cite:1] costs $5 or $6 [cite:2].",
    "$2|x[3]|$-axis [cite:1] and $|y| < 1$ [cite:2].", "_$ |x[3]| < 1 $_ [cite:1] and _$ 2|y| $_ [cite:2].",
])
@pytest.mark.parametrize("row", ["{}", "| A | B |\n| --- | --- |\n| A | {} |"])
def test_a_formula_next_to_other_marks_is_saved_unchanged(draft, row):
    cleaned = forrt_checks.clean_citations(row.format(draft), len(PAGES))
    html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(cleaned, PAGES)
    assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (1, 2)]
    assert shown(saved) == row.format(draft).replace("cite:", "")
    assert qualle.ReferenceProcessor().render_from_snapshot(citations.for_editor(saved, {1, 2}), snapshot)[0] == html


@pytest.mark.parametrize("formula", ["$2[1]=变量$", "$2[1] = x$", "$_x[1]$"])
def test_an_index_in_an_older_formula_is_not_a_source(formula):
    assert citations.citation_ids(f"Fee $500 [2], {formula}.", PAGES) == [2]
    assert citations.citation_ids(f"{formula} [2].", PAGES) == [2]


@pytest.mark.parametrize("value", ["[0, 1)", "(0, 1]", "[0.5, 1.5)"])
def test_a_half_open_interval_does_not_hold_back_later_citations(value):
    assert citations.preview(f"The interval {value} holds [cite:1].") == f"The interval {value} holds [1]."


def test_one_source_between_price_tiers_keeps_the_answer():
    draft = forrt_checks.clean_citations("Tier $$ is budget ([cite:1]) vs tier $$.", len(PAGES))
    html, _, refs, saved, _ = qualle.ReferenceProcessor().render_forrt_answer(draft, PAGES)
    assert [r["url"] for r in refs] == [PAGES[1]["url"]]
    assert BeautifulSoup(html, "html.parser").get_text().strip() == "Tier $$ is budget ([1]) vs tier $$."
    assert shown(saved) == "Tier $$ is budget ([1]) vs tier $$."


def test_no_model_sees_or_writes_the_mark_of_a_saved_source():
    sent = []
    mark = SOURCE_MARK

    def create(stream=False, messages=(), **kwargs):
        sent.append(messages)
        return FakeStream([chunk(f"Fee $5 {mark}[2] "), chunk(f"and {mark}", "stop")]) if stream else completion(content=f"Fee $5 {mark}[2] and {mark}")

    manager = qualle.OpenAIClientManager({"LLM_API_KEY": "k", "BASE_URL": "https://example.org/v1", "OPENSCHOLAR_BASE_URL": ""})
    manager._client_for = lambda model: SimpleNamespace(base_url="", chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    history = [{"role": "assistant", "content": citations.markdown(citations.tag("Fee $500 [cite:1].", PAGES))}, {"role": "user", "content": "q"}]
    assert mark in history[0]["content"]
    assert manager.create_chat_completion("m", history).choices[0].message.content == "Fee $5 [2] and "
    assert "".join(manager.stream_chat_completion("m", history)) == "Fee $5 [2] and "
    assert [messages[0]["content"] for messages in sent] == ["Fee $500 [1]."] * 2
    assert mark in history[0]["content"]  # the saved answer keeps it


@pytest.mark.parametrize("draft,expected", [
    ("Fee $500 [cite:1][2](https://forrt.org/p2/).", [1]), ("Fee $500 [cite:1][2] vs $600.", [1]), ("Fee $500 [cite:1][cite:2][3] vs $600.", [1, 2]),
    ("| A | B |\n| --- | --- |\n| $500 [cite:1][2] | $600 |", [1]),
])
def test_a_number_directly_after_a_source_is_not_a_source(draft, expected):
    clean = citations.markdown(citations.tag(draft, PAGES))
    html, _, refs, saved, snapshot = qualle.ReferenceProcessor().render_forrt_answer(clean, PAGES)
    assert [ref["url"] for ref in refs] == [PAGES[n]["url"] for n in expected]
    assert "cite:" not in html and SOURCE_MARK not in html
    edited = citations.for_editor(saved, {int(n) for n in snapshot["pages"]})
    assert edited.replace("\\", "") == draft
    assert qualle.ReferenceProcessor().render_from_snapshot(edited, snapshot)[0] == html


def test_the_mark_of_a_source_is_not_part_of_the_url_before_it():
    saved = citations.markdown(citations.tag("See https://forrt.org/df$score[cite:3] (APC in US$).", PAGES))
    assert forrt_checks.autolink(saved) == f"See <https://forrt.org/df$score>{SOURCE_MARK}[3] (APC in US$)."


def test_deeply_nested_quotes_do_not_stall_the_search_for_code():
    # Two readings of each space doubled the time with every level.
    quoted = "> " * 300
    assert [m[0] for m in qualle.citation_code.code_spans(f">     x[1]\n\n{quoted}Claim [1].")] == [">     x[1]"]


def test_a_padded_table_cell_does_not_stall_the_search_for_formulas():
    # Each space once had several readings, so 300 spaces took more than a second and 3,000 would take minutes.
    padded = " " * 3000
    table = f"| A | B |\n| - | - |\n| Fee [cite:1] | $500 per year{padded} |\n"
    assert citations.citation_ids(table, {1}) == [1]
    assert citations.citation_ids(f"$500 aa{padded}[1]{padded}**$500 aa{padded}x [cite:1]", {1}) == [1]


@pytest.mark.parametrize("link,shown", [
    ("[[cite:1]](https://forrt.org/a/)", "[1]"), ("[Study [cite:1]](https://forrt.org/a/)", "[Study](https://forrt.org/a/) [1]"),
    ("[Study [cite:1][cite:2]](https://forrt.org/a/)", "[Study](https://forrt.org/a/) [1][2]"),
])
def test_a_citation_inside_a_link_label_follows_the_link(link, shown):
    assert citations.markdown(citations.tag(f"See {link} and more [cite:2].", {1, 2})) == f"See {shown} and more [2]."
    pages = [{"url": "https://forrt.org/a/", "title": "A", "text": "x"}]
    checked = forrt_checks.strip_unsupported_links(f"See {link} and more [cite:2].", pages)[0]
    assert citations.markdown(citations.tag(checked, {1, 2})) == f"See {shown} and more [2]."
    code = "See [Run `[cite:1]` [cite:2]](https://forrt.org/a/)."
    assert forrt_checks.strip_unsupported_links(code, pages)[0] == "See [Run `[cite:1]`](https://forrt.org/a/) [cite:2]."
    removed = forrt_checks.strip_unsupported_links("See [Study [cite:1]](https://example.org/b).", pages)[0]
    assert removed == "See Study [cite:1]."


@pytest.mark.parametrize("label,shown", [("Study [cite:2]", "[Study][g] [2]"), ("[cite:2]", "[2]"), ("Study", "[Study][g]")])
def test_a_citation_inside_a_reference_link_follows_the_link(label, shown):
    pages = [{"url": "https://forrt.org/a/", "title": "A", "text": "x"}]
    text = f"See [{label}][g] here.\n\n[g]: https://forrt.org/a/"
    checked = forrt_checks.strip_unsupported_links(text, pages)[0]
    assert citations.markdown(citations.tag(checked, {1, 2})).startswith(f"See {shown} here.")
    removed = forrt_checks.strip_unsupported_links(text.replace("/a/", "/b/"), pages)[0]
    assert citations.markdown(citations.tag(removed, {1, 2})).strip() == f"See {shown.replace('[Study][g]', 'Study')} here."


def test_a_long_sequence_of_intervals_stays_literal():
    values = " and ".join(["[1, 2]"] * 60)
    assert not citations.citation_ids(f"The intervals are {values}.", {1, 2})
