"""Keep the requested author/year groups tied to their original chunk numbers."""

import re

from bs4 import BeautifulSoup

from just_os.reference_lookup import comparison_groups
from just_os.references import _doi, paper_key, plain_metadata
from just_os.sanitize import render_markdown


def study_sources(question, rewrite, papers, nodes):
    """Use the final context order, after ranking, backfill and any glossary inserts."""
    groups = comparison_groups(question, papers)
    if not groups and rewrite != question:
        groups = comparison_groups(rewrite, papers)
    studies = {}
    for label, candidates in groups.items():
        titles = {paper_key({"title": p.title}) for p in candidates if p.title} - {""}
        dois = {p.doi for p in candidates if p.doi}
        ids = []
        for i, node in enumerate(nodes):
            meta = plain_metadata(node.metadata)
            if _doi(meta) in dois or paper_key(meta) in titles:
                ids.append(str(i))
        studies[label] = {"ids": ids, "ambiguous": len(candidates) > 1}
        projects = [p.short_title for p in candidates if p.short_title and p.short_title[-1].isdigit()]
        if projects:
            studies[label]["projects"] = projects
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
                     "For an ambiguous match or no citation, mark missing values as — or 'Unavailable' without figures.")
    for label, study in studies.items():
        cites = " ".join(f"[{i}]" for i in study["ids"] if chunks is None or i in chunks)
        status = " (ambiguous)" if study["ambiguous"] else ""
        lines.append(f"{label}{status}: {cites or 'no matching passage'}")
    return "\n".join(lines)


TABLE_REQUEST = re.compile(
    r"(?:^|\b(?:a|as|in|into|make|create)\s+)(?:(?:simple|short|markdown|comparison|summary|results)\s+)*table\b"
    r"|\b(?:tabulate|tabelle|tabla|tableau|tabel|row per (?:study|project|paper))\b", re.I,
)
CITE = re.compile(r"\[(\d+)\](?!\()")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*%?")


def _label(text):
    text = re.sub(r"\s*\(ambiguous\)", "", CITE.sub("", text), flags=re.I)
    return " ".join(text.casefold().replace("et al.", "et al").split())


def _figures(text):
    return set(NUMBER.findall(re.sub(r"\s*(?:percent\b|%)", "%", CITE.sub("", text), flags=re.I)))


def _claims(prior):
    """A citation may introduce a result, close a bullet block, or sit anywhere in a table row."""
    pending = []
    for line in prior.splitlines():
        if not line.strip():
            pending.clear()
            continue
        markers = list(re.finditer(r"(?:\[\d+\][ \t]*)+", line))
        if not markers:
            pending.append(line)
            continue
        start = 0
        for i, marker in enumerate(markers):
            end = len(line) if i == len(markers) - 1 else marker.start()
            text = " ".join(pending + [line[start:end]])
            yield set(CITE.findall(marker.group())), _figures(text)
            pending.clear()
            start = marker.end()


def faithful_table(markdown, prior, studies, chunks):
    """Check original chunk numbers before display renumbering can hide a swapped citation."""
    soup = BeautifulSoup(render_markdown(markdown, extensions=["tables"]), "html.parser")
    rows = soup.select("tbody tr")
    if len(rows) != len(studies):
        return False
    claims = list(_claims(prior))
    remaining = {_label(label): study for label, study in studies.items()}
    for row in rows:
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
        label = _label(cells[0]) if cells else ""
        study = remaining.pop(label, None)
        if not study:
            return False
        values = " ".join(cells[1:])
        cited = set(CITE.findall(" ".join(cells)))
        allowed = set(study["ids"]).intersection(chunks)
        if not cited <= allowed or (allowed and not cited):
            return False
        if study["ambiguous"] or not allowed:
            for project in study.get("projects", []):
                values = re.sub(r"\b" + re.escape(project) + r"\b", "", values, flags=re.I)
            if _figures(values) - _figures(label) or not re.search(r"\bunavailable\b|—", values, re.I):
                return False
        else:
            supported = {n for refs, figures in claims if cited.intersection(refs) for n in figures}
            supported.update(n[:-1] for n in list(supported) if n.endswith("%"))
            if not _figures(values) <= supported:
                return False
    return True
