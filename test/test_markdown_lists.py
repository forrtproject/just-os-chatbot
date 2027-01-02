"""Final answer HTML for fixed Markdown, independent of prompts and model output."""

import json
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup

from just_os.sanitize import render_markdown
from test_answer_cache import cache
from test_evidence_routing import default_chat, respond
from test_qualle import make_qualle, node
from test_transform_followup import MemoryChatManager

EXAMPLE = """Common examples include:
* **Data collection:** First example [1].
* **Analysis:** Second example [2]."""


def check_example(html):
    soup = BeautifulSoup(html, "html.parser")
    assert [tag.name for tag in soup.find_all(recursive=False)] == ["p", "ul"]
    assert soup.p.text == "Common examples include:"
    items = soup.select("ul > li")
    assert [item.strong.text for item in items] == ["Data collection:", "Analysis:"]
    assert [item.text for item in items] == ["Data collection: First example [1].", "Analysis: Second example [2]."]
    return soup


def test_paper_answer_and_cached_repeat():
    papers = [node("Unused"), node("Collection"), node("Analysis")]
    q = make_qualle(True, papers, papers, EXAMPLE)
    q.answer_cache = cache()
    for question in ("What is preregistration?", "what is preregistration"):
        final, evidence = respond(q, question)
        soup = check_example(final["message"])
        links = soup.select('li a.reference-link[href="#"]')
        assert [json.loads(a["data-reference"])["title"] for a in links] == ["Collection", "Analysis"]
    assert evidence["cached"]


@pytest.mark.parametrize("route", ["forrt", "both"])
def test_page_and_mixed_answers_and_followups(tmp_path, route):
    # Mixed answers use zero-based chunk ids. FORRT uses one-based page ids.
    answer = EXAMPLE if route == "forrt" else EXAMPLE.replace("[1]", "[0]").replace("[2]", "[1]")
    q = default_chat(tmp_path, route, answer)
    q.chat_manager = MemoryChatManager()
    if route == "forrt":
        pages = [{"n": i, "title": title, "url": f"https://forrt.org/{i}/"}
                 for i, title in enumerate(("Collection", "Analysis"), 1)]
        q.forrt_pages.answer = lambda *a, **kw: {"text": answer, "sources": pages, "found": True}
    first, _ = respond(q, "Which research teams can I join?")
    q.query_processor.rephrase_with_mode = lambda query, *a, **kw: (query, "transform_only")
    followup, evidence = respond(q, "List the examples again")
    assert evidence["route"] == "transform_only"
    for final in (first, followup):
        assert final["outcome"] == route
        soup = check_example(final["message"])
        assert len(final["metadata"]["references"]) == 2
        if route == "both":
            assert len(soup.select("li a.reference-link")) == 2


def test_lookup_and_arena():
    papers = [node("Unused"), node("Collection"), node("Analysis")]
    q = make_qualle(True, papers, papers, EXAMPLE)
    arena = list(q.get_arena_response("Give examples", ["model-a"]))[-1]
    check_example(arena["responses"][0]["message"])
    q.route = lambda query, router=None: "forrt_lookup"
    q.forrt_lookup = SimpleNamespace(answer=lambda query: EXAMPLE)
    final, _ = respond(q, "Where can I find examples?")
    assert final["outcome"] == "forrt_lookup"
    check_example(final["message"])


