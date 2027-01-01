"""Study identity and cited measurements carried by the paper citation snapshot."""

import re
from collections import Counter
from typing import NamedTuple

from bs4 import BeautifulSoup

from just_os.reference_lookup import YEAR, comparison_groups, paper_from_metadata
from just_os.references import _doi, normalize_doi, paper_key, plain_metadata
from just_os.sanitize import render_markdown


def study_sources(question, rewrite, papers, nodes, clarified=None, years=None):
    """Match against the final passage order, including when lookup is disabled."""
    metadata = [plain_metadata(node.metadata) for node in nodes]
    if not papers:
        papers = [paper_from_metadata(str(i), meta, years or {}) for i, meta in enumerate(metadata)]
    groups = clarified or comparison_groups(question, papers)
    if not groups and rewrite != question:
        groups = comparison_groups(rewrite, papers)
    if not groups:
        return {}
    title_ids = {}
    for p in papers:
        if p.work_doi or p.doi:
            title_ids.setdefault(paper_key({"title": p.title}), set()).add(p.work_doi or p.doi)
    studies = {}
    for label, candidates in groups.items():
        titles = {paper_key({"title": p.title}) for p in candidates if p.title} - {""}
        dois = {p.work_doi or p.doi for p in candidates if p.work_doi or p.doi}
        keys = [p.key for p in candidates]
        ids = []
        for i, meta in enumerate(metadata):
            doi = normalize_doi(meta.get("work_doi")) or _doi(meta)
            title = paper_key({"title": meta.get("title")})
            fallback = title in titles and len(title_ids.get(title, ())) <= 1
            if (doi in dois or (not doi or not dois) and fallback
                    or getattr(nodes[i], "ref_doc_id", None) in keys):
                ids.append(str(i))
        projects = [p.title.partition(":")[0].strip() for p in candidates if p.title]
        studies[label] = dict(ids=ids, keys=keys, projects=projects, ambiguous=len(candidates) > 1)
    return studies


def study_instructions(studies, chunks=None):
    lines = [
        "Keep each requested study with its label, year and own cited passages. "
        "Check the title and passage. If ambiguous or unsupported, ask for the title or mark the "
        "result unavailable. Never substitute another project or year. Give each study its own line."
    ]
    if chunks is not None:
        lines.append("Preserve uncertainty and the original [n] citations. Copy measurements with their "
                     "signs, units and meanings. In a table use one row per study, with the exact label "
                     "in its own cell. For missing evidence write Unavailable or —.")
    for label, study in studies.items():
        cites = " ".join(f"[{i}]" for i in study["ids"] if chunks is None or i in chunks)
        status = " (ambiguous)" if study["ambiguous"] else " (unavailable)" if study.get("uncertain") else ""
        lines.append(f"{label}{status}: {cites or 'no matching passage'}")
    return "\n".join(lines)


CITE = re.compile(r"\[(\d+)\](?!\()")
NUMBER = re.compile(r"[+−-]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+-]?\d+)?")
MISSING = re.compile(r"—|\b(?:unavailable|unknown|unclear|ambiguous|missing|uncertain|n/?a|not (?:reported|available)|no (?:data|rate|result))\b", re.I)


class Measurement(NamedTuple):
    value: str
    unit: str
    measure: str


# Keep counts, statistical measures and physical units distinct. A header can carry
# the unit for a whole column, just as a suffix can carry it for one value.
MEASURES = {
    "studies": "studies study experiments trials",
    "sample": "participants people subjects respondents patients sample n",
    "change": "change difference delta",
    "rate": "rate replicated",
    "mean": "mean average",
    "sd": "sd",
    "baseline": "baseline pre",
    "followup": "followup post",
    "control": "control",
    "treatment": "treatment intervention",
    "median": "median",
}
MEASURE = {word: name for name, words in MEASURES.items() for word in words.split()}
UNITS = set("ms s sec min h hr days months years hours minutes seconds kg g mg μg µg km m cm mm ml l hz bpm points pp".split())


def _measure(text):
    return next((MEASURE[w] for w in reversed(re.findall(r"\w+", text)) if w in MEASURE), "")


