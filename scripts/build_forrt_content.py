"""Download the FORRT pages of config/forrt_content_pages.txt, the FORRT glossary and the Markdown files in
data/markdown/forrt_content/own/, and build the FORRT content index (FORRT_CONTENT_STORE).

    ./run forrt-content [--force]

Rebuilds only when a text changed. A page that cannot be downloaded stops the run, so the old index is never replaced
by an incomplete one. Runs locally: no paid call.
"""

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import settings  # noqa: E402
from just_os.forrt_content import PAGES_FILE  # noqa: E402
from just_os.forrt_pages import extract, refresh_target  # noqa: E402
from scripts import build_atlas  # noqa: E402
from scripts.audit_metadata import prepare  # noqa: E402
from scripts.metadata_registry import load  # noqa: E402
from scripts.build_forrt_pages import EXCLUDE_PREFIXES  # noqa: E402

PAGES_LIST = Path("config/forrt_content_pages.txt")
MARKDOWN = Path("data/markdown/forrt_content")
# Licence recorded with each page; FORRT's own pages are quoted whatever it says (references.FORRT_TEXTS)
LICENCES = {"/open-research-course/": "CC BY 4.0", "/replication-handbook/": "", "/": "CC BY-NC-SA 4.0"}
DATA_URI = re.compile(r"data:[^\"')\s]{200,}")  # the course pages carry 26 MB of inline images and fonts
LINK = re.compile(r"<a\b[^>]*\bhref=[\"']([^\"']+)[\"']", re.I)


def read_list(path: Path) -> list:
    """[(url, with sub-pages)]"""
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [(line.rstrip("*"), line.endswith("*")) for line in lines if line and not line.startswith("#")]


def page_key(url: str) -> str:
    """One address per page: no #part, index.html as its folder."""
    return re.sub(r"/index\.html$", "/", urldefrag(url)[0])


def sub_pages(html: str, url: str, root: str) -> list:
    """Addresses of HTML pages under `root` that this page links to."""
    out = []
    for href in LINK.findall(html):
        target = page_key(urljoin(url, href.strip())).split("?")[0]
        name = urlparse(target).path.rsplit("/", 1)[-1]
        if target.startswith(root) and (not name or name.endswith(".html") or "." not in name):
            out.append(target)
    return out


def download(client, url: str) -> tuple:
    response = client.get(url, timeout=180).raise_for_status()
    html = DATA_URI.sub("", response.text)
    target = refresh_target(html, str(response.url))
    if target:
        response = client.get(target, timeout=180).raise_for_status()
        html = DATA_URI.sub("", response.text)
    return html, str(response.url)


def licence(url: str) -> str:
    path = urlparse(url).path
    return next(value for prefix, value in LICENCES.items() if path.startswith(prefix))


def crawl(client, entries: list) -> list:
    """[(site, url, title, markdown)] of every listed page and, for * entries, every sub-page linked under it."""
    out, seen, texts = [], set(), set()
    for root, deep in entries:
        queue = [root]
        while queue:
            url = queue.pop(0)
            if page_key(url) in seen or urlparse(url).path.startswith(EXCLUDE_PREFIXES):
                continue
            seen.add(page_key(url))
            try:
                html, final = download(client, url)
            except httpx.HTTPStatusError as e:
                if url == root or e.response.status_code != 404:
                    raise
                print(f"  dead link, skipped: {url}")
                continue
            if deep:
                queue += sub_pages(html, final, root)
            page = extract(html, final)
            if not page["markdown"] or page["markdown"] in texts:  # a moved page gives the same text
                print(f"  same text as an earlier page, skipped: {url}")
                continue
            texts.add(page["markdown"])
            out.append((root, url, page["title"], page["markdown"]))
            print(f"  {len(out):4} {url}  ({len(page['markdown']):,} characters)", flush=True)
    return out


def glossary_documents(client) -> list:
    """The glossary entries as scripts/build_glossary.py makes them: (text, metadata, has its own page)."""
    from scripts import build_glossary
    from scripts.build_forrt_pages import read_sitemap

    text = client.get(build_glossary.GLOSSARY_URL, timeout=120).raise_for_status().text
    urls = build_glossary.page_urls(read_sitemap(client))
    return [(body, meta, own) for _, body, meta, own in build_glossary.documents(json.loads(text), urls)]


def own_documents(folder: Path) -> list:
    out = []
    for path in sorted(folder.glob("*.md")):
        if path.name == "README.md":
            continue
        text = path.read_text(encoding="utf-8").strip()
        heading = re.search(r"^#+\s*(.+)$", text, re.M)
        out.append((text, {"title": heading.group(1).strip() if heading else path.stem, "link_to_resource": "",
                           "material_type": "FORRT document", "conditions_of_use": ""}))
    prepare((meta for _, meta in out), load())
    return out