@pytest.mark.parametrize("intro,items", [
    ("Common examples include:", "* **First**\n    * nested\n* *Second*"),
    ("**Praktische Schritte**", "- Daten\n- Code"),
    ("**Ejemplos:**", "1. Uno\n2. Dos"),
    ("Here are two examples.", "+ Collect\n+ Analyse"),
    ("Here are the steps", "* First.\n* Next.\n* Last."),
    ("Options", "* First\n    * nested\n* Last"),
    ("Two steps", "1. First step\n   - Detail A\n2. Second step"),
    ("Options", "* First\n  1. Sub 1\n  2. Sub 2\n* Second"),
    ("The difference is A\n- B, as shown below:", "* First\n* Second"),
    ("The difference is A\n- B, as shown below:", "- First\n- Second"),
    ("The product is 2\n* 3 = 6.\n**Key takeaways:**", "* First\n* Second"),
    ("The product is 2\n* 3 = 6 [0]:", "* First\n* Second"),
    ("The threshold is 0.05.", "* A\n* B"),
    ("Possible values", "* 1\n* 2"),
    ("Possible labels", "* a\n* b"),
    ("Two options", "1. Collect\n2. Analyse"),
    ("Two options", "1. Collect\n1. Analyse"),
    ("One step:", "* Share"),
    ("**Results**:", "- 0.25 SD units"),
    ("Estimates:", "- 0.25 SD units\n- 0.50 SD units"),
    ("Estimates:", "- 0.25 SD units\n  in the first trial\n- 0.50 SD units"),
    ("Estimates", "+ .25 units\n\n+ .50 units"),
    ("Estimates", "- .25 units\n  - First trial"),
    ("A full sentence.", "- 2 examples"),
    ("Counts:", "* 2 participants"),
])
def test_same_as_a_blank_line_before_the_list(intro, items):
    expected = render_markdown(f"{intro}\n\n{items}")
    assert "<li>" in expected
    assert render_markdown(f"{intro}\n{items}") == expected


def test_preserve_other_blocks_and_literal_markers():
    text = """*Emphasis*, p* and 2 * 3. Use `* literal`.
The product is 2
* 3
* 4.

| Formula | Value |
| --- | --- |
| 2 * 3 | 6 |

    Example:
    * literal

```text
Example:
* literal
```

Example:
* real"""
    soup = BeautifulSoup(render_markdown(text, extensions=["tables"]), "html.parser")
    assert soup.em.text == "Emphasis" and "p* and 2 * 3" in soup.p.text
    assert "2\n* 3\n* 4" in soup.p.text
    assert soup.table.td.text == "2 * 3"
    assert [code.text.strip() for code in soup.select("code")] == ["* literal", "Example:\n* literal", "Example:\n* literal"]
    assert [item.text for item in soup.select("li")] == ["real"]


def test_multiline_inline_code_is_not_a_list():
    assert render_markdown("Use `like this:\n* literal\n* text`") == "<p>Use <code>like this:\n* literal\n* text</code></p>"


@pytest.mark.parametrize("text", [
    "According to the report from:\n2024. The authors argue X.",
    "Published in\n2020. First study.\n2021. Second study.",
    "The difference is A\n- B, as reported in\n2024. The authors conclude.",
    "The authors note\n1. First point\n2024. Another sentence.",
    "The authors note\n1. First point\n- a qualification.",
    "The authors note\n- a qualification.\n* First point",
    "**Alpha** times **beta**\n* 3",
    "The product is A\n* B\n* C",
    "The product is 2\n* 3 = 6",
    "The product is 2\n* 3 = 6.\nThe next product is 4\n* 5 = 20.",
    "The product is 2\n* (3 + 4) = 14",
    "The product is 2\n* -3 = -6",
    "The product is 2\n* 3,\n* 4.",
    "The product is (a + b)\n* (c + d)\n* (e + f)",
])
def test_ordinary_line_breaks_preserve_years_and_calculations(text):
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert soup.p.text == text.replace("**", "")


@pytest.mark.parametrize("ending", [" [0].", ". [0]", "[0][1].", " [0, 1].", " [cite:1].", " \ue0021\ue003\ue0022\ue003."])
@pytest.mark.parametrize("lead, op, term", [
    ("The product is 2", "*", "3 = 6"),
    ("The total is 4", "+", "5 = 9"),
    ("The difference is A", "-", "B"),
    ("The product is 4", "*", "(2 + 3) = 20"),
])
def test_citations_do_not_change_a_calculation_into_a_bullet(lead, op, term, ending):
    intro = f"{lead}\n{op} {term}{ending}\n**Key takeaways:**"
    soup = BeautifulSoup(render_markdown(f"{intro}\n{op} First\n{op} Second"), "html.parser")
    assert soup.p.text == intro.replace("**", "")
    assert [li.text for li in soup.select("ul > li")] == ["First", "Second"]


