"""Common statistics in the final answer, beside the server's citation links."""

import json
import string

import pytest
from bs4 import BeautifulSoup

from just_os.sanitize import render_markdown
from test_qualle import make_qualle, node


def test_statistics_in_a_cited_answer():
    answer = r"""Results:
* **Original:** $P <.05$ [0].
* **Replication:** $M r = 0.197$ [1].
* **Threshold:** $\le.05$ [0]."""
    papers = [node("Original"), node("Replication")]
    q = make_qualle(True, papers, papers, answer)
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert [item.text for item in soup.select("li")] == [
        "Original: P < .05 [1].",
        "Replication: M r = 0.197 [2].",
        "Threshold: ≤ .05 [1].",
    ]
    assert soup.li.strong.text == "Original:"
    links = soup.select('li a.reference-link[href="#"]')
    assert [json.loads(a["data-reference"])["title"] for a in links] == ["Original", "Replication", "Original"]


@pytest.mark.parametrize("source, expected", [
    ("$<.05$ [1]", "< .05 [1]"),
    ("$p &lt; .01$", "p < .01"),
    (r"$P \leq 0.050$", "P ≤ 0.050"),
    (r"$r \ge -.20$", "r ≥ -.20"),
    ("$r > −0.200$", "r > −0.200"),
    ("$p=.05$ and $p≥.10$", "p = .05 and p ≥ .10"),
])
def test_keep_direction_sign_and_precision(source, expected):
    assert BeautifulSoup(render_markdown(source), "html.parser").text == expected


def test_only_supported_expressions_in_prose_change():
    text = r"""Pay $5 or $10.50. A $ sign, $HOME, \$p=.05$ and $$p=.05$$ stay literal.
Unsupported $\frac{1}{2}$ and $p < \unknown$ stay readable.

`$p=.05$` and <code>$p=.05$</code> beside *$p=.05$*.

```
$P <.05$
```

[Result](https://example.org/$p=.05$) <script>$p=.05$</script>"""
    soup = BeautifulSoup(render_markdown(text), "html.parser")
    assert soup.p.text == text.split("\n\n")[0]
    assert [code.text.strip() for code in soup.select("code")] == ["$p=.05$", "$p=.05$", "$P <.05$"]
    assert soup.em.text == "p = .05"
    assert soup.a["href"] == "https://example.org/$p=.05$"
    assert not soup.find("script")


