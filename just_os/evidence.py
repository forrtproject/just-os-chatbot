"""Evidence selection for chat. Keep source nodes intact for citations."""

import re
from typing import TYPE_CHECKING, Dict
from urllib.parse import urlparse

from just_os.references import GLOSSARY_TYPE, plain_metadata

if TYPE_CHECKING:
    from llama_index.core.schema import TextNode


# Exact lookup complements semantic retrieval for short questions and explicit glossary requests.
DEFINITION = re.compile(
    r"\b(define[sd]?|definitions?|meaning|what (?:is|are)|was (?:ist|sind|bedeutet)|definiert|nedir|ما (?:هو|هي))\b|什么是|是什么意思|如何定义",
    re.I,
)
GLOSSARY = re.compile(r"\b(glossary|glossar|sözlük)\b|术语表|المسرد", re.I)


# question language (messages.confident_language) -> language of the FORRT glossary entry to keep
GLOSSARY_LANGUAGES = {"en": "english", "de": "german", "tr": "turkish", "zh": "chinese", "ar": "arabic", "bg": "bulgarian"}


def glossary_term(title: str) -> str:
    """The English term of a glossary entry's title: "Vorabdruck [Preprint] (FORRT Glossary, German)" -> "preprint"."""
    term = re.sub(r"\s*\(FORRT Glossary, [^)]*\)$", "", str(title)).strip()
    bracket = re.search(r"\[([^\]]+)\]$", term)
    return (bracket.group(1) if bracket else term).strip().lower()


def glossary_concept(meta: Dict) -> str:
    """Prefer the stable English concept name carried by translated editions."""
    return str(meta.get("en_title") or "").strip().lower() or glossary_term(meta.get("title", ""))


def glossary_entries(docs, by_concept=True) -> Dict[str, Dict[str, "TextNode"]]:
    """{English term: {language: node}} of the FORRT glossary entries in the docstore. A long entry has several
    chunks: the one that starts with the "# term" heading (the definition)."""
    table: Dict[str, Dict[str, "TextNode"]] = {}
    for node in docs.values():
        meta = plain_metadata(node.metadata)
        if meta.get("material_type") == GLOSSARY_TYPE:
            key = glossary_concept(meta) if by_concept else glossary_term(meta.get("title", ""))
            versions = table.setdefault(key, {})
            lang = meta.get("language")
            if lang not in versions or (node.text.startswith("#") and not versions[lang].text.startswith("#")):
                versions[lang] = node
    return table


def is_glossary_entry(url):
    """The builder links to /glossary/<language>/ when a term has no individual page."""
    return bool(re.fullmatch(r"/glossary/[^/]+/[^/]+/?", urlparse(url).path))


def glossary_names(concept, versions):
    names = {concept}
    for node in versions.values():
        title = plain_metadata(node.metadata).get("title", "")
        names.add(re.split(r" \[| \(FORRT Glossary", title)[0])
    return names


def asks_for_definition(query):
    """A question about finding or editing an entry still needs the website."""
    navigation = re.search(
        r"^\s*(?:where\b|wo\b|أين|在哪里)|\b(?:link to|url of|edit the|contribute to|link zur|nerede)\b", query, re.I,
    )
    return bool(DEFINITION.search(query) and not navigation)


def glossary_clause(query):
    """Keep a separate research question's concepts and language out of website navigation."""
    clauses = re.split(
        r"[?!;。！？；，]|\.(?:\s|$)|,(?!\s*in\b)|(?:\band\s+|\n\s*)(?=where|what|which|how|can|does|is|show|give|find)\b",
        query, flags=re.I,
    )
    # A line wrap can also fall inside a collection name, an edition request or the term itself.
    clause = next((part for part in reversed(clauses) if GLOSSARY.search(part)), "")
    return " ".join(clause.split())


def explicit_edition(query):
    """The requested edition, independent of the language the question is written in."""
    from lingua import Language

    # Recognise missing editions too, so they can be labelled as fallbacks. "In German studies"
    # describes the research population, whereas "the German entry" specifies a language.
    languages = "|".join(sorted(lang.name for lang in Language.all()))
    requested = re.search(
        rf"\bin ({languages})(?=\s*(?:[,.?!)）]|$)|\s+(?:please|for|on|about|instead)\b)|"
        rf"\b({languages})(?:[- ]language)? (?:FORRT )?(?:glossary|entry|version|edition|translation)\b",
        query, re.I,
    )
    if requested:
        return (requested[1] or requested[2]).lower()
    return None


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
        for name in glossary_names(concept, versions):
            name = name.casefold()
            if not name or name not in text:
                continue
            # Chinese names are not separated from the rest of the sentence by spaces.
            boundary = r"[^\W\u4e00-\u9fff]"
            for match in re.finditer(rf"(?<!{boundary}){re.escape(name)}(?!{boundary})", text):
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


def mixed_context(library, pages, max_chars, format_node):
    """Reserve room for the first passage from each side, then fill in rank order. Keep library IDs first."""
    kept, web = [], []
    remaining = max_chars
    # Include numbering, separator and whitespace in the bound. Never clip text behind a citation.
    for nodes, output in ((library[:1], kept), (pages[:1], web), (library[1:], kept), (pages[1:], web)):
        for node in nodes:
            size = len(format_node(node)) + len(str(len(kept) + len(web))) + 5
            if size <= remaining:
                output.append(node)
                remaining -= size
    return kept, web