def test_wrapped_calculation_keeps_links_before_a_list():
    answer = "The product is 2\n* 3 = 6 [0].\nResults:\n* First [1]\n* Second [2]"
    papers = [node("Calculation"), node("Original"), node("Replication")]
    q = make_qualle(True, papers, papers, answer)
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.p.text == "The product is 2\n* 3 = 6 [1].\nResults:"
    assert [li.text for li in soup.select("ul > li")] == ["First [2]", "Second [3]"]
    assert [json.loads(a["data-reference"])["title"] for a in soup.select("a.reference-link")] == [
        "Calculation", "Original", "Replication",
    ]


@pytest.mark.parametrize("marker", ["-", "+", "*"])
@pytest.mark.parametrize("gap", ["\n", "\n\n"])
@pytest.mark.parametrize("intro, first, second", [
    ("Round 2", "10? [0]", "20! [1]"),
    ("Round 2", "12. [0]", "No response [1]"),
    ("Round 2", "7. [0] participants", "8. [1] participants"),
    ("Round 2", "12 [0]", "2 + 2 = 4 [1]."),
    ("Group 1", "2 + 2 = 4 [0].", "12 [1]"),
    ("The survey covered 2020", "2021, during the pandemic [0]", "2022, after reopening [1]"),
    ("The review compared Group A", "B, which preregistered [0]", "C, which did not [1]"),
    ("The review compared Group A", "B [0], which preregistered", "C [1], which did not"),
    ("The survey covered 2020", "2021 [0]; during the pandemic", "2022 [1]; after reopening"),
    ("Key results from 2023", "12; mostly in psychology [0]", "8; mostly in economics [1]"),
])
def test_cited_values_after_a_number_or_label_keep_both_links(marker, gap, intro, first, second):
    answer = f"{intro}\n{marker} {first}{gap}{marker} {second}"
    papers = [node("Original"), node("Replication")]
    q = make_qualle(True, papers, papers, answer)
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.p.text == intro
    assert [li.text.strip() for li in soup.select("ul > li")] == [
        first.replace("[0]", "[1]"), second.replace("[1]", "[2]"),
    ]
    assert [json.loads(a["data-reference"])["title"] for a in soup.select("li a.reference-link")] == [
        "Original", "Replication",
    ]


@pytest.mark.parametrize("items", [
    "- 10 [cite:1].\n- 20 [cite:2].",
    "* .25 \ue0021\ue003\n* 0.5 \ue0022\ue003",
    "  + -10 [0][1]\n  + +20 [2]",
    "- 12 [0]\n- 13 participants [1]",
    "- 12 [0]\n- 13 [1] participants",
    "* 12 [0]\n* [1] No response",
    "- 12% [0]\n\n- 13 [1]",
    "* 12 [0]\n\n* No response [1]",
])
def test_cited_numeric_siblings_use_the_same_list_as_a_blank_line(items):
    expected = render_markdown(f"Round 2\n\n{items}")
    assert expected.count("<li>") == 2
    assert render_markdown(f"Round 2\n{items}") == expected


@pytest.mark.parametrize("terms", [
    "* 3,\n* 4.",
    "* 3 [0]\n* 4.",
    "* 3\n* 4 [1].",
    "* 3 [0]\n* 4 = 24 [1].",
    "* A [0]\n* B [1].",
    "* 3 [0]\n+ 4 [1].",
    "* 3 [0]\n  * 4 [1].",
])
def test_wrapped_arithmetic_is_not_a_pair_of_cited_list_items(terms):
    source = f"The product is 2\n{terms}"
    assert render_markdown(source) == f"<p>{source}</p>"


