"""Extract cited prose from rendered answers and saved source discussions."""

import re

CITATION_GROUP = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\](?!\()")


def rendered_prose(html: str) -> str:
    """Keep the renderer's block boundaries and exclude code and linked markers."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    # Remove nested code before decomposing its parent pre element.
    for tag in reversed(soup.select("pre, code")):
        tag.decompose()
    for link in soup.select("a"):
        link.replace_with(CITATION_GROUP.sub("", link.get_text()))
    for br in soup.select("br"):
        br.replace_with(" ")
    for row in soup.select("tr"):
        cells = [cell.get_text().strip().replace("|", r"\|") for cell in row.select("th, td")]
        row.replace_with("| " + " | ".join(cells) + " |\n\n")
    for nested in soup.select("li > ul, li > ol"):
        nested.insert_before("\n\n")
    for block in soup.select("p, li, h1, h2, h3, h4, h5, h6"):
        block.append("\n\n")
    return soup.get_text().strip()