@pytest.mark.parametrize("source, expected", [
    (r"$p$ and $r$ with $\alpha$ and $1 - \beta$", "p and r with α and 1 - β"),
    (r"$p < \alpha$, $N=6,344$, $t(59) = -2.70$", "p &lt; α, N = 6,344, t(59) = -2.70"),
    (r"$\chi^2(1)=7.1$", "χ<sup>2</sup>(1) = 7.1"),
    (r"$\eta_p^2 \approx .010$", "η<sub>p</sub><sup>2</sup> ≈ .010"),
    (r"$ 95\%  $ and $+2.50% $", "95% and +2.50%"),
    (r"$95\%\ CI=[-.20,+.30]$", "95% CI = [-.20,+.30]"),
    (r"$M_{post} - M_{pre} = +2.10 \pm .03$", "M<sub>post</sub> - M<sub>pre</sub> = +2.10 ± .03"),
    (r"$p=2.10 \times 10^{-4}$", "p = 2.10 × 10<sup>-4</sup>"),
    (r"$F(1, 10)=2.0$, $z=-1.20e-03$, $2.50E+04$", "F(1, 10) = 2.0, z = -1.20e-03, 2.50E+04"),
    (r"$0.053$ and $P(H|x)$", "0.053 and P(H|x)"),
    (r"N $ 4,670, and $\Delta R^2 < .001$", "N $ 4,670, and Δ R<sup>2</sup> &lt; .001"),
    ("$P < .05 $ and $  r=-.20$ and $   t=+2.70  $", "P &lt; .05 and r = -.20 and t = +2.70"),
    (r"When x<y (N = 50), $2*3 = 6$ and $4*5 = 20$.", "When x&lt;y (N = 50), 2*3 = 6 and 4*5 = 20."),
    (r"x<y, $p_1$ > 0", "x&lt;y, p<sub>1</sub> &gt; 0"),
    (r"x<y, $p < .05$ > 0", "x&lt;y, p &lt; .05 &gt; 0"),
    (r"x<y, $a + b = 1$ > 0", "x&lt;y, a + b = 1 &gt; 0"),
    (r"x<y, $p=.05$ and z>0", "x&lt;y, p = .05 and z&gt;0"),
    (r"x<y and $2*3 = 6$ and $4*5 = 20$, unless x>z.", "x&lt;y and 2*3 = 6 and 4*5 = 20, unless x&gt;z."),
    (r"When x<y (N = 50), $0<i a=1$ and $j>0$.", "When x&lt;y (N = 50), 0 &lt; i a = 1 and j &gt; 0."),
    (r"When x<y and $0<i \le n$ and $j>0$.", "When x&lt;y and 0 &lt; i ≤ n and j &gt; 0."),
    (r"$0<i \le n$ and $j>0$", "0 &lt; i ≤ n and j &gt; 0"),
    (r"$a<b + c$ and $d>0$", "a &lt; b + c and d &gt; 0"),
    (r"$2*3 = 6$ and $4*5 = 20$", "2*3 = 6 and 4*5 = 20"),
    (r"$p < .05*$ and $q < .01*$", "p &lt; .05* and q &lt; .01*"),
    (r"$(x)_{1} + (y)_{2}$", "(x)<sub>1</sub> + (y)<sub>2</sub>"),
    (r"$p\!<\!.05$", "p &lt; .05"),
    (r"$F(1, 20) = 4.5; p = .04$", "F(1, 20) = 4.5; p = .04"),
    (r"$\text{p-value} < .05$", "p-value &lt; .05"),
    (r"$CI_{95\%} = [.1, .5]$", "CI<sub>95%</sub> = [.1, .5]"),
    (r"Estimate $\times$ weight, threshold $\le$ target", "Estimate × weight, threshold ≤ target"),
    (r"M $\pm$ SD and $10$ $\mp$ $2$", "M ± SD and 10 ∓ 2"),
    (r"$ x+1 $ and $d \ne 0$", "x+1 and d ≠ 0"),
])
def test_inline_math(source, expected):
    assert render_markdown(source) == f"<p>{expected}</p>"


@pytest.mark.parametrize("source", [
    r"$p \approx$ and $p \le$ and $p \times$ and $1 + 2 +$",
    r"$5-$10, $5 and $10 or US$99.99. $HOME_DIR$",
    r"$from 5-10$ and $ From 2*5 dollars $",
    "Pay $50 $ not math $",
    r"\$p=.05\$ and $$p=.05$$ and $\frac{a}{b}$",
    r"$p = \unknown{1}$ and $x^{1+{2}}$",
    r"$\text{hello world}$ and $plain text$",
])
def test_unsupported_and_non_math_dollars(source):
    assert render_markdown(source) == f"<p>{source}</p>"


def test_rendering_after_retrieval_and_on_cache_hit(tmp_path):
    from test_query_embeddings import CountingEmbed, full_turn_qualle

    answer = r"""Effects:
* **Original:** $\eta_p^2 = .010$ [0].
* **Repeat:** $p=2.10 \times 10^{-4}$ [1]."""
    q = full_turn_qualle(tmp_path, CountingEmbed(), answer)
    q.config["EVIDENCE_ROUTING"] = True
    for turn in range(2):
        evidence = {}
        final = list(q.get_response("What did the replication report?", f"chat-{turn}", evidence=evidence))[-1]
        assert final["outcome"] == "answered"
        assert bool(evidence.get("cached")) == bool(turn)
        soup = BeautifulSoup(final["message"], "html.parser")
        assert [tag.text for tag in soup.select("li sup")] == ["2", "-4"]
        assert soup.select_one("li sub").text == "p"
        assert [json.loads(a["data-reference"])["url"] for a in soup.select("li a")] == ["https://p/0", "https://p/1"]


