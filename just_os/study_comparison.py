"""Study identity and cited measurements carried by the paper citation snapshot."""

import html
import re
from collections import Counter
from typing import NamedTuple

from bs4 import BeautifulSoup
from markdown.blockprocessors import ReferenceProcessor

from just_os import citations
from just_os.citation_code import render_answer
from just_os.reference_lookup import MONTHS, YEAR, comparison_groups, link_works, paper_from_metadata, same_work
from just_os.references import plain_metadata


def study_sources(question, rewrite, papers, nodes, clarified=None, years=None):
    """Match against the final passage order, including when lookup is disabled."""
    passages = []
    for i, node in enumerate(nodes):
        key = getattr(getattr(node, "node", node), "ref_doc_id", None) or str(i)
        passages.append(paper_from_metadata(key, plain_metadata(node.metadata), years or {}))
    passages = link_works(passages, papers or ())
    papers = papers or passages
    groups = clarified or comparison_groups(question, papers)
    if not groups and rewrite != question:
        groups = comparison_groups(rewrite, papers)
    if not groups:
        return {}
    studies = {}
    # Papers of a series share the words before the colon, which then name none of them.
    shared = Counter(p.short_title for candidates in groups.values() for p in candidates)
    for label, candidates in groups.items():
        keys = [key for p in candidates for key in p.records or (p.key,)]
        ids = [str(i) for i, passage in enumerate(passages) if any(same_work(passage, p) for p in candidates)]
        projects = [p.title.partition(":")[0].strip() if p.short_title and shared[p.short_title] == 1 else p.title
                    for p in candidates if p.title]
        studies[label] = dict(ids=ids, keys=keys, projects=projects, ambiguous=len(candidates) > 1)
    return studies


def study_instructions(studies, chunks=None):
    lines = [
        "Keep each requested study with its label, year and own cited passages. "
        "Check the title and passage. If ambiguous or unsupported, ask for the title or mark the "
        "result unavailable. Never substitute another project or year."
    ]
    if chunks is None:
        lines.append("Keep the requested format. Give each requested label its own line in prose or row in a table.")
    else:
        lines.append("Preserve uncertainty and copy the original citation tokens exactly. Copy measurements "
                     "with their signs, units and meanings. In tables use one row per study, with name and "
                     "year together or in separate columns. For missing evidence write Unavailable or —.")
    for label, study in studies.items():
        if chunks is None:
            cites = " ".join(f"[cite:{i}]" for i in study["ids"])
        else:
            ids = [i for i in study["ids"] if i in chunks]
            cites = "source IDs " + ", ".join(ids) if ids else ""
        status = " (ambiguous)" if study["ambiguous"] else " (unavailable)" if study.get("uncertain") else ""
        lines.append(f"{label}{status}: {cites or 'no matching passage'}")
    return "\n".join(lines)


def comparison_retry(studies):
    """Pair each requested label with its candidate titles and allowed passages."""
    lines = [
        "Rebuild the comparison from the passages. Keep the user's requested format. For a table, use one row "
        "per requested label with a citation in that row. Otherwise give each label its own line. Keep its exact "
        "label and year. Include only that work's findings, with units and its own citation "
        "tokens. Keep supported findings. Where the title is ambiguous or the result is unsupported, "
        "write Unavailable or — and ask for the title. Do not include other projects' results.",
    ]
    for label, study in studies.items():
        ids = " ".join(f"[cite:{i}]" for i in study["ids"])
        titles = " / ".join(study.get("projects", []))
        lines.append(f"- {label} | {titles or 'unidentified work'} | {ids or 'no passage'}")
    return "\n" + "\n".join(lines)


CITE = citations.TAG  # never an index in a formula or code, or a literal [n]
CITE_GROUP = re.compile(rf"(?:{CITE.pattern}[ \t]*)+")
CAPTION_LABEL = re.compile(
    r"^\s*(?:#{1,6}\s+)?[*_]*(?:table|figure|section|appendix)\s+\d+[*_]*(?:[.:][*_]*(?=\s|$)|(?=\s+\w)|$)",
    re.I,
)
NUMBER = re.compile(r"[+−-]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+-]?\d+)?")
# In a note without a corresponding column, only unambiguous measurement
# names narrow a caveat. Capitalization and noun endings alone are unsafe
# here ("DATA unavailable", "Information not provided").
WORD_GAP = r"[-‐‑–—\s]+"
METRIC_NOUN = re.compile(
    rf"\b(?:(effect{WORD_GAP}size|correlation|variance|(?:odds|risk|hazard){WORD_GAP}ratio|"
    rf"delay|p{WORD_GAP}value)s?|power|sensitivity|specificity|latency|RMSE|MAE|AUC|(?-i:OR)|NNT|BF|R²)\b", re.I,
)
MISSING = re.compile(
    r"(?<!\S)[-—–](?=\s*(?:$|[.,;!?]))|\b(?:unavailable|unknown|unclear|ambiguous|missing|uncertain|n/?a|"
    r"(?:not|never|\w+n['’]t)\s+(?:available|report(?:ed)?|provided?|disclosed?|stated?|"
    r"specif(?:y|ied)|given?|present(?:ed)?|suppl(?:y|ied))|no (?:data|rates?|results?|estimates?)|"
    rf"no (?:[\w‐‑–-]+\s+){{0,5}}(?:{METRIC_NOUN.pattern}|(?P<bare_p>p))\s+(?:(?:was|is|were|are)\s+)?"
    r"(?:reported|provided|disclosed|available)|"
    r"nicht verfügbar|unklar)\b", re.I,
)


