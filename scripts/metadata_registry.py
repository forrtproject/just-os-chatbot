"""Public bibliographic records for offline ingestion. Only DOI strings leave the build host."""

import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from just_os.references import FORRT_CONTENT_TYPES, is_forrt_url, normalize_doi, title_key

CROSSREF = "https://api.crossref.org/works"
DATACITE = "https://api.datacite.org/dois/"
SELECT = "DOI,title,subtitle,author,published,resource,posted,relation,type"

CACHE = Path("data/cache/bibliography.json")
PUBLICATIONS = "https://forrt.org/publications/"
DATE = re.compile(r"\(((?:19|20)\d{2})[a-z]?(?:, [^)]*)?\)(?:\s*\.\s*|\s+)(?=\S)")
INITIAL = re.compile(r"\b[A-Z]\.")
ENDING = re.compile(r"\(((?:19|20)\d{2})\)\.?\s*$")
BYLINE = re.compile(r"^[^,.;]+,?\s+[A-Z](?:\.|[A-Z]*,)")


def clean(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", str(text or ""))).split())


def crossref_record(work):
    title = clean((work.get("title") or [""])[0])
    subtitle = clean((work.get("subtitle") or [""])[0])
    if subtitle and not title.casefold().endswith(subtitle.casefold()):
        title = f"{title}: {subtitle}"
    authors = [clean(a.get("name") or f"{a.get('given', '')} {a.get('family', '')}") for a in work.get("author", [])]
    posted = work.get("posted") if work.get("type") == "posted-content" else None
    date = posted or work.get("published") or {}
    year = (date.get("date-parts") or [[]])[0]
    related = [doi for kind, items in (work.get("relation") or {}).items()
               if kind in ("is-preprint-of", "has-preprint", "is-version-of", "has-version", "is-identical-to")
               for item in items if item.get("id-type") == "doi" and (doi := normalize_doi(item["id"]))]
    return {"registry": "Crossref", "versions": related, "type": work.get("type"), "title": title, "authors": authors, "year": str(year[0]) if year and year[0] is not None else "",
            "url": work.get("resource", {}).get("primary", {}).get("URL", "")}


def datacite_record(work):
    titles = work.get("titles") or [{}]
    authors = [clean(f"{a['givenName']} {a['familyName']}" if a.get("givenName") and a.get("familyName")
                     else a.get("name")) for a in work.get("creators", [])]
    related = [doi for item in work.get("relatedIdentifiers", [])
               if item.get("relationType") in ("IsVersionOf", "HasVersion", "IsIdenticalTo", "IsNewVersionOf", "IsPreviousVersionOf")
               and item.get("relatedIdentifierType") == "DOI" and (doi := normalize_doi(item["relatedIdentifier"]))]
    return {"registry": "DataCite", "versions": related, "title": clean(titles[0].get("title")), "authors": authors,
            "year": str(work.get("publicationYear") or ""), "url": work.get("url") or ""}


def request(url):
    req = urllib.request.Request(url, headers={"User-Agent": "JUST-OS-metadata/1.0 (https://github.com/forrtproject/just-os-chatbot)"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def fetch(dois, cache: Path):
    """Cache successful matches. Retry missing records on the next run."""
    records = load(cache)
    cache.parent.mkdir(parents=True, exist_ok=True)
    todo = sorted(set(dois) - records.keys())
    publications = PUBLICATIONS in todo
    if publications:
        todo.remove(PUBLICATIONS)

    def save():
        tmp = cache.with_name(cache.name + ".tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False, sort_keys=True))
        tmp.replace(cache)

    for start in range(0, len(todo), 35):
        batch = todo[start:start + 35]
        filters = ",".join("doi:" + d for d in batch if "," not in d)
        if not filters:
            continue
        query = urllib.parse.urlencode({"filter": filters, "rows": len(batch), "select": SELECT})
        try:
            results = request(f"{CROSSREF}?{query}")["message"]["items"]
            for work in results:
                doi = normalize_doi(work["DOI"])
                if doi in batch:
                    records[doi] = crossref_record(work)
            save()
        except (OSError, ValueError) as err:
            print(f"Crossref batch {start}: {err}", flush=True)
        print(f"Crossref {start + len(batch)}/{len(todo)}, {len(records)} cached", flush=True)
        time.sleep(1.1)
    for doi in sorted(set(todo) - records.keys()):
        try:
            work = request(DATACITE + urllib.parse.quote(doi, safe="/"))["data"]["attributes"]
            if normalize_doi(work["doi"]) == doi:
                records[doi] = datacite_record(work)
                save()
        except urllib.error.HTTPError as err:
            if err.code != 404:
                print(f"DataCite {doi}: {err}", flush=True)
        except (OSError, ValueError) as err:
            print(f"DataCite {doi}: {err}", flush=True)
        time.sleep(0.25)
    if publications:
        with urllib.request.urlopen(PUBLICATIONS, timeout=30) as response:
            links = publication_links(response.read().decode())
        if not links:
            raise ValueError("No OSF links on FORRT publications page. Check card markup.")
        records[PUBLICATIONS] = links
        save()
    return records


def load(cache=CACHE):
    return json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() and cache.stat().st_size else {}


def doi_of(value):
    """Exclude query parameters and fragments from DOI URLs, including publisher PDF links."""
    value = str(value or "").strip()
    if value.lower().startswith(("http://", "https://")):
        if is_forrt_url(value):
            return None
        try:
            parts = urllib.parse.urlsplit(value)
        except ValueError:
            return None
        query = urllib.parse.parse_qs(parts.query)
        value = parts.path if normalize_doi(parts.path) else next(iter(query.get("id", [])), "")
        if parts.hostname not in ("doi.org", "dx.doi.org"):
            value = re.sub(r"\.pdf$", "", value, flags=re.I)
    doi = normalize_doi(value)
    if doi and not any(c in doi for c in "?#&") and len(doi) < 256:
        return doi
    return None


def key(text):
    return title_key(clean(text))


def citation_title(title):
    """Flag for verification only. No bibliographic fields come from this pattern."""
    match = DATE.search(title)
    if match and INITIAL.search(title[:match.start()]):
        return True
    return bool(ENDING.search(title) and BYLINE.match(title))


def trailing_citation(title, work):
    """Match a journal citation ending in (year), including ordered surnames and initials before the title."""
    end = ENDING.search(title)
    if not end or end[1] != work["year"]:
        return False
    rest = title[:end.start()]
    for i, name in enumerate(work["authors"]):
        pieces = name.split()
        if len(pieces) < 2:
            return False
        # Accept omitted middle initials, but require the given initial at each position.
        match = re.match(rf"{re.escape(pieces[-1])},?\s+{re.escape(name[0])}\.?(?:[A-Z]\.?)*[, ]*",
                         rest)
        if not match:
            return False
        rest = rest[match.end():]
        if i + 1 < len(work["authors"]) and rest.startswith("et al. "):
            rest = rest[7:]
            break
    # Require separate, complete title and journal segments, never a quoted substring in arbitrary prose.
    parts = re.split(r"(?<=[.?!])\s+", rest)
    return any(key(" ".join(parts[:i])) == key(work["title"]) for i in range(1, len(parts)))


def publication_links(html_text):
    """Unversioned OSF work links from FORRT's publication cards, keyed by unambiguous heading."""
    from bs4 import BeautifulSoup

    grouped = {}
    for anchor in BeautifulSoup(html_text, "html.parser").select(".pub-title a[href]"):
        title = key(anchor.get_text(" ", strip=True))
        doi = doi_of(anchor["href"])
        match = re.fullmatch(r"10\.\d+/osf\.io/([a-z0-9]+)(?:_v\d+)?", doi or "")
        if title:
            grouped.setdefault(title, set()).add(f"https://osf.io/{match[1]}" if match else "")
    return {title: next(iter(links)) for title, links in grouped.items() if len(links) == 1 and "" not in links}


def identifiers(meta):
    return list(dict.fromkeys(d for k in ("doi", "link_to_resource") if (d := doi_of(meta.get(k)))))


OSF_VERSION = re.compile(r"(10\.\d+/osf\.io/([a-z0-9]+))_v(\d+)$")


def lookups(meta):
    if meta.get("material_type") == "FORRT document":
        yield PUBLICATIONS
    for doi in identifiers(meta):
        yield doi
        if match := OSF_VERSION.fullmatch(doi):
            yield match[1]


def registered(doi, records):
    if doi in records:
        return records[doi]
    # Early OSF DOIs can be unversioned. Only use one for the exact version its registry URL identifies.
    if match := OSF_VERSION.fullmatch(doi):
        work = records.get(match[1])
        if work and (work.get("url") or "").rstrip("/") == f"https://osf.io/{match[2]}_v{match[3]}":
            return work


AUTHOR_WARNING = "warning: author order or spelling"
SHORTENED = re.compile(r"\bet\.?\s*al\b|…|\.\s*\.\s*\.", re.I)
SUFFIX = re.compile(r"\b(?:Jr|Sr|II|III|IV)\b", re.I)
PLAIN = str.maketrans({"ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "ı": "i"})


def name_parts(name):
    """Words of a name without case, accents, punctuation, titles or suffixes. The last is the likely family name."""
    name = re.sub(r"\b(?:Jr|Sr|II|III|IV|Dr|Prof|the)\b", " ", clean(name), flags=re.I) if " " in name.strip() else name
    if not name.isupper():
        name = re.sub(r"\b[A-Z]{2,3}\b", lambda m: " ".join(m[0]), name)  # "LM Bouter"
    text = unicodedata.normalize("NFKD", clean(name).casefold().translate(PLAIN))
    return re.findall(r"[^\W_]+", re.sub(r"['’ʼ]", "", "".join(c for c in text if not unicodedata.combining(c))))


def typo(a, b, shortest):
    return min(len(a), len(b)) >= shortest and SequenceMatcher(None, a, b).ratio() >= 0.8


def same_given(a, b):
    """An initial, a short form such as Chris for Christopher, or a typo in a longer name."""
    return a.startswith(b) or b.startswith(a) or (a[0] == b[0] and typo(a, b, 6))


def same_person(left, right):
    """First and family names must agree. Middle names may be missing on one side but never contradict."""
    if min(len(left), len(right)) < 2 or not same_given(left[0], right[0]):
        return False
    if left[-1] != right[-1] and not typo(left[-1], right[-1], 4):
        return False
    short, long = sorted((left[1:-1], right[1:-1]), key=len)
    rest = iter(long)
    return all(any(same_given(word, other) for other in rest) for word in short)


def same_authors(creators, authors):
    """The same people under different spellings, initials or order. Nobody missing, added or exchanged."""
    text = html.unescape(str(creators))
    suffixes = [sorted(x.lower() for x in SUFFIX.findall(names)) for names in (text, ", ".join(authors))]
    if SHORTENED.search(text) or (all(suffixes) and suffixes[0] != suffixes[1]):
        return False
    groups = [[part for part in group.split(",") if name_parts(part)]
              for group in re.split(r"[;&/|+\n]|\band\b", text, flags=re.I)]
    people = [part for group in groups for part in group]
    if len(people) == 2 * len(authors) and all(len(group) % 2 == 0 for group in groups):
        # "Smith, A. B., Nosek, Brian" has the family and given names in separate parts.
        pairs = [pair for group in groups for pair in zip(group[::2], group[1::2])]
        # A lowercase start marks a family name such as "van Grootel", unless the whole list is in lowercase.
        if any((family.islower() or not family.strip()[0].islower()) and len(name_parts(family)) > 1 and max(map(len, name_parts(given))) > 1 and len(name_parts(given)) > 1
               for family, given in pairs):
            return False  # Two full names, so two people.
        people = [f"{given} {family}" for family, given in pairs]
    if len(people) != len(authors):
        return False
    # Exact names first, so a loose match cannot claim someone else's entry.
    left, right = Counter(tuple(sorted(name_parts(p))) for p in people), []
    for author in authors:
        words = name_parts(author)
        if left[tuple(sorted(words))]:
            left[tuple(sorted(words))] -= 1
        else:
            right.append(words)
    for person in (name_parts(p) for p in people):
        if not left[tuple(sorted(person))]:
            continue
        left[tuple(sorted(person))] -= 1
        match = next((i for i, other in enumerate(right) if other and same_person(person, other)), None)
        if match is None:
            return False
        right.pop(match)
    return True


def author_warning(meta, records):
    """Whether the byline differs from the registry in spelling or order alone."""
    ids = identifiers(meta)
    work = registered(ids[0], records) if ids and meta.get("material_type") not in FORRT_CONTENT_TYPES else None
    creators = str(meta.get("creators") or "")
    return bool(work and creators and key(creators) != key(", ".join(work["authors"])) and
                same_authors(creators, work["authors"]))


def audit(meta, records):
    """Return (decision, fields to update). Preserve unverified records and all non-bibliographic fields."""
    title = str(meta.get("title") or "").strip()
    kind = meta.get("material_type")
    if kind == "FORRT document":
        if meta.get("link_to_resource") or meta.get("doi"):
            return "linked document", {}
        link = records.get(PUBLICATIONS, {}).get(key(title))
        return ("FORRT publication", {"link_to_resource": link}) if link else ("review: unlinked document", {})

    if kind in FORRT_CONTENT_TYPES:
        return "web page", {}

    ids = identifiers(meta)
    if not ids:
        return ("review: citation without DOI" if citation_title(title) else "no DOI"), {}
    doi = ids[0]
    work = registered(doi, records)
    if not work:
        return "review: DOI not found", {}
    authors = work["authors"]
    year = work["year"]
    canonical = work["title"]
    if "title" not in meta and meta.get("pub_year") and len(ids) == 1:
        return ("verified year" if year == str(meta["pub_year"]) else "review: year conflict"), {}
    if not (canonical and authors and all(a and a.strip() for a in authors) and re.fullmatch(r"\d{4}", year) and
            re.match(r"https?://", work["url"] or "", re.I)):
        return "review: incomplete registry record", {}
    creators = ", ".join(authors)
    for other in ids[1:]:
        alt = registered(other, records)
        if not alt or (key(alt["title"]), alt["year"], alt["authors"]) != (key(canonical), year, authors):
            return "review: conflicting identifiers", {}
    if meta.get("pub_year") and str(meta["pub_year"]) != year:
        return "review: year conflict", {}
    if not title:
        return "review: missing title", {}
    warned = author_warning(meta, records)
    if meta.get("creators") and key(str(meta["creators"])) != key(creators) and not warned:
        return "review: authors missing, added or different", {}
    patch = {}
    if key(title) != key(canonical):
        # Require the complete registered title at the start of the cited work, not a
        # substring in a reference list, a shared topic, or a fuzzy title match.
        date = DATE.search(title)
        if len(key(canonical)) < 15:
            return "review: title mismatch", {}
        if not date and trailing_citation(title, work):
            patch["title"] = canonical
        elif not date or date[1] != year:
            return "review: title mismatch", {}
        else:
            prefix = title[:date.start()]
            surname = re.escape(authors[0].split()[-1])
            initial = re.escape(authors[0][0])
            if not re.match(rf"^[^,]*?\b{surname}\b[.,\s]+{initial}", prefix, re.I):
                return "review: first author mismatch", {}
            parts = re.split(r"(?<=[.?!])\s+", title[date.end():])
            if not any(key(" ".join(parts[:i])) == key(canonical) for i in range(1, len(parts) + 1)):
                return "review: title mismatch", {}
            patch["title"] = canonical
    if not meta.get("creators"):
        patch["creators"] = creators
    if not meta.get("pub_year"):
        patch["pub_year"] = year
    if not doi_of(meta.get("doi")) or str(meta["doi"]).lower().startswith(("http://", "https://")):
        patch["doi"] = doi
    if not meta.get("link_to_resource"):
        patch["link_to_resource"] = f"https://doi.org/{doi}"
    return ("repair" if patch else AUTHOR_WARNING if warned else "verified"), patch


def same_byline(left, right):
    """Ordered authors including full given name and family name, allowing middle initials and second surnames."""
    if not left or len(left) != len(right):
        return False
    for a, b in zip(left, right):
        if not a.strip() or not b.strip():
            return False
        if key(a) == key(b):
            continue
        x, y = a.casefold().split(), b.casefold().split()
        if len(x[0]) < 2 or x[0] != y[0] or not (x[-1] in y[1:] or y[-1] in x[1:]):
            return False
    return True


def work_ids(records):
    """Group DOIs using explicit version relations, or a preprint and article with matching title and byline.
    For ambiguous title collisions keep distinct DOI keys. Leave all other legacy title keys alone.
    """
    groups = {}
    by_title = {}
    osf = {}

    def join(doi, other):
        group = groups.get(doi, {doi}) | groups.get(other, {other})
        for member in group:
            groups[member] = group

    for doi, work in records.items():
        if doi == PUBLICATIONS:
            continue
        if match := OSF_VERSION.fullmatch(doi):
            # OSF may register only numbered versions, with no resolvable base DOI.
            representative = osf.setdefault(match[1], match[1] if match[1] in records else doi)
            if representative != doi:
                join(doi, representative)
        for other in work.get("versions", []):
            if other in records and other != PUBLICATIONS:
                join(doi, other)
        if title := key(work["title"]):
            by_title.setdefault(title, []).append(doi)

    for title, dois in by_title.items():
        if len(dois) < 2:
            continue
        for doi in dois:
            groups.setdefault(doi, {doi})
        # Count distinct version groups, not rows in the registry cache.
        posted = [d for d in dois if records[d].get("type") == "posted-content"]
        articles = [d for d in dois if records[d].get("type") == "journal-article"]
        if (len(title) >= 20 and posted and articles and len(posted) + len(articles) == len(dois)
                and all(groups[d] == groups[posted[0]] for d in posted)
                and all(groups[d] == groups[articles[0]] for d in articles)
                and any(same_byline(records[p]["authors"], records[a]["authors"]) for p in posted for a in articles)):
            join(posted[0], articles[0])
    return {doi: min(group) for doi, group in groups.items()}


def assess(meta, records, identities):
    """Check work identity separately from spelling and year disputes. Never change the cited version's URL."""
    decision, patch = audit(meta, records)
    ids = identifiers(meta)
    if meta.get("material_type") in FORRT_CONTENT_TYPES:
        return decision, patch
    if ids and decision != "review: conflicting identifiers" and (work := registered(ids[0], records)):
        identity = ids[0] if ids[0] in records else OSF_VERSION.fullmatch(ids[0])[1]
        # A verified version alias can point to a lone preprint with no journal or sibling in the cache.
        work_id = identities.get(identity, identity if identity != ids[0] else None)
        same_title = key(patch.get("title", meta.get("title"))) == key(work["title"])
        if work_id and work["title"] and same_title and meta.get("work_doi") != work_id:
            patch["work_doi"] = work_id
            if decision in ("verified", AUTHOR_WARNING):
                decision = "repair"
    return decision, patch
