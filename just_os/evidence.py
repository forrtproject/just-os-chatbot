"""Evidence selection for the opt-in chat policy. Keep source nodes intact for citations."""

import re

from just_os.references import GLOSSARY_TYPE, plain_metadata


# Exact lookup complements semantic retrieval for short questions and explicit glossary requests.
DEFINITION = re.compile(r"\b(glossary|glossar|sözlük|define[sd]?|definitions?|what (?:is|are)|was (?:ist|sind))\b|术语表|المسرد", re.I)


def requested_definitions(query, terms, language, limit):
    """Match full names, including translated titles. Prefer the longest match for overlapping names."""
    if not terms or not DEFINITION.search(query) or limit <= 0:
        return []
    matches = []
    text = query.casefold()
    for concept, versions in terms.items():
        names = {concept}
        for node in versions.values():
            title = plain_metadata(node.metadata).get("title", "")
            names.add(re.split(r" \[| \(FORRT Glossary", title)[0])
        for name in names:
            if name:
                match = re.search(r"(?<!\w)" + re.escape(name.casefold()) + r"(?!\w)", text)
                if match:
                    matches.append((match.start(), -len(name), concept))
    selected = {}
    end = 0
    for start, negative_length, concept in sorted(matches):
        if start < end or concept in selected:
            continue
        end = start - negative_length
        versions = terms[concept]
        selected[concept] = versions.get(language) or versions.get("english") or next(iter(versions.values()))
        if len(selected) >= limit:
            break
    return list(selected.values())


def with_definitions(nodes, definitions, limit):
    """For a named lookup replace incidental glossary hits, preserving the order of the other evidence."""
    if not definitions:
        return nodes
    other = [n for n in nodes if plain_metadata(n.metadata).get("material_type") != GLOSSARY_TYPE]
    return (definitions + other)[:limit]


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