class Measurement(NamedTuple):
    value: str
    unit: str
    measure: str

    def matches(self, other):
        if self[:2] != other[:2]:
            return False
        if self.measure and other.measure:
            return self.measure.removeprefix("label:") == other.measure.removeprefix("label:")
        # A free-text label might identify a different source. It must
        # remain explicit, even where a generic column omits the role.
        return not (self.measure or other.measure).startswith("label:")


# Keep counts, statistical measures and physical units distinct. A header can carry
# the unit for a whole column, just as a suffix can carry it for one value.
MEASURES = {
    "studies": "studies study experiments experiment trials replications studien",
    "sample": "participants people subjects respondents patients sample samples n teilnehmer teilnehmern teilnehmende",
    "change": "change difference delta änderung",
    "rate": "rate rates replicated replikationsrate replikationsraten",
    "mean": "mean average m",
    "sd": "sd",
    "baseline": "baseline pre",
    "followup": "followup post",
    "control": "control",
    "treatment": "treatment intervention",
    "median": "median",
}
MEASURE = {word: name for name, words in MEASURES.items() for word in words.split()}
SECONDARY = re.compile(r"\b(?:subgroup|secondary)\b", re.I)
PRECISION = re.compile(r"\b(?:(?P<interval>(?:confidence|credible|prediction) intervals?|CI)|"
                       r"(?P<error>standard errors?|SE))\b", re.I)
SUMMARY_LABEL = re.compile(
    r"\b(?:total|overall|results?|counts?|replication|success|percentage|findings?|following)\b", re.I,
)
GENERIC_COLUMN = re.compile(
    r"(?:(?:key|main|primary|overall|reported|principal|study)\s+)*"
    r"(?:(?P<result>results?|findings?|outcomes?|values?|measures?|metrics?|summary|evidence|"
    r"ergebnis(?:se)?|replication success|counts? and rates?)|notes?|details?|scope|status|sources?)", re.I,
)
SIGNIFICANCE = re.compile(r"\b(?:statistically\s+significant|statistical\s+significance)\b", re.I)
SIGNIFICANCE_OUTCOME = re.compile(
    r"\s*%\s*\)?\s*(?:of (?:the )?(?:replications|studies|experiments|trials|results)\s+)?"
    rf"(?:(?:were|was|had|showed|yielded|reached|achieved|attained)\s+)?{SIGNIFICANCE.pattern}", re.I,
)
APPROX = re.compile(r"(?:[~≈]|(?:about|roughly|approx(?:\.|imately)?)\s*)$", re.I)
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


def _number_text(text):
    text = CITE.sub("", text).replace("−", "-")
    return re.sub(r"(?<=\d)[-–](?=\d)", " to ", text)


def _metric(text):
    """Key a measurement independently of capitalization and an optional unit."""
    key = re.sub(r"\s*[\[(]([^)\]]+)[)\]]$", lambda m: "" if _unit(m[1]) else m[0], text)
    return " ".join(key.strip(" -–—\n").casefold().split())


def _metric_nouns(text, *, stored=False):
    """Identify the measure regardless of qualifiers or which side of 'unavailable' it occupies."""
    # Both prose and column labels are case-folded in the snapshot.
    # Only interpret bare p as a label, not a page or appendix reference.
    if stored:
        if re.search(r"\bp$", text):
            return {"p"}
        text = re.sub(r"\bor\b", "OR", text)
    text = re.sub(WORD_GAP, " ", text)
    return {"odds ratio" if m[0] == "OR" else (m[1] or m[0]).casefold().removesuffix(" value")
            for m in METRIC_NOUN.finditer(text)}


def _statistic(text):
    # Acronyms, derived nouns and explicit statistical descriptors can
    # name a statistic in a header, a compact label or ordinary prose.
    return (text.isupper() or bool(PRECISION.fullmatch(text)) or bool(_metric_nouns(text)) or
            bool(re.search(r"(?:ity|ion|ance|ence|ness|acy|estimate|power|size|ratio|score|value)$", text, re.I)))


def _specific_label(text):
    """Use the same definition for the original table, edits and missing cells."""
    key = _metric(text)
    if key in {"significant", "significance"} or SIGNIFICANCE.fullmatch(key):
        return "label:statistical significance"
    if key.startswith("statistically significant "):
        key = key.removeprefix("statistically significant ")
        if key in {"results", "replications", "studies", "effects", "findings"}:
            return "label:statistical significance"
    if not key or _unit(key) or GENERIC_COLUMN.fullmatch(key) or SUMMARY_LABEL.fullmatch(key):
        return ""
    # A modifier such as baseline must not swallow the actual statistic.
    if _metric_nouns(text):
        return "label:" + key
    if _measure(key) or (REPORT.search(key) and not _statistic(text)):
        return ""
    return "label:" + key


def _prose_metric(phrase):
    """Keep the noun phrase in 'reported an odds ratio of' and 'the effect size was'."""
    phrase = re.split(r"\b(?:a|an|the|its|their|that|with)\b|:", phrase, flags=re.I)[-1].strip()
    # A reporting verb can introduce a measure without an article. An
    # estimate at the end of the phrase is itself part of the measure.
    start = max((v.end() for v in REPORT.finditer(phrase) if v.end() < len(phrase)), default=0)
    phrase = phrase[start:].strip()
    if _statistic(phrase):
        return _specific_label(phrase).removeprefix("label:")
    return ""


