"""Keep the requested author/year groups tied to their original chunk numbers."""

import re

from bs4 import BeautifulSoup

from just_os.reference_lookup import comparison_groups
from just_os.references import _doi, paper_key, plain_metadata
from just_os.sanitize import render_markdown


def study_sources(question, found, nodes):
    """Use the final context order, after ranking, backfill and any glossary inserts."""
    groups = comparison_groups(question, found)
    studies = {}
    for label, papers in groups.items():
        titles = {paper_key({"title": p.title}) for p in papers if p.title} - {""}
        dois = {p.doi for p in papers if p.doi}
        ids = []
        for i, node in enumerate(nodes):
            meta = plain_metadata(node.metadata)
            if _doi(meta) in dois or paper_key(meta) in titles:
                ids.append(str(i))
        studies[label] = {"ids": ids, "ambiguous": len(papers) > 1}
    return studies


def study_instructions(studies, chunks=None):
    """Only cited chunks survive into the editor. A candidate is not necessarily evidence."""
    lines = [
        "Keep these studies separate. Cite only the listed passages for each study's own results. "
        "Check the title and passage. A name and year alone do not identify a project. "
        "If ambiguous or unsupported, ask for the title or mark the result unavailable. "
        "Never substitute another project or year."
    ]
    if chunks is not None:
        lines.append("Make one table row per label below. Copy the exact label into the first cell. "
                     "Cite each row with its original [n] numbers. Keep caveats and copy numbers exactly. "
                     "For an ambiguous match or no citation, write 'Unavailable' without figures.")
    for label, study in studies.items():
        cites = " ".join(f"[{i}]" for i in study["ids"] if chunks is None or i in chunks)
        status = " (ambiguous)" if study["ambiguous"] else ""
        lines.append(f"{label}{status}: {cites or 'no matching passage'}")
    return "\n".join(lines)


CITE = re.compile(r"\[(\d+)\](?!\()")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*%?")


def faithful_table(markdown, prior, studies, chunks):
    """Check original chunk numbers before display renumbering can hide a swapped citation."""
    soup = BeautifulSoup(render_markdown(markdown, extensions=["tables"]), "html.parser")
    rows = soup.select("tbody tr")
    if len(rows) != len(studies):
        return False
    # Only carry figures from claims attributed to this row's citations.
    claims = []
    start = 0
    for match in re.finditer(r"(?:\[\d+\][ \t]*)+", prior):
        text = prior[start:match.start()].rsplit("\n", 1)[-1]
        claims.append((set(CITE.findall(match.group())), set(NUMBER.findall(text))))
        start = match.end()
    remaining = dict(studies)
    for row in rows:
        cells = [cell.get_text(strip=True) for cell in row.find_all("td")]
        study = remaining.pop(cells[0], None) if cells else None
        if not study:
            return False
        values = " ".join(cells[1:])
        cited = set(CITE.findall(values))
        allowed = set(study["ids"]).intersection(chunks)
        if not cited <= allowed or (allowed and not cited):
            return False
        numbers = set(NUMBER.findall(CITE.sub("", values)))
        if study["ambiguous"] or not allowed:
            if numbers or "unavailable" not in values.lower():
                return False
        supported = {n for refs, figures in claims if cited.intersection(refs) for n in figures}
        if not numbers <= supported:
            return False
    return True
