"""Evidence selection for chat. Keep source nodes intact for citations."""

import re

from just_os import messages as msg
from just_os.references import GLOSSARY_TYPE, plain_metadata


# Exact lookup complements semantic retrieval for short questions and explicit glossary requests.
DEFINITION = re.compile(
    r"\b(define[sd]?|definitions?|meaning|what (?:is|are)|was (?:ist|sind|bedeutet)|definiert|nedir|ما (?:هو|هي))\b|什么是|是什么意思|如何定义",
    re.I,
)
GLOSSARY = re.compile(r"glossar|sözlü[kğ]|речник|术语表|مسرد", re.I)
# question language (messages.confident_language) -> language of the FORRT glossary entry to use
GLOSSARY_LANGUAGES = {"en": "english", "de": "german", "tr": "turkish", "zh": "chinese", "ar": "arabic", "bg": "bulgarian"}
LANGUAGE_NAMES = re.compile(
    r"(?P<english>english|englisch|ingilizce|английск|英[语文]|[إا]نجليزي)|(?P<german>german\b|deutsch(?!land)|almanca|немск|德[语文]|[أا]لماني[ةه]?\b)|"
    r"(?P<turkish>turkish|türkisch|türkçe|турск|土耳其|تركي[ةه]?\b)|(?P<chinese>chinese|chinesisch|çince|китайск|中文|汉语|صيني)|"
    r"(?P<arabic>arabic|arabisch|arapça|арабск|阿拉伯|عربي)|(?P<bulgarian>bulgarian|bulgarisch|bulgarca|българск|保加利亚|بلغاري)", re.I)


def glossary_language(*texts):
    """The language a question about the glossary names last, else the one it is written in, else English.
    texts: what the user typed, then the rephrased question."""
    if any(GLOSSARY.search(t) for t in texts):
        for text in texts:
            named = [m.lastgroup for m in LANGUAGE_NAMES.finditer(text)]
            if named:
                return named[-1]
    return GLOSSARY_LANGUAGES.get(next(filter(None, map(msg.confident_language, texts)), None), "english")


def asks_for_definition(query):
    """A question about finding or editing an entry still needs the website."""
    navigation = re.search(
        r"^\s*(?:where\b|wo\b|أين|在哪里)|\b(?:link to|url of|edit the|contribute to|link zur|nerede)\b", query, re.I,
    )
    return bool(DEFINITION.search(query) and not navigation)


def requested_definitions(query, terms, language, limit):
    """Match full names, including translated titles. Prefer the longest match for overlapping names."""
    if not terms or limit <= 0 or not (DEFINITION.search(query) or GLOSSARY.search(query)):
        return []
    matches = []
    text = query.casefold()
    for concept, versions in terms.items():
        # FORRT has its own entry. In "How does FORRT define X?" it names the publisher.
        if concept.casefold() == "forrt" and not re.search(r"\b(?:define|definition of) forrt\b", text):
            continue
        names = {concept}
        for node in versions.values():
            title = plain_metadata(node.metadata).get("title", "")
            names.add(re.split(r" \[| \(FORRT Glossary", title)[0])
        # "Publication bias (File Drawer Problem)" is also asked for as "publication bias", "... Testing (NHST)" as "NHST"
        names |= {short for n in names for short in
                  [re.sub(r"\s*[(（][^()（）]*[)）]?$", "", n), *re.findall(r"[(（]([A-Z][A-Z-]{2,}s?)[)）]", n)]}
        for name in names:
            name = name.casefold()
            if not name or name not in text:
                continue
            # Chinese names are not separated from the rest of the sentence by spaces.
            boundary = r"[^\W\u4e00-\u9fff]"
            for match in re.finditer(rf"(?<!{boundary}){re.escape(name)}s?(?!{boundary})", text):
                matches.append((match.start(), -match.end(), concept))
    selected = {}
    end = 0
    for start, negative_end, concept in sorted(matches):
        if start < end or concept in selected:
            continue
        end = -negative_end
        versions = terms[concept]
        selected[concept] = versions.get(language) or versions.get("english") or next(iter(versions.values()))
        if len(selected) >= limit:
            break
    return list(selected.values())


def with_definitions(nodes, definitions, limit, concept_limit, term_from_title):
    """Reserve exact matches, then keep distinct semantic matches and papers in search order."""
    if not definitions:
        return nodes
    result, concepts = [], set()
    for node in [*definitions, *nodes]:
        if len(result) >= limit:
            break
        meta = plain_metadata(node.metadata)
        if meta.get("material_type") == GLOSSARY_TYPE:
            key = str(meta.get("en_title") or "").strip().lower() or term_from_title(meta.get("title", ""))
            if key in concepts or len(concepts) >= concept_limit:
                continue
            concepts.add(key)
        result.append(node)
    return result


def mixed_context(library, pages, max_chars, format_node, reserve_pages=1):
    """Reserve room for the first passage from each side (and every named glossary entry: reserve_pages), then fill in rank order. Keep library IDs first."""
    kept, web = [], []
    remaining = max_chars
    # Include numbering, separator and whitespace in the bound. Never clip text behind a citation.
    for nodes, output in ((library[:1], kept), (pages[:reserve_pages], web), (library[1:], kept), (pages[reserve_pages:], web)):
        for node in nodes:
            size = len(format_node(node)) + len(str(len(kept) + len(web))) + 5
            if size <= remaining:
                output.append(node)
                remaining -= size
    return kept, web
