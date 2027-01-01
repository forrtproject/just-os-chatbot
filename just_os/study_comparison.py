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
            node = getattr(nodes[i], "node", nodes[i])
            if (doi in dois or (not doi or not dois) and fallback
                    or getattr(node, "ref_doc_id", None) in keys):
                ids.append(str(i))
        projects = [p.title.partition(":")[0].strip() if p.short_title else p.title for p in candidates if p.title]
        studies[label] = dict(ids=ids, keys=keys, projects=projects, ambiguous=len(candidates) > 1)
    return studies


def study_instructions(studies, chunks=None):
    lines = [
        "Keep each requested study with its label, year and own cited passages. "
        "Check the title and passage. If ambiguous or unsupported, ask for the title or mark the "
        "result unavailable. Never substitute another project or year."
    ]
    if chunks is None:
        lines.append("Give each study its own line.")
    else:
        lines.append("Preserve uncertainty and copy the original citation tokens exactly. Copy measurements "
                     "with their signs, units and meanings. In tables use one row per study, with name and "
                     "year together or in separate columns. For missing evidence write Unavailable or —.")
    for label, study in studies.items():
        if chunks is None:
            cites = " ".join(f"[{i}]" for i in study["ids"])
        else:
            ids = [i for i in study["ids"] if i in chunks]
            cites = "source IDs " + ", ".join(ids) if ids else ""
        status = " (ambiguous)" if study["ambiguous"] else " (unavailable)" if study.get("uncertain") else ""
        lines.append(f"{label}{status}: {cites or 'no matching passage'}")
    return "\n".join(lines)


CITE = re.compile(r"\[(\d+)\](?!\()")
CITE_GROUP = re.compile(rf"(?:{CITE.pattern}[ \t]*)+")
CAPTION_LABEL = re.compile(
    r"^\s*(?:#{1,6}\s+)?[*_]*(?:table|figure|section|appendix)\s+\d+[*_]*(?:[.:][*_]*(?=\s|$)|$)",
    re.I,
)
NUMBER = re.compile(r"[+−-]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+-]?\d+)?")
MISSING = re.compile(r"(?<!\S)[-—–](?=\s*(?:$|[.,;!?]))|\b(?:unavailable|unknown|unclear|ambiguous|missing|uncertain|n/?a|not (?:reported|available)|no (?:data|rate|result)|nicht verfügbar|unklar)\b", re.I)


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
    "mean": "mean average m",
    "sd": "sd",
    "baseline": "baseline pre",
    "followup": "followup post",
    "control": "control",
    "treatment": "treatment intervention",
    "median": "median",
}
MEASURE = {word: name for name, words in MEASURES.items() for word in words.split()}
UNITS = set("ms s sec min h hr days months years hours minutes seconds kg g mg μg µg km m cm mm ml l hz bpm points pp".split())
UNIT_ALIASES = {"seconds": "s", "sec": "s", "minutes": "min", "hours": "h", "hr": "h", "percent": "%"}


def _unit(word):
    if word == "M":  # APA abbreviation for mean, distinct from lowercase m
        return ""
    word = word.casefold()
    word = UNIT_ALIASES.get(word, word)
    return word if word == "%" or all(part in UNITS for part in word.split("/")) else ""


def _measure(text):
    return next((MEASURE[w] for w in reversed(re.findall(r"\w+", text)) if w in MEASURE), "")


