"""Offline page selection audit. Run from the repo root with local copies of
content/glossary/_glossaries.json and forrt.org/sitemap.xml:

    python -m eval.glossary_lookup glossary.json sitemap.xml

Uses the builder and both page paths, with fixed unrelated vectors and the collection
as the sole live candidate. No embedding, network, routing or answer model.
"""

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import faiss
import httpx
import numpy as np

from just_os.forrt_content import ForrtContent
from just_os.forrt_pages import ForrtPages
from scripts.build_glossary import documents, page_urls, read_sitemap

INDEX = "https://forrt.org/glossary/"
# A native query with no language instruction, then an explicit change of edition.
QUERIES = {
    "english": ("Where is the FORRT glossary entry for {}?", "In German please.", "german"),
    "german": ("Wo finde ich den FORRT-Glossareintrag für {}?", "Auf Englisch bitte.", "english"),
    "chinese": ("FORRT术语表中的“{}”条目在哪里？", "请给我阿拉伯语版。", "arabic"),
    "arabic": ("أين مدخل {} في مسرد FORRT؟", "باللغة التركية من فضلك.", "turkish"),
    "turkish": ("FORRT sözlüğünde {} maddesi nerede?", "Bulgarca lütfen.", "bulgarian"),
    "bulgarian": ("Къде е записът за {} в речника на FORRT?", "На китайски, моля.", "chinese"),
}


def inventory(glossary, sitemap):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=sitemap))) as client:
        docs = documents(glossary, page_urls(read_sitemap(client)))
    pages = object.__new__(ForrtPages)
    pages.allowed_domains, pages.listing_urls = ["forrt.org"], set()
    pages.config = {"FORRT_SELECT_MODEL": "search"}
    pages.records = json.loads(Path("data/indexes/forrt_pages/index.json").read_text())
    index = next(r for r in pages.records if r["url"] == INDEX)
    pages.retrieve = lambda *args, **kwargs: [{"rec": index, "score": 1}]
    content = pages.content = object.__new__(ForrtContent)
    content.nodes, content.floor = [], 0
    content.pages = {INDEX: {"title": index["title"], "markdown": index["summary"]}}
    titles, urls = {}, defaultdict(dict)
    for _, body, meta, own in docs:
        content.nodes.append(SimpleNamespace(text=body, metadata=meta))
        concept, language = meta["en_title"], meta["language"]
        titles[concept, language] = meta["title"].split(" (FORRT Glossary")[0].split(" [")[0]
        if own:
            url = urls[concept][language] = meta["link_to_resource"]
            content.pages[url] = {"title": meta["title"], "markdown": body}
    content.faiss = faiss.IndexFlatL2(2)
    content.faiss.add(np.tile(np.array([1, 0], dtype="float32"), (len(docs), 1)))
    return pages, titles, urls