@pytest.mark.parametrize("equation, item", [
    ("The product is 2\n* 3 = 6 [0]", "* 4 [1]."),
    ("The calculated value\nis 2\n* 3 [0]\n* 4 = 24 [1].", "* 5 [2]"),
    ("The result is 2\n+ 3 [0]\n+ 4 = 9 [1]", "+ 2 + 2 = 4 [2]"),
    ("The result is 2\n* 3 [0]\n+ 4 = 10. [1]", "+ First [2]"),
    ("The result is 2\n+ 3 + 1 [0]\n+ 4 = 10 [1]", "+ First [2]"),
])
def test_list_starts_after_a_complete_cited_equation(equation, item):
    soup = BeautifulSoup(render_markdown(f"{equation}\n{item}"), "html.parser")
    assert soup.p.text == equation
    assert [li.text for li in soup.select("ul > li")] == [item[2:]]


@pytest.mark.parametrize("intro, items", [
    ("The difference is A\n- B, as shown below:", "- 0.25\n- 0.50"),
    ("The difference is A\n- B, as reported in the study.", "- 1\n- 2"),
    ("The difference is A\n- B.", "* a\n* b"),
    ("The difference is A\n- B [0].", "- 1 [1]\n- 2 [2]"),
    ("The product is 2\n* 3. [0]", "- 4 [1]\n- 5 [2]"),
    ("The product is 2\n* 3?", "* 4\n* 5"),
    ("The product is 2\n* 3!", "* 4\n* 5"),
    ("The difference is A\n- B, as reported [0].", "- First [1]\n- Second [2]"),
    ("The product is 2\n* 3 [0], as reported.", "* 4, in March [1]\n* 5, in April [2]"),
])
def test_finished_calculations_do_not_absorb_short_bullets(intro, items):
    soup = BeautifulSoup(render_markdown(f"{intro}\n{items}"), "html.parser")
    assert soup.p.text == intro
    assert [li.text for li in soup.select("ul > li")] == [line[2:] for line in items.splitlines()]


@pytest.mark.parametrize("gap", ["\n", "\n\n"])
@pytest.mark.parametrize("intro, marker", [
    ("The difference is A\n- B. [0]", "-"),
    ("The product is 2\n* 3. [0]", "*"),
    ("The sum is 4\n+ 5 [0]!", "+"),
    ("The product is 2\n* 3 [0], as reported above.", "-"),
])
def test_cited_calculation_before_numeric_bullets(intro, marker, gap):
    source = f"{intro}\n{marker} 7 [1]{gap}{marker} 8 [2]"
    papers = [node("Calculation"), node("First"), node("Second")]
    q = make_qualle(True, papers, papers, source)
    final, _ = respond(q, "What did the study find?")
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.p.text == intro.replace("[0]", "[1]")
    assert [li.text.strip() for li in soup.select("ul > li")] == ["7 [2]", "8 [3]"]
    assert [json.loads(a["data-reference"])["title"] for a in soup.select("a.reference-link")] == [
        "Calculation", "First", "Second",
    ]


@pytest.mark.parametrize("punctuation", ["?", ".", "：", ",", ";"])
def test_parallel_cited_numbers_after_prose_stay_in_the_list(punctuation):
    source = f"The counts were 2\n- 12{punctuation} [0]\n- 13{punctuation} [1]"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == "The counts were 2"
    assert [li.text for li in soup.select("ul > li")] == [f"12{punctuation} [0]", f"13{punctuation} [1]"]
    assert not soup.ol


@pytest.mark.parametrize("separator", [",", ";"])
def test_multiple_citations_after_a_value_are_not_a_description(separator):
    items = [f"12 [0]{separator} [1]", f"13 [2]{separator} [3]"]
    source = f"The counts were 2\n- {items[0]}\n- {items[1]}"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == "The counts were 2"
    assert [li.text for li in soup.select("ul > li")] == items