def _measurements(text, header=""):
    text = CITE.sub("", text).casefold().replace("−", "-")
    text = re.sub(r"(?<=\d)[-–](?=\d)", " to ", text)
    header = re.sub(r"\bpercent(?:age)?\b(?!\s+points)", "%", header, flags=re.I)
    # Only an explicit unit annotation or a standalone unit is a scale. A letter
    # in "Cohen's d", "M (ms)" or "Mean/SD" is not a physical unit.
    units = re.findall(r"[\[(]([^)\]]+)[)\]]", header)
    header_unit = _unit(units[-1] if units else header.strip()) or ("%" if "%" in header else "")
    measures = [MEASURE[w] for w in re.findall(r"\w+", header.casefold()) if w in MEASURE]
    text = re.sub(r"\bpercent(?:age)?\b(?!\s+points)", "%", text)
    matches = list(NUMBER.finditer(text))
    for i, match in enumerate(matches):
        before = text[matches[i - 1].end() if i else 0:match.start()]
        after = text[match.end():matches[i + 1].start() if i + 1 < len(matches) else None]
        suffix = re.match(r"\s*(%|[a-zµμ]+(?:/[a-zµμ]+)?)", after)
        word = suffix[1] if suffix else ""
        unit = _unit(word)
        if header_unit and unit and header_unit != unit:
            unit = "conflict"
        context = re.split(r"[,;.(]|\band\b", before)[-1]
        role = measures[i] if len(measures) == len(matches) else measures[0] if len(measures) == 1 else ""
        measure = (MEASURE.get(word) if not unit else "") or role or _measure(context)
        if not unit and not header_unit and measure == "rate" and re.match(
                r"(?:\s+\w+){1,3}\s+(?:studies|experiments|trials)\b", after):
            measure = "studies"  # e.g. "replicated 21 social science experiments"
        if (unit or header_unit) == "%" and measure in {"studies", "sample"}:
            measure = ""
        value = match.group()
        # A lone comma followed by three digits could be a thousands separator.
        # Never infer a locale for grouped numbers or rewrite the displayed text.
        if re.fullmatch(r"[+-]?\d*,(?!\d{3}$)\d+", value):
            value = value.replace(",", ".")
        yield Measurement(value, unit or header_unit, measure)


def normalized_label(text):
    text = re.sub(r"\((?:ambiguous|unavailable)\)|\bet al\.?|[(),]", " ", CITE.sub("", text), flags=re.I)
    return " ".join(text.casefold().split())


def _identity(label, study, *, any_year=False):
    """Match a saved alias. Capture explicit dates separately when checking for substitutions."""
    date = re.search(r" \((\d{4})\)$", label)
    year = date[1] if date else ""
    names = list(study.get("projects", [])) + [label[:date.start()] if date else label]
    aliases = "|".join(re.escape(re.sub(r" et al\.?$", "", n, flags=re.I)) for n in names if n)
    # An undated name is an alias, but a different explicit year
    # identifies a different study, even for the same author.
    guard = rf"(?!(?:\s+et al\.?)?,?\s+\(?(?!{year}\b){YEAR.pattern})" if year and not any_year else ""
    suffix = rf"(?:,?\s+\(?{year}\)?)?" if year else ""
    if any_year:
        suffix = rf",?\s+\(?{YEAR.pattern}\)?"
    return re.compile(rf"(?<!\w)(?:{aliases}){guard}(?:\s+et al\.?)?{suffix}(?!\w)", re.I)


def _strip_names(text, studies):
    for label, study in studies.items():
        text = _identity(label, study).sub("", text)
        for project in study.get("caveat_projects", ()):
            text = re.sub(rf"\b{re.escape(project)}\b(?!\s*%|[.,]\d)", "", text, flags=re.I)
    return text


def selected_studies(instruction, studies):
    """Narrow an edit only when the user explicitly singles out a saved identity."""
    if not studies:
        return studies
    for cue in re.finditer(r"\b(?:only|just)\s+(?:(?:the\s+)?(?:results?|findings?|rows?)\s+(?:for|of|from)\s+)?",
                           instruction, re.I):
        clause = re.split(r"[;!?]|\b(?:not|except|excluding|instead of|rather than)\b", instruction[cue.end():], maxsplit=1, flags=re.I)[0]
        if any(_identity(k, v).match(clause) for k, v in studies.items()):
            return {k: v for k, v in studies.items() if _identity(k, v).search(clause)}
    return studies