def _measurements(text, header=""):
    text = _number_text(text)
    header = re.sub(r"\bpercent(?:age)?\b(?!\s+points)", "%", header, flags=re.I)
    # Only an explicit unit annotation or a standalone unit is a scale. A letter
    # in "Cohen's d", "M (ms)" or "Mean/SD" is not a physical unit.
    units = re.findall(r"[\[(]([^)\]]+)[)\]]", header)
    header_unit = _unit(units[-1] if units else header.strip()) or ("%" if "%" in header else "")
    measures = [MEASURE[w] for w in re.findall(r"\w+", header.casefold()) if w in MEASURE]
    text = re.sub(r"\bpercent(?:age)?\b(?!\s+points)", "%", text, flags=re.I)
    matches = list(NUMBER.finditer(text))
    header_label = _specific_label(header)
    if GENERIC_COLUMN.fullmatch(_metric(header)):
        measures = []
    for i, match in enumerate(matches):
        label = header_label
        before = text[matches[i - 1].end() if i else 0:match.start()]
        after = text[match.end():matches[i + 1].start() if i + 1 < len(matches) else None].casefold()
        suffix = re.match(r"\s*(%|[a-zµμ]+(?:/[a-zµμ]+)?)", after)
        word = suffix[1] if suffix else ""
        unit = _unit(word)
        if header_unit and unit and header_unit != unit:
            unit = "conflict"
        context = re.split(r"[,;.(]|\band\b", before, flags=re.I)[-1].replace("*", "").replace("_", "")
        # Keep unfamiliar named measures attached to their values. Even if
        # a label could be a name, an edit cannot turn it into a bare result.
        prefix = APPROX.sub("", context.rstrip()).rstrip()
        if prefix.endswith(":"):
            key = prefix[:-1].split(":")[-1].strip(" -–—\n")
            if not SUMMARY_LABEL.search(key):
                label = _specific_label(key) or label
        elif verb := re.search(r"\s+(?:of|was|is)$", prefix, re.I):
            label = _prose_metric(prefix[:verb.start()]) or label
        elif re.search(r"\bd\s*=$", prefix):
            label = "label:cohen's d"
        # Significance can be the outcome of a percentage or simply
        # modify a different statistic ("a significant correlation of ...").
        if SIGNIFICANCE_OUTCOME.match(after) or (
                (unit or header_unit) == "%" and not label and SIGNIFICANCE.search(prefix)):
            label = "label:statistical significance"
        role = measures[i] if len(measures) == len(matches) else measures[0] if len(measures) == 1 else ""
        measure = (MEASURE.get(word) if not unit else "") or role or _measure(context.casefold())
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
        yield Measurement(value, unit or header_unit, label or measure)


def normalized_label(text):
    text = re.sub(r"\((?:ambiguous|unavailable)\)|\bet al\.?|[(),]", " ", CITE.sub("", text), flags=re.I)
    return " ".join(text.casefold().split())


def _names(label, study):
    return [*study.get("projects", []), re.sub(r" \(\d{4}\)$", "", label), *study.get("mark", "")]


def _within(name, text):
    return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text))


def _mark_names(text, studies):
    """Put one sign in place of a name that contains a full stop or another study's name. Otherwise part of a
    title could end a sentence or stand for the other study."""
    owners = {}
    for label, study in studies.items():
        for name in _names(label, study):
            owners.setdefault(re.sub(r" et al\.?$", "", name.casefold()), set()).add(label)
    unclear = [name for name, labels in owners.items() if len(labels) == 1 and (
        re.search(r"[.!?;](?=\s|$)", name)
        or any(labels != owners[other] and (_within(name, other) or _within(other, name)) for other in owners))]
    if not unclear:
        return text, studies
    unused = (c for c in map(chr, range(0xF100, 0xF8FF)) if c not in text)
    marks = {label: next(unused) for label in studies}
    names = "|".join(map(re.escape, sorted(unclear, key=len, reverse=True)))
    text = re.sub(rf"(?<!\w)(?:{names})(?!\w)", lambda m: marks[next(iter(owners[m.group().casefold()]))], text, flags=re.I)
    return text, {label: dict(study, mark=marks[label]) for label, study in studies.items()}


def _identity(label, study, *, any_year=False):
    """Match a saved alias. Capture explicit dates separately when checking for substitutions."""
    date = re.search(r" \((\d{4})\)$", label)
    year = date[1] if date else ""
    names = _names(label, study)
    aliases = "|".join(re.escape(re.sub(r" et al\.?$", "", n, flags=re.I)) for n in sorted(names, key=len, reverse=True) if n)
    # An undated name is an alias, but a different explicit year
    # identifies a different study, even for the same author.
    qualifier = r"(?:\s+et al\.?)?(?:['’]s)?"
    guard = rf"(?!{qualifier},?\s+\(?(?!{year}\b){YEAR.pattern})" if year and not any_year else ""
    suffix = rf"(?:,?\s+\(?{year}\)?)?" if year else ""
    if any_year:
        suffix = rf",?\s+\(?{YEAR.pattern}\)?"
    return re.compile(rf"(?<!\w)(?:{aliases}){guard}{qualifier}{suffix}(?!\w)", re.I)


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
    instruction, marked = _mark_names(instruction, studies)
    for cue in re.finditer(r"\b(?:only|just)\s+(?:(?:the\s+)?(?:results?|findings?|rows?)\s+(?:for|of|from)\s+)?",
                           instruction, re.I):
        clause = re.split(r"[;!?]|\b(?:not|except|excluding|instead of|rather than)\b", instruction[cue.end():], maxsplit=1, flags=re.I)[0]
        if any(_identity(k, v).match(clause) for k, v in marked.items()):
            return {k: studies[k] for k, v in marked.items() if _identity(k, v).search(clause)}
    return studies