def collect(client, entries: list, own_folder: Path) -> tuple:
    """(documents [(text, metadata)], pages {url: {title, markdown}}, {site: number of pages})."""
    documents, pages, sites = [], {}, Counter()
    for site, url, title, markdown in crawl(client, entries):
        sites[site] += 1
        if site.rstrip("/").count("/") == 3:  # a section: name it in the title, "Week1" alone says nothing
            name = site.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").title()
            title = title if name.lower() in title.lower() else f"{title} ({name})"
        documents.append((markdown, {"title": title, "link_to_resource": url, "material_type": "FORRT page",
                                     "conditions_of_use": licence(url)}))
        pages[url] = {"title": title, "markdown": markdown}
    for body, meta, own_page in glossary_documents(client):
        sites["https://forrt.org/glossary/ (one entry per term and language)"] += 1
        documents.append((body, meta))
        if own_page:
            pages[meta["link_to_resource"]] = {"title": meta["title"], "markdown": body}
    for text, meta in own_documents(own_folder):
        sites["own Markdown files"] += 1
        documents.append((text, meta))
    return documents, pages, dict(sites)


def content_hash(documents: list) -> str:
    parts = [settings.EMBEDDING_MODEL, str(settings.CHUNK_SIZE)]
    parts += sorted(f"{meta['title']}\n{meta['link_to_resource']}\n{text}" for text, meta in documents)
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


def write_markdown(folder: Path, documents: list) -> None:
    """The downloaded texts and metadata.csv, to read and check."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "metadata.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["file", "title", "link_to_resource", "material_type",
                                               "conditions_of_use"], extrasaction="ignore")
        writer.writeheader()
        for text, meta in documents:
            key = f"{meta['title']}\n{meta['link_to_resource']}"
            name = f"{hashlib.sha1(key.encode()).hexdigest()[:16]}.md"
            (folder / name).write_text(text, encoding="utf-8")
            writer.writerow({"file": name, **meta})


def build(documents: list, target: Path) -> tuple:
    import faiss
    from llama_index.core import Document, StorageContext, VectorStoreIndex
    from llama_index.core.node_parser import SentenceSplitter
    from llama_index.embeddings.huggingface import HuggingFaceEmbedding
    from llama_index.vector_stores.faiss import FaissVectorStore

    from just_os.manifest import write_manifest
    from scripts.embed import cleanup_markdown

    docs = [Document(text=cleanup_markdown(text), metadata=meta, text_template="{content}",
                     excluded_llm_metadata_keys=sorted(set(meta) - {"title"}),
                     excluded_embed_metadata_keys=sorted(set(meta) - {"title"})) for text, meta in documents]
    embed_model = HuggingFaceEmbedding(model_name=settings.EMBEDDING_MODEL, embed_batch_size=16)
    dimension = len(embed_model.get_text_embedding("dimension"))
    store = FaissVectorStore(faiss_index=faiss.IndexScalarQuantizer(dimension, faiss.ScalarQuantizer.QT_fp16,
                                                                    faiss.METRIC_L2))
    index = VectorStoreIndex.from_documents(docs, storage_context=StorageContext.from_defaults(vector_store=store),
                                            embed_model=embed_model, show_progress=True,
                                            transformations=[SentenceSplitter(chunk_size=settings.CHUNK_SIZE)])
    target.mkdir(parents=True, exist_ok=True)
    index.storage_context.persist(str(target))
    chunks = store._faiss_index.ntotal
    write_manifest(str(target), settings.EMBEDDING_MODEL, dimension, settings.CHUNK_SIZE, len(docs), chunks)
    return len(docs), chunks


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="rebuild although nothing changed")
    parser.add_argument("--out", type=Path, default=Path(settings.FORRT_CONTENT_STORE))
    args = parser.parse_args()
    with httpx.Client(follow_redirects=True, headers={"User-Agent": "JUST-OS content builder"}) as client:
        build_atlas.build(client, args.out)  # the replication atlas list, checked on its own
        documents, pages, sites = collect(client, read_list(PAGES_LIST), MARKDOWN / "own")

    print("\nPages per site:")
    for site, number in sites.items():
        print(f"  {number:5}  {site}")
    digest = content_hash(documents)
    info = args.out / PAGES_FILE
    if not args.force and info.exists() and json.loads(info.read_text(encoding="utf-8")).get("hash") == digest:
        print("Nothing changed: the index stays as it is.")
        return

    write_markdown(MARKDOWN / "downloaded", documents)
    new = args.out.with_name(args.out.name + ".new")
    number, chunks = build(documents, new)
    (new / PAGES_FILE).write_text(json.dumps({"hash": digest, "sites": sites, "pages": pages}, ensure_ascii=False),
                                  encoding="utf-8")
    args.out.mkdir(parents=True, exist_ok=True)
    for path in new.iterdir():  # file by file: a folder mounted into the web container cannot be renamed
        path.replace(args.out / path.name)
    new.rmdir()
    print(f"{number} documents, {chunks} chunks -> {args.out} (restart the web container to load it)")


if __name__ == "__main__":
    main()