def _claim_lines(prior, studies):
    def needs_source(claim, trailing):
        # A general introduction or an already cited result should leave
        # a leading reference on the next sentence.
        if CITE.search(claim):
            return False
        if NUMBER.search(_strip_names(claim, studies)):
            return True
        named = [v for k, v in studies.items() if _identity(k, v).search(claim)]
        return len(named) == 1 and set(CITE.findall(trailing.group())).issubset(named[0]["ids"])

    lines = prior.splitlines()
    for i, line in enumerate(lines):
        line = re.sub(r"^\s*(?:#+\s*)?\d+[.)]\s+", "", line)
        # Caption numbers are structural, like ordered list markers.
        # Exclude them from both citation placement and the tally of results.
        line = CAPTION_LABEL.sub("", line.rstrip())
        start = 0
        for boundary in re.finditer(r"(?<!\bal)[.!?;](?=\s|\[)[ \t]*", line):
            stop = boundary.end()
            if not CITE.search(line, stop):
                continue
            # "A. [0] B. [1]" closes A with [0]. In "[0] A. [1] B."
            # A already has a source, so [1] introduces B.
            trailing = CITE_GROUP.match(line, stop)
            if trailing and needs_source(line[start:stop], trailing):
                stop = trailing.end()
            if stop < len(line):
                yield line[start:stop]
                start = stop
        # A soft wrap can precede the citation. Move only the group,
        # leaving the rest of the next line (and paragraph breaks) intact.
        last = line[start:]
        if i + 1 < len(lines):
            following = lines[i + 1].lstrip()
            trailing = CITE_GROUP.match(following)
            if trailing and needs_source(last, trailing):
                last += " " + trailing.group()
                lines[i + 1] = following[trailing.end():]
        yield last


# A comparison can start a new clause immediately after a citation
# ("A [0], whereas 35% improved in B [1]") or introduce the next label
# ("A [0] found 14%, whereas B [1] ..."). Its position matters.
OPPOSITION = r"\b(?:but|while|whereas|versus|vs|unlike|compared (?:with|to)|in contrast to)\b\.?"
CONTRAST = rf"(?:\band\b|{OPPOSITION})"
CLAUSE_BREAK = re.compile(rf",\s+{CONTRAST}|[—–]\s+", re.I)
# A new subject or contrast needs its own source. A conjunction can
# also join measures or predicates ("100 studies and found 36%").
NEW_CLAUSE = re.compile(rf"{CLAUSE_BREAK.pattern}|{OPPOSITION}|\band\s+(?=an?\b|another\b|the\b|\d)", re.I)
SENTENCE_BREAK = re.compile(r"(?<!\bal)[.!?;]\s+")


def _claim_boundary(between, next_refs, studies):
    """Split the interval in A [0] ... B [1]. None means the owner is unclear.

    Use only the interval. A count or caveat before [0] can introduce
    the same study's rate, and an outcome after [1] can do the same.
    """
    # The next study name stays with its citation. The result can come
    # before that name ("35% in B [1]") or after it ("B [1] found 35%").
    name = min((m.start() for k, v in studies.items()
                if next_refs.intersection(v["ids"]) and (m := _identity(k, v).search(between))),
               default=len(between))
    middle = between[:name]
    if not (NUMBER.search(middle) or MISSING.search(middle)):
        return name

    # An introductory number belongs to its own clause, even when
    # set off by another comma ("... whereas in 21 studies, B [1] ...").
    # A terminal separator alone is weaker evidence than that clause.
    breaks = [m for m in CLAUSE_BREAK.finditer(middle) if middle[m.end():].strip()]
    if breaks:
        return breaks[0].start() if len(breaks) == 1 else None
    if re.match(rf"[\s,—–]*{CONTRAST}|\s*,\s*with\b", middle, re.I):
        return 0
    if re.search(rf"(?:[,—–]|{CONTRAST})\s*$", middle, re.I):
        if any(NUMBER.search(middle[m.end():]) for m in re.finditer(CONTRAST, middle, re.I)):
            return None
        return name
    # Parallel trailing attributions, e.g. "14% in A [0], 35% in B [1]".
    if name < len(between) and re.fullmatch(
            rf"\s*,\s*{NUMBER.pattern}\s*%?\s+(?:in|for|from|by)\s+", middle, re.I):
        return 0
    return None