@pytest.mark.parametrize("separator", [", ", "; ", " and "])
@pytest.mark.parametrize("items", [
    ["12. [0]{}[1]", "13. [2]"],
    ["12. [0]", "13. [1]{}[2]"],
    ["7. [0]{}[1] participants", "8. [2]{}[3] participants"],
    ["12 [0]{}[1] participants", "13 [2] participants", "14 [3] participants"],
])
def test_cited_numbers_can_have_different_numbers_of_sources(items, separator):
    items = [item.replace("{}", separator) for item in items]
    soup = BeautifulSoup(render_markdown("The counts were 2\n- " + "\n- ".join(items)), "html.parser")
    assert soup.p.text == "The counts were 2"
    assert [item.text.strip() for item in soup.select("ul > li")] == items


@pytest.mark.parametrize("group", [
    "[7], [8]", "[7]; [8]", "[7] and [8]", "[7], and [8]", "[7]; or [8]", "[7]–[8]",
    "[7] & [8]", "[7], & [8]", "[7] and/or [8]", "[7], and/or [8]", "[7], und [8]", "[7] et [8]",
    "[7], [8], and [9]", "[cite: 7], and [cite: 8]", "\ue0027\ue003, and \ue0028\ue003",
])
@pytest.mark.parametrize("first, second", [
    ("3 {}", "4 {} participants"),
    ("3. {} participants", "4. {} participants"),
    ("3 {}, as reported.", "4 {} participants"),
    ("3 {}, as reported.", "4 {}"),
    ("3 {}.", "4 {}, in March"),
    ("3. {}", "4 {}"),
    ("3 {}, in March", "4 {}, in April"),
])
def test_several_sources_read_like_one(first, second, group):
    def structure(*sources):
        items = [item.format(source) for item, source in zip((first, second), sources)]
        source = "The product is 2\n* " + "\n* ".join([*items, "5 [7]"])
        soup = BeautifulSoup(render_markdown(source), "html.parser")
        return [(tag.name, tag.text.strip().replace(group, "[7]")) for tag in soup.select("p, li")]

    expected = structure("[7]", "[7]")
    for sources in [(group, "[7]"), ("[7]", group), (group, group)]:
        assert structure(*sources) == expected


def test_numeric_link_after_a_source_is_prose():
    source = "The product is 2\n* 3 [0], [1](https://forrt.org/) explains why.\n* First [2]\n* Second [3]"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == "The product is 2\n* 3 [0], 1 explains why."
    assert soup.p.a["href"] == "https://forrt.org/"
    assert [item.text for item in soup.select("ul > li")] == ["First [2]", "Second [3]"]


def test_nested_ordered_item_with_a_numeric_link_is_not_a_cited_value():
    soup = BeautifulSoup(render_markdown("* 7. [1](https://forrt.org/) participants"), "html.parser")
    link = soup.select_one("ul > li > ol > li > a")
    assert link.text == "1" and link["href"] == "https://forrt.org/"


@pytest.mark.parametrize("gap", ["\n", "\n\n"])
@pytest.mark.parametrize("factor, first, second", [
    ("5. [0]", "First finding", "Second finding"),
    ("5 [0] and [1].", "First finding", "Second finding"),
    ("5 [0]–[1].", "First finding", "Second finding"),
    ("5 [cite: 1] or [cite: 2].", "First finding", "Second finding"),
    ("5. [0], [1]", "First finding", "Second finding"),
    ("5! [0], [1]", "7 [2],", "8"),
    ("5 [0]! [1]", "7", "8"),
    ("5 [0], [1], as reported.", "First finding", "Second finding"),
    ("5 [0].", "7 participants", "8 participants"),
    ("5 [0]!", "$p < .05$", "$p < .01$"),
    ("5 [0]:", "7", "8"),
    ("5： [0]", "7", "8"),
])
def test_completed_factor_before_cited_bullets(factor, first, second, gap):
    intro = f"The sum is 4\n+ {factor}"
    source = f"{intro}{gap}+ {first} [1].\n+ {second} [2]."
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == intro
    assert [li.text.strip() for li in soup.select("ul > li")] == [
        f"{first.strip('$')} [1].", f"{second.strip('$')} [2].",
    ]


