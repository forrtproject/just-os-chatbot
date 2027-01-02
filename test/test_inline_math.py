"""Which bars in a table row separate cells and which belong to a formula (shared by rendering and source excerpts)."""
import random
from itertools import product

import pytest

from just_os.inline_math import mask_math_bars


PRICES = ["$10 [1]", "$1,250 per article [2]", "**$350** [2]", "US$600 [2]", "$-5 [1]", "$20–30", "Fee $500", "US$", "$",
          "$ per year", "$USD", "Paid in $", "$$", "$$$"]
FORMULAS = ["$p < 0.05$ [1]", "$(n=10)$ [2]", "$x_1$", "$5$ kg [1]", r"$\alpha$ level", "$x[2]$", "$ x $ and y"]
BARS = ["$|x|$ [1]", "$2|x|$", "$-|x|$ [2]", "$E[X | Y]$ [1]", "$(X|Y)$ [2]", "$P(A|B) = .5$", "$|r| > 0.3$ [1]",
        "$ |x| $ [1]", "$|a - b|$ and $|c|$", "$$2|x|$$", "$2|x|$-1 [1]", "$10 for $|x|$ [1]", "Paid in $ or $|x|$ [1]"]


def table(cells, framed=True, separator=" | "):
    edge = separator.strip("|")[:1]

    def line(row):
        return f"|{edge}{separator.join(row)}{edge}|" if framed else separator.join(row)

    return "\n".join(map(line, (["H"] * len(cells), ["---"] * len(cells), cells)))


def assert_columns(cells, framed, separator):
    expected = table([cell.replace("|", " ") for cell in cells], framed, separator)
    assert mask_math_bars(table(cells, framed, separator)) == expected, cells


@pytest.mark.parametrize("separator", [" | ", "|"])
@pytest.mark.parametrize("framed", [True, False])
def test_every_pair_of_cells_keeps_its_formula_bars_and_its_column(framed, separator):
    for cells in product(["Plan [1]", "2025", *PRICES, *FORMULAS, *BARS], repeat=2):
        assert_columns(cells, framed, separator)


@pytest.mark.parametrize("framed", [True, False])
@pytest.mark.parametrize("width", [3, 4, 5])
def test_longer_rows_combine_prices_units_and_formulas(width, framed):
    choose = random.Random(width)
    for _ in range(1500):
        assert_columns(choose.choices(["Plan [1]", "2025", *PRICES, *FORMULAS, *BARS], k=width), framed, " | ")


@pytest.mark.parametrize("cells", [
    ["A", "$ per year", "Alpha", "$|x|$ [1]"], ["$10", "Alpha", "$ |x| $ [1]"], ["$10", "Plan [1]", "$|x|$ [2]"],
    ["$USD", "Plan [1]", "$EUR"], ["Cost $10", "Plan [1]", "Currency $"], ["$$", "Plan [1]", "$$"],
    ["$US", "Plan [1]", "$CA [2]"], ["$", "Plan", "$|x|$"], ["$500", "2025", "$"], ["$", "$x_1$", "$"],
])
@pytest.mark.parametrize("framed", [True, False])
def test_compact_rows_with_several_readings(cells, framed):
    assert_columns(cells, framed, "|")


NAMED = ["$|mean_1 - mean_2|$ [1]", "$|mean[1] - mean[2]|$ [3]", "$Var(Y | X) = R$ [1]", "$|beta|$", "$2|err| = N$ [1]",
         "$1 - P(data | H_0) = R$", r"$|\mathbf{mean}|$", "$|AIC_1 - AIC_2| < 2$", "$0 < |SMD| < 1$", "$P(data|model)$"]


@pytest.mark.parametrize("formula", NAMED)
@pytest.mark.parametrize("framed", [True, False])
def test_named_variables_in_a_formula_are_not_prose(formula, framed):
    others = ["$10", "$10k", "$0", "$10 to $20", "$US", "$CA [2]", "A", "N/A", "p < 0.05", "-", "Plan [1]"]
    for a, b in product(others, repeat=2):
        for cells in [[a, formula], [formula, a], [a, b, formula], [a, formula, b]]:
            assert_columns(cells, framed, " | ")
    for other in ["$10", "$10k", "$US", "A", "Plan [1]"]:
        assert_columns([other, formula], framed, "|")


def test_a_table_can_have_one_column():
    for formula in NAMED:
        assert_columns([formula], True, " | ")


@pytest.mark.parametrize("formula", ["$0 < |beta| < 1$", "$2|x| = N$", "$1 - P(data | H_0) < 0.05$", "$10 + |score| = 20$",
                                     "$0.5 Var(Y | X)$", "$10 + x | score = 20$", "$|err|$", "$2|err|$"])