def _continues_claim(left, right, refs, studies):
    """A citation beside a study label can join a sample size and its outcome."""
    if not right or re.match(rf"[.;!?]|[\s,—–]*{CONTRAST}", right, re.I):
        return False
    if right.lstrip().startswith("(") or not NUMBER.search(_strip_names(left, studies)):
        return True
    left = left.rstrip(" *_")
    for label, study in studies.items():
        if refs.intersection(study["ids"]):
            name = _identity(label, study)
            if name.match(right.lstrip(" *_")) or any(m.end() == len(left) for m in name.finditer(left)):
                return True
    return False


def _measurement_fragment(text):
    """A compact list item like '21 studies' or 'about 36% replicated'."""
    match = re.fullmatch(rf"(?:about\s+)?{NUMBER.pattern}\s*(%?)\s*(\w*)[.!]?", text.strip(), re.I)
    return match and (match[2].lower() in MEASURE or (match[1] and not match[2]))


def _extra_result(body):
    # Apply the same ownership check to both leading and trailing
    # citations. A second comparison needs a local source of its own.
    for boundary in NEW_CLAUSE.finditer(body):
        right = body[boundary.end():]
        if not body[:boundary.start()].strip(" ,:—–*_") or not NUMBER.search(right):
            continue
        if boundary.group().strip().lower() == "and" and _measurement_fragment(right):
            continue
        return True
    return False


def _claim_tail(tail):
    """Limit a leading reference to its own clause, even without a second citation."""
    parts = SENTENCE_BREAK.split(tail)
    # A colon can introduce a compact list of measurements, e.g.
    # "[0]: 100 studies. About 36% replicated." Stop before a new subject.
    if tail.lstrip(" *_").startswith(":"):
        for i, part in enumerate(parts[1:], 1):
            if not _measurement_fragment(part):
                return " ".join(parts[:i])
        return " ".join(parts)
    return parts[0]


def _claims(prior, studies):
    """Keep claim text together with its own citation, before display renumbering."""
    pending = []
    heading = set()
    for line in _claim_lines(prior, studies):
        if not line.strip():
            pending.clear()
            heading = set()
            continue
        markers = list(CITE_GROUP.finditer(line))
        if not markers:
            named = [k for k, v in studies.items() if _identity(k, v).search(line)]
            item = re.match(r"\s*[-*+]\s", line)
            if heading and (named or item) and all(heading.intersection(studies[k]["ids"]) for k in named):
                yield heading, _claim_tail(line)
            else:
                heading = set()
                # Only carry a number forward as part of a headed list.
                # A separate uncited result must not acquire the next source.
                bullet = item and any(_identity(k, v).search(" ".join(pending)) for k, v in studies.items())
                if NUMBER.search(_strip_names(line, studies)) and not bullet:
                    yield set(), line
                    return
                if len(named) < 2 and not MISSING.search(line):
                    pending.append(line)
            continue
        refs = [set(CITE.findall(marker.group())) for marker in markers]
        # Start with end citations. Each interval between citations belongs
        # to the closing citation unless the previous one introduces it.
        parts = [line[markers[i - 1].end() if i else 0:marker.start()] for i, marker in enumerate(markers)]
        tail = line[markers[-1].end():]
        heading = set()
        if (len(markers) == 1 and not tail.strip(": *_") and YEAR.search(parts[0])
                and not re.search(r"\w", _strip_names(parts[0], studies))):
            heading = refs[0]

        for i in range(len(markers) - 1):
            between = parts[i + 1]
            boundary = _claim_boundary(between, refs[i + 1], studies)
            if boundary is None:
                yield set(), between  # An unowned measurement requires a retry.
                return
            parts[i] += " " + between[:boundary]
            parts[i + 1] = between[boundary:]

        # Any unassigned figures fail the final count check.
        if _continues_claim(parts[-1], tail, refs[-1], studies):
            parts[-1] += " " + _claim_tail(tail)
        for citations, text in zip(refs, parts):
            yield citations, " ".join(pending + [text])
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
        cells = [normalized_label(cell) for cell in row]
        identities = [(i, labels[cell]) for i, cell in enumerate(cells) if cell in labels]
        if not identities:
            # Pair two whole cells, never a year embedded in a result or in a different row.
            pairs = [(i, j, labels[f"{name} {date}"]) for j, date in enumerate(cells) if YEAR.fullmatch(date)
                     for i, name in enumerate(cells) if i != j and f"{name} {date}" in labels]
            if len(pairs) == 1:
                i, j, label = pairs[0]
                identities = [(i, label), (j, label)]
        if len({label for _, label in identities}) != 1:
            raise ValueError("No unique study for this row")
        for i, label in sorted(identities, reverse=True):
            fields.pop(i)
        fields = [(key, cell) for key, cell in fields
                  if not (key.casefold() in {"year", "jahr"} and label.endswith(f"({normalized_label(cell)})"))]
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