SAMPLE_NOUN = "|".join(word for word, role in MEASURE.items() if role == "sample" and word != "n")
COUNT_NOUN = SAMPLE_NOUN + "|studies|trials|experiments"
SAMPLE_SENTENCE = re.compile(
    rf"(?:(?:the|its) sample(?: size)? (?:was|included|comprised|consisted of)|n\s*=)\s*"
    rf"({NUMBER.pattern})(?:\s+(?:{SAMPLE_NOUN}))?[.!]?(?=\s|$)", re.I,
)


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
        line = re.sub(r"\bapprox\.(?=\s*\d)", "approximately", line, flags=re.I)
        line = re.sub(r"^\s*(?:#+\s*)?\d+[.)]\s+", "", line)
        # Caption numbers are structural, like ordered list markers.
        # Exclude them from both citation placement and the tally of results.
        line = CAPTION_LABEL.sub("", line.rstrip())
        start = 0
        for boundary in re.finditer(r"(?<!\b(?:al|vs))[.!?;](?=\s|\[|\ue002)[ \t]*", line):
            stop = boundary.end()
            if not CITE.search(line, stop):
                continue
            if CITE.search(line, start, stop) and SAMPLE_SENTENCE.match(line, stop):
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
OPPOSITION = (r"\b(?:but|while|whereas|although|yet|however|versus|vs|unlike|compared (?:with|to)|in contrast to"
              r"|während|tandis que|mientras que|enquanto|terwijl)\b\.?")
CONJUNCTION = r"\b(?:and|und|et|y|e|en)\b"
CONTRAST = rf"(?:{CONJUNCTION}|{OPPOSITION})"
CLAUSE_BREAK = re.compile(rf",\s+{CONTRAST}(?:,\s*)?|[—–]\s+", re.I)
# A new subject or contrast needs its own source. A conjunction can
# also join measures or predicates ("100 studies and found 36%").
NEW_CLAUSE = re.compile(rf"{CLAUSE_BREAK.pattern}|{OPPOSITION}|\band\s+(?=an?\b|another\b|the\b|\d)", re.I)
SENTENCE_BREAK = re.compile(r"(?<!\b(?:al|vs))[.!?;]\s+")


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
    if re.search(rf"(?:[,—–]|{CONTRAST},?)\s*$", middle, re.I):
        # A number set off by commas can introduce the second study
        # or finish the first. Neither citation clearly owns it.
        if middle.rstrip().endswith(",") and re.search(r",\s+[^,]*\d", middle):
            return None
        if any(NUMBER.search(middle[m.end():]) for m in re.finditer(rf"\band\b|{OPPOSITION}", middle, re.I)):
            return None
        return name
    # Parallel trailing attributions, e.g. "14% in A [0], 35% in B [1]".
    if name < len(between) and re.fullmatch(
            rf"\s*,\s*{NUMBER.pattern}\s*%?\s+(?:in|for|from|by)\s+", middle, re.I):
        return 0
    return None


def _ends_with_study(left, refs, studies):
    left = left.rstrip(" *_")
    return any(m.end() == len(left) for label, study in studies.items() if refs.intersection(study["ids"])
               for m in _identity(label, study).finditer(left))


def _continues_claim(left, right, refs, studies):
    """A citation beside a study label can join a sample size and its outcome."""
    if not right or re.match(rf"[.;!?]|[\s,—–]*{CONTRAST}", right, re.I):
        return False
    if right.lstrip().startswith("(") or not NUMBER.search(_strip_names(left, studies)):
        return True
    return _ends_with_study(left, refs, studies) or any(
        _identity(label, study).match(right.lstrip(" *_"))
        for label, study in studies.items() if refs.intersection(study["ids"])
    )


def _measurement_fragment(text):
    """A compact list item like '21 studies' or 'about 36% replicated'."""
    match = re.fullmatch(rf"(?:(?:about|approximately|roughly)\s+)?{NUMBER.pattern}\s*(%?)\s*(\w*)[.!]?", text.strip(), re.I)
    return match and (match[2].lower() in MEASURE or (match[1] and not match[2]))


# Check the subject of a reporting predicate, not the object of the
# study's methods. "Analysed 100 independent samples" keeps the original
# subject. "And Martinez reported ..." introduces a different one.
REPORT = re.compile(
    r"\b(?:(?:report|record|show|suggest|yield|reveal)(?:s|ed|ing)?|(?:observ|indicat|measur|estimat|describ)"
    r"(?:e|es|ed|ing)|found|finds?|saw|got|gave|gives?|ran|logged|trouv\w*|bericht\w*|observaron|"
    r"encontr\w*|fand\w*|vond\w*|obtained|achieved|documented|identified|noted|replicated|"
    r"montré|obtuvo|meldete)\b", re.I,
)
RELATIVE = r"\b(?:that|which|who|whom|whose|where|wherein|whereby|when)\b"
SUBJECT_BREAK = re.compile(rf"^|[,(;—]|\b(?:with|despite|by)\b|{RELATIVE}|{CONTRAST}", re.I)
REFERENCE = re.compile(
    r"\b(?:(?:cit|quot|referenc)(?:e|es|ed|ing)|(?:discuss(?:es|ed|ing)?|refers? to|referred to)"
    r"\s+(?:[\w-]+\s+){0,3}(?:review|paper|study|article|report|project|trial|experiment))\b", re.I,
)
# An attribution can also follow its measurement, with no reporting
# verb ("86% in an earlier study"). Require a source cue in that case.
OUTSIDE = re.compile(
    r"\b(?:another|other|earlier|prior|previous|separate|different|independent|external|unrelated|"
    r"subsequent|neighboring|neighbouring)\s+(?:[\w-]+\s+){0,2}"
    r"(?:stud(?:y|ies)|projects?|teams?|researchers?|investigators?|trials?|surveys?|registr(?:y|ies)|"
    r"analys[ei]s|samples?|labs?|experiments?|investigations?|reviews?|papers?|work|data|sources?)\b"
    r"|\b(?:elsewhere|others|früheren? Studie|autre étude|otro estudio)\b", re.I,
)