def test_currency_next_to_math_and_markup():
    source = "Pay $5-$7. Fees **$0** or <$1,000. Pay $10 (20% off) for $  p=.010 $."
    assert BeautifulSoup(render_markdown(source), "html.parser").text == (
        "Pay $5-$7. Fees $0 or <$1,000. Pay $10 (20% off) for p = .010."
    )


@pytest.mark.parametrize("prefix", ["$50-100", "$10 (20% off)", "$5/d"])
def test_price_before_a_comparison(prefix):
    source = f"Funding of {prefix} ($p < .05$)."
    assert BeautifulSoup(render_markdown(source), "html.parser").text == f"Funding of {prefix} (p < .05)."


def test_price_range_before_unparenthesized_math():
    assert render_markdown("Cost $ 50-100 and $p < .05$") == "<p>Cost $ 50-100 and p &lt; .05</p>"


@pytest.mark.parametrize("notation, expected", [("$< .05$", "&lt; .05"), ("$  p=.05 $", "p = .05")])
def test_price_before_unsupported_span_and_math(notation, expected):
    prefix = "Cost $50 $ not math $ and "
    assert render_markdown(prefix + notation) == f"<p>{prefix}{expected}</p>"


@pytest.mark.parametrize("prefix", [
    "Paid $50 per participant (N = 80), yielding",
    "Participants received $5–$10 (N = 60), with",
    "Price $100-200,",
    "Cost $10/h,",
])
def test_price_and_sample_size_before_statistics(prefix):
    source = prefix + r" $p < .05$ and $\alpha=.05$."
    assert BeautifulSoup(render_markdown(source), "html.parser").text == prefix + " p < .05 and α = .05."


@pytest.mark.parametrize("price", ["$50", "$5-$10", "$50 (N = 80)", "$50-100."])
@pytest.mark.parametrize("notation, expected", [
    ("$< .05$", "< .05"),
    ("$-.20$", "-.20"),
    (r"$(1 - \beta)$", "(1 - β)"),
    ("$ p < .05$", "p < .05"),
])
def test_math_after_prices_preserves_the_price(price, notation, expected):
    output = render_markdown(f"Cost {price} {notation}")
    assert BeautifulSoup(output, "html.parser").text == f"Cost {price} {expected}"


@pytest.mark.parametrize("title", ["$x_1$", "x<y", "a < b and $p_1$", "x<b and $p_1$ > 0"])
def test_math_does_not_change_raw_html_attributes(title):
    source = f'See<a title="{title}" href="https://example.org/$a*b$">$p=.01$</a>'
    link = BeautifulSoup(render_markdown(source), "html.parser").a
    assert link["href"] == "https://example.org/$a*b$"
    assert link["title"] == title
    assert link.text == "p = .01"


@pytest.mark.parametrize("url", ["https://example.org/?a=$p=.05$&b=1", "https://example.org/$a*b$"])
def test_visible_urls_and_destinations_stay_literal(url):
    source = f"<{url}> and [{url}]({url}) beside $p=.05$."
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert [(a.text, a["href"]) for a in soup.select("a")] == [(url, url), (url, url)]
    assert soup.text.endswith("beside p = .05.")


def test_mail_address_and_malformed_anchor_are_literal():
    soup = BeautifulSoup(render_markdown("<mailto:$p_1$@example.org>"), "html.parser")
    assert soup.a.text == "$p_1$@example.org"
    assert soup.a["href"] == "mailto:$p_1$@example.org"
    # A math placeholder must not turn invalid HTML into a real link.
    source = "See <a href=https://example.org/$p=.05$>link</a>"
    assert render_markdown(source) == "<p>See &lt;a href=https://example.org/$p=.05$&gt;link</p>"