@pytest.mark.parametrize("width", [2, 3, 4])
@pytest.mark.parametrize("framed", [True, False])
def test_named_variables_directly_below_a_table(formula, width, framed):
    above = table([str(i) for i in range(width)], framed) + "\n"
    for line in ("The cutoff is {} [1].", "{} [1]."):
        below = line.format(formula)
        assert mask_math_bars(above + below) == above + below.replace("|", " ")
    compact, below = above.replace(" | ", "|"), f"The cutoff is {formula} [1]."
    assert mask_math_bars(compact + below) == compact + below.replace("|", " ")


@pytest.mark.parametrize("formula", ["$2|x|$", "$|x|$", "$ 2|x| kg $", "$|x| = 1$", "$$|x|$$"])
@pytest.mark.parametrize("line", ["{} [2]", "{} was the cutoff [2].", "The cutoff was {} [2]."])
@pytest.mark.parametrize("framed", [True, False])
def test_a_formula_directly_below_a_table_is_not_a_row(formula, line, framed):
    above = table(["1", "2", "3 [1]"], framed, "|") + "\n"
    below = line.format(formula)
    assert mask_math_bars(above + below) == above + below.replace("|", " ")


@pytest.mark.parametrize("source", ["[1]", "([1])", "**[1]**", "text __[1]__", "([cite:1])", "**([1])**"])
def test_a_source_between_display_formulas_is_not_part_of_one(source):
    row = f"| a $$ {source} | $$|x| in [0, 1]$$ {source} | $$ plans {source} |"
    text = table(["A", "B", "C"]) + "\n" + row
    assert mask_math_bars(text) == text.replace("$$|x| in", "$$ x  in")


@pytest.mark.parametrize("source", ["[1]", "**[1]**", "__[1]__"])
def test_a_source_between_dollars_in_a_row_is_not_part_of_a_formula(source):
    row = f"|$5 {source}|$|x|$|$x {source}|"
    text = table(["A", "B", "C"]) + "\n" + row
    assert mask_math_bars(text) == text.replace("|x|", " x ")


@pytest.mark.parametrize("formula", ["$|x| * ([1])$", "$|x| *[1]*$", "$2 *[1] + |x|$", "$|x| + ([2])$"])
def test_a_bracketed_index_stays_in_its_formula(formula):
    text = table(["A", "B", "C"]) + f"\n| {formula} | A | $ |"
    assert mask_math_bars(text) == text.replace("|x|", " x ")


@pytest.mark.parametrize("row", ["$500|Plan [1]|$x[2]$", "$500|Plan [1]|$", "$|Plan [1]|$", "$5|Basic|$ [1]"])
def test_an_unframed_price_row_stays_in_the_table(row):
    text = "A|B|C\n---|---|---\n1|2|3\n" + row
    assert mask_math_bars(text) == text


def test_display_math_cannot_hide_a_table():
    tiers = "Tier $$ is cheap.\n\n" + table(["A", "$$"]) + "\n\nTier $$ is listed above."
    assert mask_math_bars(tiers) == tiers
    windows = tiers.replace("\n", "\r\n")
    assert mask_math_bars(windows) == windows
    priced = tiers.replace("is cheap", r"costs \$50 [1]").replace("is listed above", r"costs \$100 [2]")
    assert mask_math_bars(priced) == priced
    escaped = r"Tier $$ costs \$50 [1] for a|b" + "\n" + r"and tier $$ costs \$100 [2]."
    assert mask_math_bars(escaped) == escaped
    for interval in ("$$\n|x| in [0, 1]\n$$", "$$\n|x| in   [0, 1]\n$$", "$$\n|x| in\n[0, 1]\n$$"):
        assert mask_math_bars(interval) == interval.replace("|", " ")
    display = "$$\n|a| = |b|\n$$"
    assert mask_math_bars(display) == display.replace("|", " ")
    assert mask_math_bars("\0" + display) == "\0" + display.replace("|", " ")


def test_a_long_line_of_dollars_finishes():
    text = "A|B\n---|---\n" + "$x|y|$ " * 150
    assert len(mask_math_bars(text)) == len(text)
    row = "A|B\n---|---\n" + "$x|y|$ " * 5000
    assert len(mask_math_bars(row)) == len(row)
    line = "$x|y|$ " * 5000
    assert mask_math_bars(line) == line.replace("|", " ")
    for line in ("| $ " + "word " * 3000 + "$ |", "| $" + "|" * 15000 + "a $ |", "a | b\n- | -\n" + "".join(f"$ {'| ' * i}a $ " for i in range(1, 190, 2))):
        assert len(mask_math_bars(line)) == len(line)