# A statistical object can precede or follow its quantity. Only treat an
# outside-source phrase as an attribution in a source position. For
# example "in an earlier paper" differs from "replicated earlier papers".
SOURCE_POSITION = re.compile(
    r"(?:^|[(,;—]|\b(?:in|from|by|per|according to|compared to|compared with|of|and|with|cites?|citing)\s+)"
    r"\s*(?:an? |the |einer )?$", re.I,
)
SAME_SUBJECT = re.compile(
    r"(?:then|a|ont|did|also|only|did not|they|it|we|(?:the |their |these |this |its )?"
    r"(?:authors?|researchers?|investigators?|(?:(?:research|study|author) )?team|study|results?|findings?|analysis))", re.I,
)
COUNTED_SUBJECT = re.compile(
    rf"(?:analysis of\s+)?{NUMBER.pattern}(?:\s+[\w-]+){{0,2}}\s+(?:{COUNT_NOUN})", re.I,
)
ROW_SUBJECT = re.compile(
    r"(?:the|this|their|its) (?:paper|article|experiment|trial|project|survey|review|meta-analysis)", re.I,
)


def _outside_source(text):
    # A numbered project or author list can introduce a value without
    # a verb, including after an already cited study or in a table cell.
    text = text.replace("*", "").replace("_", "")
    if re.search(r"\b(?:et al\.?|[^\W\d_][\w-]*\s+\d+|(?:study|trial|project|experiment)\s+[a-z])\s*:", text, re.I):
        return True
    # A surname followed by a percentage is ambiguous. Acronyms and
    # statistical nouns have the form of a measure instead.
    for match in re.finditer(r"\b([A-Z][\w-]+)\s*:[^:;]*?(?:%|percent\b)", text):
        word = match[1]
        if word.istitle() and _specific_label(word) and not _statistic(word) and word.lower() != "significant":
            return True
    if re.search(r"\b[A-Z][\w-]+['’]s\s+(?:study|trial|project|paper)\b", text):
        return True
    for mention in OUTSIDE.finditer(text):
        before = text[:mention.start()]
        after = text[mention.end():]
        if mention[0].lower().endswith(("sample", "samples")) and re.match(
                r"\s*(?:of\s+|\(\s*[nk]\s*=\s*)\d", after, re.I):
            continue
        if mention[0].lower() in {"elsewhere", "others"} or SOURCE_POSITION.search(before):
            return True
    for lead in re.finditer(r"\b(?:according to|(?:reported|found|observed|estimated|measured|stated) by)\s+", text, re.I):
        subject = re.split(r"[,;()]", text[lead.end():], maxsplit=1)[0]
        if "@" not in subject and re.search(r"\w", subject):
            return True
    # An attributed work is represented by @. A verb directly after a
    # conjunction shares that subject ("and then found a 37% rate").
    # Bound each potential subject by its nearest clause markers. A
    # conjunction in "Nature and Science and found" cannot reach through
    # the next one. A digit inside "Project 2" does not end the subject.
    text = re.sub(r",\s+(?:in|during|after|at)\s+[^,.;()\d]+,\s+", " ", text, flags=re.I)
    spans = list(SUBJECT_BREAK.finditer(text))
    for i, boundary in enumerate(spans):
        end = spans[i + 1].start() if i + 1 < len(spans) else len(text)
        clause = text[boundary.end():end]
        # A relative can share the preceding subject ("patients who
        # improved") or refer to a quoted work ("cites a trial which
        # found ..."). A citation before that work cannot own its result.
        if re.fullmatch(RELATIVE, boundary[0], re.I) and "@" not in clause and NUMBER.search(clause):
            antecedent = text[:boundary.start()].rstrip(" ,")
            if REFERENCE.search(re.split(r"[,;—]", antecedent)[-1]):
                return True
        verb = REPORT.search(clause)
        if not verb or not NUMBER.search(text, boundary.end() + verb.end()):
            continue
        subject = clause[:verb.start()].strip(" .!*_")
        if re.search(r"@\s+(?:[A-Z][\w-]+\s+)+\d{1,3}$", subject):
            return True  # a second, numbered project after the requested label
        if not subject or "@" in subject or not re.search(r"[^\W\d_]", subject):
            continue
        # A cell can refer to the study named in its row. Don't extend
        # that assumption to a second subject or a later attribution.
        if i == 0 and "@" not in text and ROW_SUBJECT.fullmatch(subject):
            continue
        if COUNTED_SUBJECT.fullmatch(subject):
            # "The study with 100 participants found ..." retains its
            # subject. Do not let "Martinez with 100 participants" do so.
            if boundary[0].lower() != "with":
                continue
            start = spans[i - 1].end() if i else 0
            owner = text[start:boundary.start()].strip(" .!*_@")
            if not owner or SAME_SUBJECT.fullmatch(owner):
                continue
        if SAME_SUBJECT.fullmatch(subject) or re.fullmatch(r"(?:the )?(?:" + SAMPLE_NOUN + ")", subject, re.I):
            continue
        # Adverbial modifiers share the subject. A bare -ly suffix alone
        # also matches surnames such as Kelly and cannot establish this.
        if re.fullmatch(r"[a-z]+(?:ful|ent|ant|al|ous|ive|ing)ly", subject, re.I):
            continue
        # "As documented in the analysis from @" attributes this clause
        # to the cited study. A later label cannot claim an earlier result.
        if subject.lower() == "as":
            if "@" in NUMBER.split(clause, maxsplit=1)[0]:
                continue
            if not NUMBER.search(clause) and re.match(r",\s*@", text[end:]):
                continue  # "As noted above, @ found ..."
        # A cell can start with a method and a participle describing
        # its outcome, e.g. "performed an analysis showing 37%".
        if verb[0].lower().endswith("ing") and re.match(r"\w+ed\s+(?:an?|the)\s+", subject, re.I):
            continue
        # "clinical records from 120 patients" and "registered reports
        # in 100 studies" use nouns, not a new reporting predicate.
        rest = text[boundary.end() + verb.end():]
        if re.match(r"\s+by\s+@", rest, re.I):
            continue
        if verb[0].lower() in {"measures", "reports", "records", "estimates"} and re.match(
                r"\s+(?:in|of|from|for|among|across|on|with)\b", rest, re.I):
            continue
        if verb[0].lower() == "estimate" and subject.lower() in {"overall", "pooled", "mean"}:
            continue
        return True
    return bool(re.search(r"\b(?:registry|survey|study|trial|project) estimate of\s+\d", text, re.I))


