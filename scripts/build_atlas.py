"""The replication atlas list in the FORRT content folder: one link, short description and vector per original study
with a replication or reproduction (forrt.org/flora-replication-atlas/). Run as part of ./run forrt-content.

The data comes from FORRT's service (rep-api.forrt.org) in small batches with a pause between them, the addresses
from the atlas site map. The page text is not stored: the bot reads the page when a question matches, and uses the
stored description only if the page cannot be read. No paid call.
"""

import json
import re
import time
import urllib.parse
from pathlib import Path

import numpy as np

API = "https://rep-api.forrt.org/v1"
SITEMAP = "https://forrt.org/flora-replication-atlas/sitemap.xml"
BATCH = 50
PAUSE = 0.5  # seconds between requests
RECORDS_FILE, VECTORS_FILE = "atlas.json", "atlas.npy"


def page_urls(sitemap: str) -> dict:
    """{doi: page address} of the atlas site map."""
    return {urllib.parse.unquote(url.split("/doi/", 1)[1]).rstrip("/").lower(): url
            for url in re.findall(r"<loc>\s*([^<\s]+/doi/[^<\s]+)\s*</loc>", sitemap)}


def attempts(entry: dict) -> list:
    record = entry.get("record") or {}
    return [(kind, a) for kind, key in (("replication", "replications"), ("reproduction", "reproductions"))
            for a in record.get(key) or []]


def names(entry: dict) -> str:
    listed = entry.get("authors") or []  # a list of {given, family}; some entries hold plain text
    if isinstance(listed, str):
        return listed[:200]
    authors = [a if isinstance(a, str) else a.get("family") or a.get("name") or "" for a in listed]
    return ", ".join([a for a in authors if a][:4]) + (" et al." if len(authors) > 4 else "")


def record(doi: str, entry: dict, url: str) -> dict:
    """One stored study: `embedded` is what a question is compared with, `summary` what the bot reads when the page
    cannot be fetched."""
    title = str(entry.get("title") or doi)
    head = f"{names(entry)} ({entry.get('year') or 'n.d.'}). {title}. {entry.get('journal') or ''}".strip()
    found = attempts(entry)
    outcomes = [str(a.get("outcome") or "not recorded") for _, a in found]
    count = ", ".join(f"{outcomes.count(o)} {o}" for o in dict.fromkeys(outcomes))
    lines = [head, f"DOI {doi}. Replication and reproduction attempts recorded: {len(found)} ({count})."]
    for kind, a in found[:12]:
        quote = str(a.get("outcome_quote") or "").strip()
        lines.append(f"- {kind}, outcome {a.get('outcome') or 'not recorded'}: {a.get('apa_ref') or a.get('title') or ''}"
                     + (f' "{quote[:300]}"' if quote else ""))
    return {"doi": doi, "url": url, "title": f"{title[:200]} (replication atlas)", "summary": "\n".join(lines),
            "embedded": title[:500]}  # the title alone separates topic questions best (tried with a longer text)


def fetch(client) -> tuple:
    """([record of every original study with an attempt, sorted by DOI], number without a page in the site map)."""
    dois = client.get(f"{API}/dois", timeout=120).raise_for_status().json()["dois"]
    urls = page_urls(client.get(SITEMAP, timeout=120).raise_for_status().text)
    records, no_page = [], 0
    for start in range(0, len(dois), BATCH):
        time.sleep(PAUSE)
        response = client.post(f"{API}/original-lookup", json={"dois": dois[start:start + BATCH]}, timeout=120)
        for doi, entry in response.raise_for_status().json()["results"].items():
            if not entry or "original" not in (entry.get("types") or []) or not attempts(entry):
                continue
            url = urls.get(doi.lower())
            if url:
                records.append(record(doi.lower(), entry, url))
            else:
                no_page += 1
    return sorted(records, key=lambda r: r["doi"]), no_page


def build(client, folder: Path, embed_model=None) -> None:
    """atlas.json and atlas.npy in `folder`; vectors of unchanged descriptions are kept, nothing is written when
    nothing changed."""
    records, no_page = fetch(client)
    print(f"Replication atlas: {len(records)} original studies with attempts"
          + (f"; {no_page} more have no page in the site map" if no_page else ""), flush=True)
    old, vectors = [], None
    if (folder / RECORDS_FILE).exists() and (folder / VECTORS_FILE).exists():
        old = json.loads((folder / RECORDS_FILE).read_text(encoding="utf-8"))
        vectors = np.load(folder / VECTORS_FILE)
    if records == old:
        print("Replication atlas: nothing changed.")
        return
    if len(records) < len(old) // 2:
        raise RuntimeError(f"only {len(records)} studies, {len(old)} before: the old list is kept")
    known = {r["embedded"]: vectors[i] for i, r in enumerate(old)} if vectors is not None else {}
    new = [r["embedded"] for r in records if r["embedded"] not in known]
    if new:
        if embed_model is None:
            from llama_index.embeddings.huggingface import HuggingFaceEmbedding

            from config import settings

            embed_model = HuggingFaceEmbedding(model_name=settings.EMBEDDING_MODEL, embed_batch_size=16)
        print(f"Replication atlas: embedding {len(new)} descriptions", flush=True)
        for start in range(0, len(new), 500):
            part = new[start:start + 500]
            known.update(zip(part, embed_model.get_text_embedding_batch(part)))
            print(f"  {start + len(part)}/{len(new)}", flush=True)
    matrix = np.asarray([known[r["embedded"]] for r in records], dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True).clip(min=1e-12)
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / VECTORS_FILE, matrix.astype(np.float16))
    (folder / RECORDS_FILE).write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    print(f"Replication atlas: {len(records)} pages listed -> {folder}")