def test_inequalities_inside_code_stay_literal():
    text = "x<y, $p_1$ > 0"
    soup = BeautifulSoup(render_markdown(f"`{text}` and <code>{text}</code>"), "html.parser")
    assert [code.text for code in soup.select("code")] == [text, text]


def test_escaped_custom_element_keeps_literal_attribute():
    source = 'See <x-card title="$p_1$"> and $p_1$.'
    assert render_markdown(source) == '<p>See &lt;x-card title="$p_1$"&gt; and p<sub>1</sub>.</p>'


@pytest.mark.parametrize("variable", string.ascii_lowercase)
def test_comparisons_preserve_text_and_citations_for_every_variable(variable):
    answer = f"When x<{variable} [0] and z>0 [1], compare x<{variable} and $p_1$ > 0."
    papers = [node("Original"), node("Replication")]
    q = make_qualle(True, papers, papers, answer)
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.text == f"When x<{variable} [1] and z>0 [2], compare x<{variable} and p1 > 0."
    assert soup.sub.text == "1"
    assert [json.loads(a["data-reference"])["title"] for a in soup.select("a.reference-link")] == [
        "Original", "Replication",
    ]


@pytest.mark.parametrize("middle, expected", [
    ("y<c", "y<c"),
    ("$P <.05$", "P < .05"),
    ("$P >.05$", "P > .05"),
    ("$M r = 0.197$", "M r = 0.197"),
    ("$ p = .05$", "p = .05"),
])
def test_chained_comparisons_keep_both_cited_sources(middle, expected):
    papers = [node("Original"), node("Replication")]
    q = make_qualle(True, papers, papers, f"When x<b [0] and {middle} and z>0 [1].")
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.text == f"When x<b [1] and {expected} and z>0 [2]."
    assert [a.text for a in soup.select("a.reference-link")] == ["[1]", "[2]"]
    assert [ref["title"] for ref in final["metadata"]["references"]] == ["Original", "Replication"]


@pytest.mark.parametrize("operand, visible", [("**x**", "x"), ("(x)", "(x)"), ("*x*", "x")])
def test_formatted_left_operand_keeps_the_citation(operand, visible):
    papers = [node("Original")]
    q = make_qualle(True, papers, papers, f"When {operand}<b [0] and z>0.")
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.text == f"When {visible}<b [1] and z>0."
    assert soup.select_one("a.reference-link").text == "[1]"