@pytest.mark.parametrize("terms", [
    "- 12\n- 2 + 2 = 4 [1].",
    "- 12 [0]\n- 2 + 2 = 4.",
    "- 12 [0]\n  - 2 + 2 = 4 [1].",
    "- 12 [0]\n* 2 + 2 = 4 [1].",
])
def test_numbered_heading_alone_does_not_turn_arithmetic_into_a_list(terms):
    source = f"Round 2\n{terms}"
    assert render_markdown(source) == f"<p>{source}</p>"


@pytest.mark.parametrize("literal", [
    "`[1]`", r"\[1]", "[1](https://forrt.org/)",
    r"\` then `[1]`", r"\\`[1]`", "`example ``` [1]`", "`example [1]\ncontinued`",
])
def test_literal_numbers_are_not_independent_sources(literal):
    source = f"Round 2\n- 12 [0]\n- 2 + 2 = 4 {literal}"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert not soup.li
    assert soup.p.text.startswith("Round 2\n- 12 [0]\n- 2 + 2 = 4 ")


@pytest.mark.parametrize("gap", ["\n", "\n\n"])
def test_escaped_backticks_do_not_hide_a_real_source(gap):
    source = "Round 2\n- 12 [0]" + gap + r"- 2 + 2 = 4, \` [1] \`"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert [item.text.strip() for item in soup.select("ul > li")] == ["12 [0]", "2 + 2 = 4, ` [1] `"]
    assert not soup.code


def test_markers_inside_multiline_code_do_not_confirm_a_cited_pair():
    source = "Round 2\n- 12 [0], `example\n- 2 + 2 = 4 [1]`"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert not soup.li
    assert soup.p.code.text == "example\n- 2 + 2 = 4 [1]"


@pytest.mark.parametrize("intro, value", [
    ("The coefficient was", "0.25 SD units"),
    ("The effect was:", ".35 points"),
    ("The temperature changed by", "2 °C"),
    ("Die Änderung betrug", "1,50 %"),
    ("La diferencia fue", "2.5e-3 ms"),
])
@pytest.mark.parametrize("sign", ["-", "+", "−"])
def test_wrapped_measurement_keeps_its_sign_and_citation(intro, value, sign):
    answer = f"{intro}\n{sign} {value} [0]."
    papers = [node("Measurement")]
    q = make_qualle(True, papers, papers, answer)
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert " ".join(soup.p.text.split()) == f"{intro} {sign} {value} [1]."
    assert soup.p.select_one("a.reference-link").text == "[1]"
    assert not soup.li


@pytest.mark.parametrize("heading", ["**Key takeaways:**", "Key takeaways:"])
def test_signed_value_before_a_list_keeps_its_sign(heading):
    source = f"The estimate was:\n- 0.25 SD units [0].\n{heading}\n- First point\n- Second point"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == "The estimate was:\n- 0.25 SD units [0].\nKey takeaways:"
    assert [item.text for item in soup.select("li")] == ["First point", "Second point"]


@pytest.mark.parametrize("sign", ["-", "+"])
@pytest.mark.parametrize("colon", [":", ""])
def test_separate_sentences_do_not_confirm_a_numeric_list(sign, colon):
    source = (f"The first estimate was{colon}\n{sign} 0.25 SD units [0].\n"
              f"The second estimate was{colon}\n{sign} 0.50 SD units [1].")
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == source
    assert not soup.li


def test_wrapped_year_inside_a_list_item():
    text = "Reports:\n* A appeared in\n2024. It was revised.\n* B followed."
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert [item.text for item in soup.select("li")] == ["A appeared in\n2024. It was revised.", "B followed."]


def test_wrapped_year_in_inline_code_stays_literal():
    text = "Reports:\n* Use `Date\n2024. Result` here\n* Next"
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert len(soup.select("li")) == 2
    assert soup.code.text == "Date\n2024. Result"