def _contradicts(values, caveat, header="", columns=None):
    """A missing rate rules out a rate, but not a separately reported count."""
    columns = columns or {}
    if not re.search(r"\w", caveat) and (column := GENERIC_COLUMN.fullmatch(_metric(header))):
        # A dash in Notes is just padding. In Results it rules out an
        # outcome unless the row gives that measure its own column.
        reported = [fact for cell in columns.values() for fact in cell]
        return bool(column["result"]) and any(
            v.measure not in {"studies", "sample"} and not any(v.matches(fact) for fact in reported)
            for v in values
        )
    # The paper referred to as "this study" is not a study count.
    # Likewise the first letter of N/A is not a sample-size label.
    terms = re.sub(r"\b(?:study|n/a)\b", "", caveat.casefold())
    role = _measure(terms)
    if not role and (precision := PRECISION.search(caveat)):
        # An unavailable interval conflicts with a labeled interval, not
        # the point estimate or a separately supplied standard error.
        return any((kind := PRECISION.search(v.measure)) and kind.lastgroup == precision.lastgroup for v in values)
    # Keep qualifiers in the stored measurements. For a missing result,
    # retry conservatively on a conflicting value of the same kind even
    # if a qualifier was moved, spelled differently or omitted.
    # Exclude conjunctions between generic nouns ("DATA OR RESULTS").
    # An actual odds ratio can have qualifiers on either side of OR.
    nouns = _metric_nouns(re.sub(r"\b((?i:data|results?|figures?|information|findings?|evidence))\s+OR\b",
                                 r"\1 or", caveat))
    # A bare p must be the missing measurement ("no p was reported",
    # "the p is unavailable"), not just a letter somewhere in the note.
    missing = MISSING.search(caveat)
    if missing and (missing["bare_p"] or re.fullmatch(
            r"\s*(?:the\s+)?p(?:\s+(?:is|was))?\s*", caveat[:missing.start()], re.I)):
        nouns.add("p")
    if nouns:
        conflict = any(nouns & _metric_nouns(v.measure, stored=True) for v in values)
        if conflict or role != "rate":
            return conflict
    if SECONDARY.search(caveat):
        return False
    # Use the full column name for an empty cell under a named metric.
    if not role and not _metric_nouns(header):
        role = _measure(header.lower())
    if not role:
        # Missing values for a specific additional metric say nothing
        # about the other columns in this row.
        key = _specific_label(header).removeprefix("label:")
        if missing:
            # MISSING includes contracted auxiliaries ("wasn't"). Strip
            # the equivalent separate auxiliary and article as well.
            subject = re.sub(r"\b(?:is|was|are|were|has been|have been)\s*$", "", caveat[:missing.start()], flags=re.I)
            subject = re.sub(r"^(?:the|an?)\s+", "", subject.strip(" :.,-*"), flags=re.I).strip()
            # A free-text note is not a column heading. Only narrow it
            # to a named statistic or one of the table's actual columns.
            if _metric(subject) in columns:
                key = _specific_label(subject).removeprefix("label:") or key
        if key:
            return any(v.measure.removeprefix("label:") == key for v in values)
        if header and re.fullmatch(r"n/?a", caveat.strip(), re.I):
            return any(v.measure not in {"studies", "sample"} for v in values)
    if not role and header and not re.search(r"\w", caveat):
        return False  # an empty field such as a dash under Cohen's d
    for value in values:
        if not role or role == value.measure:
            return True
        if role == "rate" and (value.unit == "%" or not value.measure):
            return True
        if role in {"sample", "studies"} and not value.unit and not value.measure:
            return True
    return False