def _measurements(text, header=""):
    text = CITE.sub("", text).casefold().replace("−", "-")
    header = header.casefold()
    text = re.sub(r"\bpercent(?:age)?\b(?!\s+points)", "%", text)
    matches = list(NUMBER.finditer(text))
    for i, match in enumerate(matches):
        before = text[matches[i - 1].end() if i else 0:match.start()]
        after = text[match.end():matches[i + 1].start() if i + 1 < len(matches) else None]
        suffix = re.match(r"\s*(%|[a-zµμ]+(?:/[a-zµμ]+)?)", after)
        word = suffix[1] if suffix else ""
        unit = word if word == "%" or word in UNITS or "/" in word else ""
        header_unit = next((w for w in re.findall(r"%|[\wµμ]+(?:/[\wµμ]+)?", header)
                            if w == "%" or w in UNITS or "/" in w), "")
        if header_unit and unit and header_unit != unit:
            unit = "conflict"
        context = re.split(r"[,;.(]|\band\b", before)[-1]
        measure = MEASURE.get(word) or _measure(header) or _measure(context)
        if (unit or header_unit) == "%" and measure in {"studies", "sample"}:
            measure = ""
        yield Measurement(match.group(), unit or header_unit, measure)


def normalized_label(text):
    text = re.sub(r"\(ambiguous\)|\bet al\.?|[(),]", " ", CITE.sub("", text), flags=re.I)
    return " ".join(text.casefold().split())


def _identity(label, study):
    """Recognize only the saved study and its own date, never an arbitrary year."""
    date = re.search(r" \((\d{4})\)$", label)
    year = date[1] if date else ""
    names = list(study.get("projects", [])) + [label[:date.start()] if date else label]
    aliases = "|".join(re.escape(re.sub(r" et al\.?$", "", n, flags=re.I)) for n in names if n)
    suffix = rf"(?:,?\s+\(?{year}\)?)?" if year else ""
    return re.compile(rf"(?<!\w)(?:{aliases})(?:\s+et al\.?)?{suffix}(?!\w)", re.I)


def _strip_names(text, studies):
    for label, study in studies.items():
        text = _identity(label, study).sub("", text)
    return text


def selected_studies(instruction, studies):
    """Narrow an edit only when the user explicitly singles out a saved identity."""
    if not studies or not re.search(r"\b(?:only|just)\b", instruction, re.I):
        return studies
    subset = {k: v for k, v in studies.items() if _identity(k, v).search(instruction)}
    return subset or studies


def _claim_lines(prior):
    for line in prior.splitlines():
        line = re.sub(r"^\s*(?:#+\s*)?\d+[.)]\s+", "", line)
        start = 0
        for boundary in re.finditer(r"(?<!\bal)[.!?;]\s+", line):
            if CITE.search(line, start, boundary.start()) and CITE.search(line, boundary.end()):
                yield line[start:boundary.end()]
                start = boundary.end()
        yield line[start:]


def _claims(prior, studies):
    """Keep claim text together with its own citation, before display renumbering."""
    pending = []
    heading = set()
    for line in _claim_lines(prior):
        if not line.strip():
            pending.clear()
            heading = set()
            continue
        markers = list(re.finditer(r"(?:\[\d+\][ \t]*)+", line))
        if not markers:
            if heading and not YEAR.search(line):
                yield heading, line
            else:
                heading = set()
                pending.append(line)
            continue
        prefix = line[:markers[0].start()]
        suffix = line[markers[0].end():]
        introductory = not NUMBER.search(YEAR.sub("", _strip_names(prefix, studies)))
        leading = introductory and not re.match(r"[.;!?]|$", suffix)
        if len(markers) > 1 and not NUMBER.search(_strip_names(CITE.sub("", suffix), studies)):
            leading = False
        heading = set()
        if introductory and not suffix.strip(": ") and YEAR.search(prefix):
            heading = set(CITE.findall(markers[0].group()))
        for i, marker in enumerate(markers):
            if leading:
                end = markers[i + 1].start() if i + 1 < len(markers) else len(line)
                text = line[marker.end():end]
                text = re.split(r"[.!?;]\s+(?=[^.!?;]*" + YEAR.pattern + ")", text, 1)[0]
                if not i:
                    text = prefix + text
            else:
                text = line[markers[i - 1].end() if i else 0:marker.start()]
            yield set(CITE.findall(marker.group())), " ".join(pending + [text])
            pending.clear()


def _records(table, studies):
    """Read the rendered grid in either orientation. Locate identities independently of column order."""
    grid = [[cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])] for row in table.select("tr")]
    labels = {normalized_label(label): label for label in studies}
    if not grid or len(set(map(len, grid))) != 1:
        return
    if any(normalized_label(cell) in labels for cell in grid[0]):
        grid = list(zip(*grid))
    for row in grid[1:]:
        fields = list(zip(grid[0], row))
        identities = [(i, labels[normalized_label(cell)]) for i, cell in enumerate(row) if normalized_label(cell) in labels]
        if len({label for _, label in identities}) != 1:
            raise ValueError("No unique study for this row")
        for i, label in reversed(identities):
            fields.pop(i)
        yield label, set(CITE.findall(" ".join(row))), fields