def test_lists_with_literal_backticks_and_backslashes():
    for intro in ("Note the ` accent. Examples include:", "Use `foo\\` for paths:"):
        assert render_markdown(intro + "\n* First\n* Second").count("<li>") == 2
    soup = BeautifulSoup(render_markdown("Use \\\\`like this:\n* literal\n* text`"), "html.parser")
    assert soup.code.text == "like this:\n* literal\n* text"


def test_nested_list_in_a_second_paragraph():
    html = render_markdown("* First topic\n\n    Sub-examples include:\n    * Sub 1\n    * Sub 2")
    soup = BeautifulSoup(html, "html.parser")
    assert [item.text for item in soup.select("li ul > li")] == ["Sub 1", "Sub 2"]


@pytest.mark.parametrize("intro, item", [
    ("*Community teams*", "- A single contact"),
    ("A full sentence.", "- A resource"),
    ("See [FORRT](https://forrt.org/)", "- A resource"),
    ("See the paper (Smith, 2024)", "- A summary of the methods"),
    ("Introduced in 2024", "- 2 examples"),
    ("Introduced in 2024", "- 1,000 participants enrolled"),
    ("See the paper (Smith, 2024)", "- N = 120 participants"),
    ("See the paper (Smith, 2024)", "- N = 120"),
    ("See the report (Table 1)", "- r = 0.35 in replication"),
    ("Visit [FORRT](https://forrt.org/).", "- Join the team"),
    ("See the glossary (updated 2024)", "- Open science"),
    ("Introduced in 2024.", "- Read the guidelines"),
    ("Next steps", "* Try sharing an example"),
    ("Next steps", "- **Share** a link"),
    ("These are available  ", "- Follow the guide"),
])
def test_single_bullet(intro, item):
    expected = render_markdown(f"{intro}\n\n{item}")
    assert len(BeautifulSoup(expected, "html.parser").select("ul > li")) == 1
    assert render_markdown(f"{intro}\n{item}") == expected


@pytest.mark.parametrize("indent", [2, 3, 4])
@pytest.mark.parametrize("parent, child", [("-", "-"), ("1.", "-"), ("*", "1."), ("1.", "1.")])
@pytest.mark.parametrize("separator", ["\n", "\n\n"])
def test_nested_items_keep_their_parent(indent, parent, child, separator):
    last = "2." if parent == "1." else parent
    text = f"Steps:\n{parent} Test{separator}{' ' * indent}{child} subtask\n{last} Repeat"
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    outer = soup.find(["ul", "ol"])
    assert outer.name == ("ol" if parent == "1." else "ul")
    assert [" ".join(li.stripped_strings) for li in outer.find_all("li", recursive=False)] == ["Test subtask", "Repeat"]
    assert outer.li.find("ol" if child == "1." else "ul").li.text == "subtask"


def test_nested_continuations_and_code():
    text = """Steps
- Test
  a continuation
  - First
    - Deep
  - Second
- Repeat

        - code

    More prose."""
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert "a continuation" in soup.ul.li.text
    assert soup.select_one("li li li").text == "Deep"
    assert len(soup.select("ul > li")) == 5
    assert soup.code.text.strip() == "- code"


def test_indented_marker_in_multiline_code_inside_list():
    text = "Steps:\n- Use `first\n  - literal` here\n- Last"
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert len(soup.select("li")) == 2
    assert soup.code.text == "first\n  - literal"


@pytest.mark.parametrize("pad", ["", "  "])
@pytest.mark.parametrize("next_item", ["\n- 0.50", "\n\n- 0.50", "\n  - Sub"])
def test_multiline_code_continues_a_numeric_item(pad, next_item):
    source = f"Estimates:\n- 0.25 (`first\n{pad}second`){next_item}"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == "Estimates:"
    assert soup.ul.li.code.text == f"first\n{pad}second"
    if "Sub" in next_item:
        assert soup.select_one("ul > li > ul > li").text == "Sub"
    else:
        assert soup.ul.find_all("li", recursive=False)[1].text.strip() == "0.50"