def _extra_result(body, original, label, study):
    body = _number_text(body)
    body = re.sub(r"\bapprox\.(?=\s*\d)", "approximately", body, flags=re.I)
    # Check caveats in the same cell or claim as the number. Missing
    # subgroup data can coexist with a reported primary result.
    if caveat := MISSING.search(body):
        before = body[:caveat.start()]
        if NUMBER.search(before):
            qualifier = re.split(r"[,()]", before)[-1]
            if (not SECONDARY.search(qualifier) or NUMBER.search(qualifier)
                    or NUMBER.search(body, caveat.end()) or MISSING.search(body, caveat.end())):
                return True
        else:
            name = _identity(label, study).search(original)
            if (not name or MISSING.search(original, name.end())
                    or _contradicts(list(_measurements(body)), NUMBER.split(body, maxsplit=1)[0])):
                return True
    text = _identity(label, study).sub("@", CITE.sub("", original.replace("@", "")))
    if _outside_source(text):
        return True
    # A table cell can contain several sentences. A new sentence cannot
    # silently lend a second measurement to the preceding assertion.
    numbers = list(NUMBER.finditer(body))
    if numbers and SENTENCE_BREAK.search(body, 0, numbers[-1].start()):
        return True
    if numbers and ";" in body[:numbers[-1].start()]:
        return True
    for boundary in NEW_CLAUSE.finditer(body):
        right = body[boundary.end():]
        if not body[:boundary.start()].strip(" ,:—–*-_") or not NUMBER.search(right):
            continue
        join = boundary.group().strip(" ,.").lower()
        if re.fullmatch(CONJUNCTION, join):
            continue
        if join in {"but", "yet"} and re.match(r"\s*only\s+\d", right, re.I):
            continue
        if join in {"compared to", "compared with"} and re.search(r"\boriginally\b", right, re.I):
            continue
        if join in {"vs", "versus"}:
            roles = {MEASURE.get(word) for word in re.findall(r"\w+", body.lower().replace("follow-up", "followup"))}
            if {"control", "treatment"} <= roles or {"baseline", "followup"} <= roles:
                continue
        return True
    return False


def _headed_measurement(body):
    # A bullet label is part of the layout, not free-standing narrative.
    item = re.sub(r"^\s*[-*+]\s+[^:\d\n]{1,80}:\s*", "", body)
    return bool(re.match(r"^[\s*_:–-]*(?:(?:about|approximately|roughly)\s+)?[+−-]?\d", item, re.I) or
                re.match(r"^[\s*_:–-]*(?:mean|sd|median|n|rate|studies)\b", item, re.I))


def _claim_tail(tail):
    """Limit a leading reference to its own clause, even without a second citation."""
    parts = SENTENCE_BREAK.split(tail)
    # A compact list or an explicit sample size can complete the
    # description. Stop at any other sentence, including a new subject.
    result = parts[0]
    for part in parts[1:]:
        if sample := SAMPLE_SENTENCE.fullmatch(part):
            result += f", n = {sample[1]}"
        elif tail.lstrip(" *_").startswith(":") and _measurement_fragment(part):
            result += " " + part
        else:
            break
    return result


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
                if MISSING.search(line) or re.search(r"(?<!\bal)[.!?;]\s*$", line):
                    pending.clear()
                elif len(named) < 2:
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
            end = between[:boundary]
            # A dash separating two cited results is punctuation, not
            # the placeholder for a missing result in "reported — [0]".
            if end.rstrip().endswith(("—", "–")) and NUMBER.search(_strip_names(parts[i] + " " + end, studies)):
                if end.lstrip().startswith(",") and not _ends_with_study(parts[i], refs[i], studies):
                    yield set(), between
                    return
                end = end.rstrip()[:-1]
            parts[i] += " " + end
            parts[i + 1] = between[boundary:]

        # Any unassigned figures fail the final count check.
        if _continues_claim(parts[-1], tail, refs[-1], studies):
            parts[-1] += " " + _claim_tail(tail)
        for sources, text in zip(refs, parts):
            yield sources, " ".join(pending + [text])
            pending.clear()


def _records(table, studies):
    """Read the rendered grid in either orientation. Locate identities independently of column order."""
    grid = [[cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])] for row in table.select("tr")]
    labels = {normalized_label(label): label for label in studies}
    for label, study in studies.items():
        if mark := study.get("mark"):
            labels[normalized_label(mark + label[re.search(r"(?: \(\d{4}\))?$", label).start():])] = label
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
        for key, cell in fields:
            if key.casefold() in {"year", "jahr"} and NUMBER.search(normalized_label(cell)):
                if not label.endswith(f"({normalized_label(cell)})"):
                    raise ValueError("Conflicting study year")
        marks = {ord(study["mark"]): _names(name, study)[-2] for name, study in studies.items() if study.get("mark")}
        fields = [(key.translate(marks), cell) for key, cell in fields if key.casefold() not in {"year", "jahr"}]
        yield label, set(CITE.findall(" ".join(row))), fields


def _facts(study, cited):
    for claim in study.get("claims", []):
        if cited.intersection(claim["refs"]):
            yield from (Measurement(*fact) for fact in claim["facts"])


def _supported(values, study, refs):
    available = Counter(_facts(study, refs))
    for value in values:
        options = [f for f in available if available[f] and f.matches(value)]
        if not options:
            return False
        available[options[0]] -= 1
    return True


# After removing the requested names and years, a remaining author/date
# can signal a substitution in either prose or a table. Exclude date ranges
# and counts such as "Among 2020 participants".
ATTRIBUTION_YEAR = re.compile(
    r"(?:\(|\b[A-Z][\w-]+(?: et al\.?|\s+\d{1,3})?(?:['’]s)?,?\s+)" + YEAR.pattern
    + rf"(?!\s*[-–—]\s*\d{{2,4}}\b|\s+(?:{COUNT_NOUN})\b)"
)


TEMPORAL_WORDS = MONTHS | {"in", "by", "during", "since", "until", "from", "before", "after", "between",
                           "among", "across", "of", "with", "jahr", "en", "em", "im"}


def _foreign_date(text):
    return any(m.group().split()[0].casefold() not in TEMPORAL_WORDS for m in ATTRIBUTION_YEAR.finditer(text))