@pytest.mark.parametrize("comparison, visible", [
    ("x <b [0] and t(20)>0", "x <b [1] and t(20)>0"),
    ("x<b and p = .05 [0] and z>0", "x<b and p = .05 [1] and z>0"),
    ("x<math and p=.05 [0] and z>0", "x<math and p=.05 [1] and z>0"),
    ("x<b and p=.05[0] and z>0", "x<b and p=.05[1] and z>0"),
    ("x <math and r=-0.25[0] and z>0", "x <math and r=-0.25[1] and z>0"),
    ("x<b and df=20[0] and z>alpha", "x<b and df=20[1] and z>alpha"),
    ("x<math and p=.05[0] and z>$.05$. Conclusion follows", "x<math and p=.05[1] and z>.05. Conclusion follows"),
    ("x<b and M = 2.5[0] and SD = 1.2 and z>(0)", "x<b and M = 2.5[1] and SD = 1.2 and z>(0)"),
    ("x<b and z>$0$ [0]", "x<b and z>0 [1]"),
    ("score<math and df=20[0] and z>0", "score<math and df=20[1] and z>0"),
    ("x<b and score>0 [0]", "x<b and score>0 [1]"),
    ("x<math and df=20[0] and z>=0. Conclusion follows", "x<math and df=20[1] and z>=0. Conclusion follows"),
    ("x<b and p=.05[0] and z>=$.05$", "x<b and p=.05[1] and z>=.05"),
    ("x<b and z>=0 [0]", "x<b and z>=0 [1]"),
    ("x<math and df=20[0] and z>**0**", "x<math and df=20[1] and z>0"),
    ("x<a [0] and |z|>0", "x<a [1] and |z|>0"),
    ("x<i [0] and **z**>0", "x<i [1] and z>0"),
    ("x<q [0] and `z`>0", "x<q [1] and z>0"),
    ("x<var [0] and y<c and z>0", "x<var [1] and y<c and z>0"),
    ("x<math [0] and $P <.05$ and z>0", "x<math [1] and P < .05 and z>0"),
    ("x<alpha [0] and $P <.05$ and z>0", "x<alpha [1] and P < .05 and z>0"),
    ("the <data [0] subset ($P <.05$), z>0", "the <data [1] subset (P < .05), z>0"),
])
def test_prose_and_citations_cannot_become_tag_attributes(comparison, visible):
    papers = [node("Original"), node("Replication")]
    q = make_qualle(True, papers, papers, f"Given {comparison} [1].")
    final = list(q.get_response("What did the study find?", "chat"))[-1]
    soup = BeautifulSoup(final["message"], "html.parser")
    assert soup.text == f"Given {visible} [2]."
    assert [link.text for link in soup.select("a.reference-link")] == ["[1]", "[2]"]
    assert [ref["title"] for ref in final["metadata"]["references"]] == ["Original", "Replication"]


@pytest.mark.parametrize("equation", ["p = .05", "M r = 0.197", "r = -0.25", "df = 20", "M = 2.5 and SD = 1.2"])
def test_plain_equation_between_comparisons(equation):
    source = f"Given x<b and {equation} and z>0 [0]."
    assert BeautifulSoup(render_markdown(source), "html.parser").text == source


def test_attribute_values_can_contain_brackets():
    source = 'See<a href=https://example.org/a[0] title="p = .05 [1]" hidden>study</a>'
    link = BeautifulSoup(render_markdown(source), "html.parser").a
    assert link["href"] == "https://example.org/a[0]"
    assert link["title"] == "p = .05 [1]"
    assert link.text == "study"
    assert render_markdown("x<b x=1 hidden>z</b>") == "<p>x<b>z</b></p>"


def test_adjacent_html_with_valueless_attributes_stays_markup():
    soup = BeautifulSoup(render_markdown("x<b x y>z <i>nested</i></b>"), "html.parser")
    assert soup.b.text == "z nested"
    assert soup.b.i.text == "nested"
    assert render_markdown("Intro<p x y>Paragraph") == render_markdown("Intro<p>Paragraph")
    assert render_markdown("Intro<p x=1 hidden>Paragraph") == render_markdown("Intro<p>Paragraph")


def test_comparisons_preserve_adjacent_html_and_code():
    source = ('When a<b and b>c, see<b hidden disabled>bold</b> and '
              'see<a title="x<b and b>c" href="https://example.org">details</a>. '
              'Example `x<b and $p_1$ > 0`. <script>alert(1)</script>')
    soup = BeautifulSoup(render_markdown(source), "html.parser")
    assert soup.p.text.startswith("When a<b and b>c, seebold and seedetails.")
    assert soup.b.text == "bold"
    assert soup.a["title"] == "x<b and b>c"
    assert soup.a["href"] == "https://example.org"
    assert soup.code.text == "x<b and $p_1$ > 0"
    assert "alert" not in soup.text


def test_entity_after_price_is_decoded_once():
    assert render_markdown("Pay $50 $&lt;.05$") == "<p>Pay $50 &lt; .05</p>"
    assert render_markdown("Pay $50 $&amp;lt;.05$") == "<p>Pay $50 $&amp;lt;.05$</p>"