def _facts(study, cited):
    for claim in study.get("claims", []):
        if cited.intersection(claim["refs"]):
            yield from (Measurement(*fact) for fact in claim["facts"])


def _supported(values, study, refs):
    available = Counter(_facts(study, refs))
    for value in values:
        options = [f for f in available if available[f] and f[:2] == value[:2]
                   and (not f.measure or not value.measure or f.measure == value.measure)]
        if not options:
            return False
        available[options[0]] -= 1
    return True


def _check_record(label, refs, fields, studies, chunks, initial):
    study = studies[label]
    allowed = set(study["ids"]).intersection(chunks)
    if not refs <= allowed or (allowed and not refs):
        return False
    text = " ".join(cell for _, cell in fields)
    if any(_identity(other, item).search(text) and not _identity(label, study).search(text)
           for other, item in studies.items() if other != label):
        return False
    values = [v for header, cell in fields for v in _measurements(_strip_names(cell, {label: study}), header)]
    if study["ambiguous"] or study.get("uncertain") or not allowed:
        return not values and bool(MISSING.search(text))
    if initial:
        study["claims"].append(dict(refs=sorted(refs), facts=values))
        study["uncertain"] = not values and bool(MISSING.search(text))
        return True
    for header, cell in fields:
        if local := set(CITE.findall(cell)):
            if not _supported(_measurements(_strip_names(cell, {label: study}), header), study, local):
                return False
    return _supported(values, study, refs)


def _check_prose(text, studies, chunks, initial, seen):
    assigned = Counter()
    for refs, claim in _claims(text, studies):
        owners = {label for label, study in studies.items() if refs.intersection(study["ids"])}
        named = {label for label, study in studies.items() if _identity(label, study).search(claim)}
        if named and not named.intersection(owners):
            return False
        body = _strip_names(claim, studies)
        if re.search(r"\(\d{4}\)", body):
            return False  # an unknown author or the wrong year
        values = list(_measurements(body))
        assigned.update(v.value for v in values)
        seen.update(owners)
        if len(owners) != 1:
            if values and (owners or not initial):
                return False
            continue
        label = next(iter(owners))
        study = studies[label]
        if values and (study["ambiguous"] or study.get("uncertain")):
            return False
        if values and not initial and not named and not claim.lstrip().startswith(("-", "*", "+")):
            return False  # a bare or renamed numeric assertion has no verifiable identity
        if not initial and named and (study["ambiguous"] or study.get("uncertain")) and not MISSING.search(claim):
            return False
        if initial:
            study["claims"].append(dict(refs=sorted(refs), facts=values))
            if MISSING.search(claim) and not values:
                study["uncertain"] = True
        elif not _supported(values, study, refs):
            return False
    if not initial:
        plain = _strip_names(" ".join(_claim_lines(text)), studies)
        expected = Counter(v.value for v in _measurements(plain))
        if expected - assigned:
            return False  # uncited figures, including a postscript to a table
    return True


def check_answer(markdown, studies, chunks, *, initial=False):
    """Capture original measurements once. Check every edit, regardless of request wording."""
    if initial:
        studies = {label: dict(study, claims=[], uncertain=False) for label, study in studies.items()}
    soup = BeautifulSoup(render_markdown(markdown, extensions=["tables"]), "html.parser")
    tables = soup.select("table")
    seen = set()
    for table in tables:
        try:
            records = list(_records(table, studies))
        except ValueError:
            return False
        if not records:
            return False
        for label, refs, fields in records:
            if label in seen or not _check_record(label, refs, fields, studies, chunks, initial):
                return False
            seen.add(label)
        table.decompose()
    if tables and seen != set(studies):
        return False
    prose = soup.get_text("\n") if tables else markdown
    if not _check_prose(prose, studies, chunks, initial, seen):
        return False
    for label in studies.keys() - seen:
        study = studies[label]
        if _identity(label, study).search(prose) and MISSING.search(prose):
            if initial:
                study["uncertain"] = True
            continue
        if initial:
            if study["ids"]:
                return False
            study["uncertain"] = True
        elif (not study.get("uncertain") and not study["ambiguous"]
              or NUMBER.search(_strip_names(CITE.sub("", prose), studies))):
            return False
    return studies