def cases(titles, urls):
    for (concept, language), title in titles.items():
        template, instruction, requested = QUERIES[language]
        direct = template.format(title)
        if language in urls[concept]:
            yield "native", direct, concept, language
            yield "mixed", "What does the evidence say about open science? " + direct, concept, language
        yield "local override", direct + " " + instruction, concept, requested
        yield "longer", template.format(title + " xyzzy"), None, None
    # Additional question frames evaluated separately from the original templates.
    eligible = [c for c in urls if {"english", "german", "chinese"} <= urls[c].keys()]
    sample = random.Random(1350).sample(eligible, min(24, len(eligible)))
    for template, source, target in [
        ("Could you tell me whether the glossary includes “{}”?", "english", "english"),
        ("Link to {} in the FORRT Glossary, please.", "english", "english"),
        ("What’s the URL for the {} entry in the FORRT Glossary?", "english", "english"),
        ("I need a permalink to the FORRT Glossary definition of {}. In Chinese, please.", "english", "chinese"),
        ("Was sagt das FORRT-Glossar über {}?", "german", "german"),
        ("Wo kann ich {} im FORRT-Glossar nachschlagen?", "german", "german"),
        ("请问FORRT术语表里有“{}”吗？", "chinese", "chinese"),
        ("Can you send the glossary entry on {} from the English edition?", "german", "english"),
        ("Where is the glossary entry for regional {}?", "english", None),
        ("Is there a glossary entry for {} among teenagers?", "english", None),
        ("Compare {} and open data in the glossary.", "english", None),
        ("How is {} measured, and is there an entry on lunar habitats in the glossary?", "english", None),
    ]:
        for concept in sample:
            yield (
                ("wording" if target else "negative"),
                template.format(titles[concept, source]),
                concept if target else None,
                target,
            )
    eligible = [c for c in eligible if "turkish" in urls[c]]
    sample = random.Random(472).sample(eligible, min(20, len(eligible)))
    for template, source, target in [
        ("Does FORRT have a glossary page about {}?", "english", "english"),
        ("How can I access the {} definition in the FORRT glossary?", "english", "english"),
        ("Please give me the FORRT glossary URL for {} in Turkish.", "english", "turkish"),
        ("Can I read about {} in the FORRT glossary?", "english", "english"),
        ("请问术语表中“{}”的德语版在哪里？", "chinese", "german"),
        ("Wo steht der Begriff „{}“ im FORRT Glossar?", "german", "german"),
        ("I need the German glossary entry covering {}.", "english", "german"),
        ("Is there anything on the FORRT glossary about {}?", "english", "english"),
        ("Where can I find the glossary entry for {} information systems?", "english", None),
        ("Can I see a glossary page on cultural patterns of {}?", "english", None),
        ("Is the glossary entry for {} in English or Arabic?", "english", None),
        ("Show me the glossary entry for {} or Open Science.", "english", None),
    ]:
        for concept in sample:
            yield (
                ("more wording" if target else "more negatives"),
                template.format(titles[concept, source]),
                concept if target else None,
                target,
            )
    short = defaultdict(set)
    for concept, editions in urls.items():
        for language in QUERIES:
            group = "edition" if language in editions else "missing edition"
            yield group, f"Show the {language} FORRT glossary entry for {concept}.", concept, language
        match = re.fullmatch(r"(.+?) \(([^()]+)\)", concept)
        if match:
            short[match[1]].add(concept)
            if re.fullmatch(r"[A-Z][A-Z-]+s?", match[2]):
                short[match[2]].add(concept)
    for name, concepts in short.items():
        concept = next(iter(concepts)) if len(concepts) == 1 else None
        yield "short" if concept else "ambiguous", QUERIES["english"][0].format(name), concept, "english"


def run(pages, titles, urls, verbose=False):
    print(len(titles), "titles,", len(urls), "concepts,", sum(map(len, urls.values())), "direct links")
    counts = defaultdict(Counter)
    by_url = {url: concept for concept, editions in urls.items() for url in editions.values()}
    for group, query, concept, language in cases(titles, urls):
        if group == "native":
            selected = pages._prepare_pages(query, query_vector=[1, 0])[2]
        else:
            selected = pages.extra_sources(query, None, query_vector=[1, 0])
        actual = selected[0]["url"] if selected else None
        fallback = concept and language not in urls[concept]
        expected = urls[concept]["english" if fallback else language] if concept else INDEX
        if actual == expected and (not concept or ("fallback" in selected[0]["title"]) == fallback):
            result = "correct"
        elif not concept:
            result = "false hit" if actual in by_url else "no index"
        elif actual not in by_url:
            result = "miss"
        elif by_url[actual] != concept:
            result = "wrong concept"
        else:
            result = "wrong edition or label"
        counts[group][result] += 1
        if verbose and result != "correct":
            print(group, result, query, actual)
    for group, count in counts.items():
        print(group, sum(count.values()), dict(count))
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glossary", type=Path)
    parser.add_argument("sitemap", type=Path)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    run(*inventory(json.loads(args.glossary.read_text()), args.sitemap.read_bytes()), args.verbose)