# After removing the requested names and years, a remaining author/date
# can signal a substitution in either prose or a table. Exclude date ranges
# and counts such as "Among 2020 participants".
ATTRIBUTION_YEAR = re.compile(
    r"(?:\(|\b[A-Z][\w-]+(?: et al\.?)?,?\s+)" + YEAR.pattern
    + r"(?!\s*[-–—]\s*\d{2,4}\b|\s+(?:participants|people|subjects|studies|trials|experiments)\b)"
)


def _check_record(label, refs, fields, studies, chunks, initial):
    study = studies[label]
    allowed = set(study["ids"]).intersection(chunks)
    if not refs <= allowed or (allowed and not refs):
        return False
    text = " ".join(cell for _, cell in fields)
    if ATTRIBUTION_YEAR.search(_strip_names(text, {label: study})):
        return False
    if any(_identity(other, item).search(text) and not _identity(label, study).search(text)
           for other, item in studies.items() if other != label):
        return False
    values = [v for header, cell in fields for v in _measurements(_strip_names(cell, {label: study}), header)]
    if study["ambiguous"] or study.get("uncertain") or not allowed:
        if initial:
            study["uncertain"] = True
        return not values and any(MISSING.search(CITE.sub("", cell)) for _, cell in fields)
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
        if not refs or not refs.issubset(chunks):
            return False
        owners = {label for label, study in studies.items() if refs.intersection(study["ids"])}
        named = {label for label, study in studies.items() if _identity(label, study).search(claim)}
        if not named <= owners:
            return False
        for label in owners:
            if YEAR.search(label) and any(not label.endswith(f"({year})")
                                          for year in _identity(label, studies[label], any_year=True).findall(claim)):
                return False
        if owners and not refs <= {i for label in owners for i in studies[label]["ids"] if i in chunks}:
            return False
        body = _strip_names(claim, studies)
        if ATTRIBUTION_YEAR.search(body):
            return False  # an unknown author or the wrong year
        values = list(_measurements(body))
        if len(owners) != 1:
            if values:
                return False
            seen.update(owners)
            continue
        label = next(iter(owners))
        study = studies[label]
        if initial and MISSING.search(claim):
            # Remember the exact absent title so edits can repeat the
            # caveat without treating its identifier as a result.
            projects = re.findall(r"\b(?:[A-Z][\w-]+\s+){2,6}\d{1,3}\b(?!\s*%|[.,]\d)", body)
            if projects:
                study.setdefault("caveat_projects", []).extend(projects)
                body = _strip_names(body, {label: study})
                values = list(_measurements(body))
        if values and _extra_result(body):
            return False
        assigned.update(v.value for v in values)
        if values and (study["ambiguous"] or (not initial and study.get("uncertain"))):
            return False
        if values and not initial and not named and label not in seen:
            return False  # a bare or renamed numeric assertion has no verifiable identity
        seen.add(label)
        if named and (study["ambiguous"] or not initial and study.get("uncertain")) and not MISSING.search(claim):
            return False
        if initial:
            study["claims"].append(dict(refs=sorted(refs), facts=values))
            if values:
                study["uncertain"] = False
            elif MISSING.search(claim) and not any(_facts(study, set(chunks))):
                study["uncertain"] = True
        elif not _supported(values, study, refs):
            return False
    plain = _strip_names(" ".join(_claim_lines(text, studies)), studies)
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
        if any(_identity(label, study).search(part) and MISSING.search(part)
               and not NUMBER.search(_strip_names(CITE.sub("", part), studies))
               for part in re.split(r"(?<!\bal)[.!?;]\s+|\n", prose)):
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
