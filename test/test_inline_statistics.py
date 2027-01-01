"""Common statistics in the final answer, beside the server's citation links."""

import json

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
Unsupported $\frac{1}{2}$ and $p < \alpha$ stay readable.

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