def _remember_caveat_titles(study, body):
    """Keep exact unindexed titles in caveats without counting their numbers as results."""
    projects = re.findall(r"\b(?:[A-Z][\w-]+\s+){2,6}\d{1,3}\b(?!\s*%|[.,]\d)", body)
    if projects:
        study["caveat_projects"] = sorted(set(study.get("caveat_projects", ())).union(projects))


def _check_record(label, refs, fields, studies, chunks, initial, caveats):
    study = studies[label]
    allowed = set(study["ids"]).intersection(chunks)
    if not refs <= allowed or (allowed and not refs):
        return False
    text = " ".join(cell for _, cell in fields)
    if _foreign_date(_strip_names(text, {label: study})):
        return False
    if any(_identity(other, item).search(text) and not _identity(label, study).search(text)
           for other, item in studies.items() if other != label):
        return False
    if initial and MISSING.search(text):
        for _, cell in fields:
            _remember_caveat_titles(study, _strip_names(cell, {label: study}))
    values = []
    columns = {}
    for header, cell in fields:
        body = _strip_names(cell, {label: study})
        measures = list(_measurements(body, header))
        column = _metric(header)
        if not GENERIC_COLUMN.fullmatch(column):
            columns.setdefault(column, []).extend(measures)
        if measures and _extra_result(body, cell, label, study):
            return False
        if not measures and MISSING.search(body):
            caveats.append((CITE.sub("", body), header, columns))
        values.extend(measures)
    evidence = values if initial else [*values, *_facts(study, allowed)]
    if any(_contradicts(evidence, *note) for note in caveats):
        return False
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


def _check_prose(text, studies, chunks, initial, seen, caveats):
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
        if _foreign_date(body):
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
            _remember_caveat_titles(study, body)
            body = _strip_names(body, {label: study})
            values = list(_measurements(body))
        # A source number alone can anchor a list of measurements, but
        # not an unnamed narrative about another project under a heading.
        if values and not named and not _headed_measurement(body):
            return False
        if values and _extra_result(body, claim, label, study):
            return False
        if values and any(_contradicts(values, *note) for note in caveats[label]):
            return False
        assigned.update(v.value for v in values)
        if values and (study["ambiguous"] or (study.get("uncertain") and not (initial and named))):
            return False
        if values and not initial and not named and label not in seen:
            return False  # a bare or renamed numeric assertion has no verifiable identity
        seen.add(label)
        if named and (study["ambiguous"] or not initial and study.get("uncertain")) and not MISSING.search(claim):
            return False
        if not values and MISSING.search(claim):
            existing = list(_facts(study, set(chunks)))
            if _contradicts(existing, body):
                return False
            if initial:
                caveats[label].append((body,))
                study["uncertain"] = not existing
        if initial:
            study["claims"].append(dict(refs=sorted(refs), facts=values))
            if values:
                study["uncertain"] = False
        elif not _supported(values, study, refs):
            return False
    plain = _strip_names(" ".join(_claim_lines(text, studies)), studies)
    expected = Counter(v.value for v in _measurements(plain))
    if expected - assigned:
        return False  # uncited figures, including a postscript to a table
    return True


def _readable(markdown):
    """Tag the sources as the renderer does and keep the labels of links without their addresses."""
    def unlink(prose):
        # A label can itself be an address. The citation and punctuation after the link are not part of it.
        prose = citations.MD_LINK.sub(lambda m: citations.URL_IN_TEXT.sub("", m[1]), prose)
        definitions = {citations.reference_id(m[1].strip()) for m in ReferenceProcessor.RE.finditer(prose)}
        prose = ReferenceProcessor.RE.sub("", prose)
        for label, _, _, end in reversed(list(citations.reference_links(prose, definitions))):
            prose = prose[:label.start()] + citations.URL_IN_TEXT.sub("", label[1]) + prose[end:]
        return citations.AUTOLINK.sub("", prose)

    tagged = citations.tag(markdown, range(1000))  # the checks below reject a source outside the passages
    return citations.edit_prose(tagged, unlink).replace("\\%", "%")


def check_answer(markdown, studies, chunks, *, initial=False):
    """Capture original measurements once. Check every edit, regardless of request wording."""
    markdown = _readable(markdown)
    if initial:
        studies = {label: dict(study, claims=[], uncertain=False) for label, study in studies.items()}
    markdown, studies = _mark_names(markdown, studies)
    soup = BeautifulSoup(render_answer(markdown), "html.parser")
    tables = soup.select("table")
    seen = set()
    # Validate prose against the same per-study caveats whether it
    # appears before or after a table. Keep these local to this draft.
    caveats = {label: [] for label in studies}
    for table in tables:
        try:
            records = list(_records(table, studies))
        except ValueError:
            return False
        if not records:
            return False
        for label, refs, fields in records:
            if label in seen or not _check_record(label, refs, fields, studies, chunks, initial, caveats[label]):
                return False
            seen.add(label)
        table.decompose()
    if tables and seen != set(studies):
        return False
    prose = soup.get_text("\n") if tables else html.unescape(markdown)
    if not _check_prose(prose, studies, chunks, initial, seen, caveats):
        return False
    for label in studies.keys() - seen:
        study = studies[label]
        if any(_identity(label, study).search(part) and MISSING.search(part)
               and not NUMBER.search(_strip_names(CITE.sub("", part), studies))
               for part in re.split(r"(?<!\b(?:al|vs))[.!?;]\s+|\n", prose)):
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
    return {label: {k: v for k, v in study.items() if k != "mark"} for label, study in studies.items()}