@pytest.mark.parametrize("indent", [2, 3, 4])
def test_code_in_a_loose_nested_item(indent):
    pad = " " * indent
    text = f"- Parent\n\n{pad}- Use `first\n{pad}- literal` here\n- Next"
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert soup.select_one("ul > li > ul > li code").text == f"first\n{pad}- literal"


@pytest.mark.parametrize("lead", ["Reports:\n\n", "Reports:\n- Parent\n  "])
def test_year_after_a_list_continuation(lead):
    soup = BeautifulSoup(render_markdown(lead + "- Appeared in\n    2024. Revised later."), "html.parser")
    assert "2024. Revised later." in soup.li.text
    assert not soup.ol


@pytest.mark.parametrize("pad", ["  ", "   "])
@pytest.mark.parametrize("first, second, tag", [("-", "-", "ul"), ("1.", "2.", "ol")])
def test_loose_siblings_with_leading_spaces(pad, first, second, tag):
    source = f"{pad}{first} First\n\n{pad}{second} Second"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert [li.text.strip() for li in soup.find(tag).find_all("li", recursive=False)] == ["First", "Second"]


@pytest.mark.parametrize("first, last, tag", [("-", "-", "ul"), ("1.", "2.", "ol")])
@pytest.mark.parametrize("pad", ["  ", "   ", "    "])
@pytest.mark.parametrize("separator", ["\n", "\n\n"])
def test_loose_items_follow_relative_indentation(first, last, tag, pad, separator):
    text = f"{first} Parent{separator}{pad}- First\n\n{pad}{pad}- Detail\n\n{pad}- Second\n{last} Next"
    outer = BeautifulSoup(render_markdown(text), "html.parser").find(tag)
    parent, following = outer.find_all("li", recursive=False)
    child, sibling = parent.ul.find_all("li", recursive=False)
    assert child.ul.li.text == "Detail"
    assert sibling.text.strip() == "Second"
    assert following.text.strip() == "Next"


def test_loose_code_continuation_keeps_relative_indent():
    text = "- Parent\n\n  - Use `first\n    second` here\n- Next"
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert soup.select_one("ul > li > ul > li code").text == "first\n  second"


@pytest.mark.parametrize("separator", ["\n", "\n\n"])
@pytest.mark.parametrize("indent", [2, 3, 4])
def test_numbered_section_with_children_after_prose(separator, indent):
    pad = " " * indent
    text = f"Two stages.\n1. **Proposal**{separator}{pad}* Design\n{pad}* Review\n\n2. **Results**"
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert soup.p.text == "Two stages."
    first, second = soup.ol.find_all("li", recursive=False)
    assert [first.strong.text, second.strong.text] == ["Proposal", "Results"]
    assert [li.text.strip() for li in first.ul.find_all("li", recursive=False)] == ["Design", "Review"]


def test_loose_ordered_sibling_after_prose():
    soup = BeautifulSoup(render_markdown("Two stages.\n1. Proposal\n\n2. Results"), "html.parser")
    assert soup.p.text == "Two stages."
    assert [li.text.strip() for li in soup.select("ol > li")] == ["Proposal", "Results"]


def test_ordered_siblings_across_indented_multiline_code():
    source = "Two stages.\n1. Proposal\n\n    `first\n    second`\n\n2. Results"
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text == "Two stages."
    first, second = soup.select("ol > li")
    assert first.p.text == "Proposal"
    assert first.code.text == "first\nsecond"
    assert second.text.strip() == "Results"


@pytest.mark.parametrize("literal", ["2. This is code", "* A literal marker", "1. Another example"])
def test_indented_code_alone_cannot_confirm_a_wrapped_list(literal):
    intro = "Two stages.\n1. Proposal"
    soup = BeautifulSoup(render_markdown(f"{intro}\n\n    {literal}"), "html.parser")
    assert soup.p.text == intro
    assert soup.pre.code.text.rstrip() == literal
    assert not soup.li
