"""Export the FORRT Replication Handbook as section documents for scripts.add_to_index.

Read the published Quarto chapters or local copies (--html-dir). Keep the website index for
navigation. Use a fresh staging index without a previous handbook import on every rebuild.
"""

import argparse
import csv
import hashlib
import re
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from just_os.forrt_pages import extract
from just_os.references import HANDBOOK_TYPE

ROOT = "https://forrt.org/replication-handbook/"
# The handbook's "How to Cite" entry at ROOT. Keep the section URL as the link, not the book DOI.
AUTHORS = ("Röseler, L., Wallrich, L., Hartmann, H., Hüffmeier, J., Goltermann, J., Pennington, C. R., "
           "Boyce, V., Field, S. M., Pittelkow, M.-M., Silverstein, P., van Ravenzwaaij, D., Azevedo, F.")
URLS = Path("config/forrt_extra_urls.txt")


def chapters():
    return list(dict.fromkeys(line for line in URLS.read_text(encoding="utf-8").splitlines()
                              if re.fullmatch(re.escape(ROOT) + r"[\w-]+\.html", line)))


def sections(html, url):
    """One introductory passage and one document per top-level section, retaining nested headings."""
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main")
    heading = main and main.find("h1")
    if not heading:
        raise ValueError(f"No chapter heading at {url}")
    chapter = " ".join(heading.get_text(" ", strip=True).split())
    for warning in main.select(".callout-warning"):
        if "Preliminary Version" in warning.get_text(" ", strip=True):
            warning.decompose()
    for item in main.select("header, nav, a.footnote-ref, .footnotes, #refs, .anchorjs-link"):
        item.decompose()
    if main.find("h1"):
        main.h1.decompose()
    blocks = []
    for section in main.find_all("section", recursive=False):
        if not section.get("id") or not section.find("h2"):
            raise ValueError(f"Missing section heading or anchor at {url}")
        label = " ".join(section.h2.get_text(" ", strip=True).split())
        section.h2.decompose()
        blocks.append((label, url + "#" + section["id"], section.extract()))
    docs = []
    for label, link, block in [("", url, main), *blocks]:
        if not block.get_text(strip=True):
            continue
        text = extract(str(block), url)["markdown"]
        if not text:
            continue
        title = " · ".join(x for x in ("FORRT Replication Handbook", chapter, label) if x)
        stem = "handbook-" + hashlib.sha256(link.encode()).hexdigest()[:20]
        docs.append((stem, text, {
            "title": title, "link_to_resource": link, "material_type": HANDBOOK_TYPE,
            "creators": AUTHORS, "pub_year": "2025", "language": "english", "conditions_of_use": "",
            "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
        }))
    if not docs or len({stem for stem, *_ in docs}) != len(docs):
        raise ValueError(f"Empty chapter or repeated section anchor at {url}")
    return docs


def export(docs, out):
    """Write metadata only after all chapters parsed. Never reuse a stale staging directory."""
    if not docs:
        raise ValueError("No handbook sections")
    out.mkdir(parents=True, exist_ok=False)
    for stem, body, _ in docs:
        (out / f"{stem}.md").write_text(body, encoding="utf-8")
    with (out / "metadata.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["doi_hash", *docs[0][2]])
        writer.writeheader()
        writer.writerows({"doi_hash": stem, **meta} for stem, _, meta in docs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html-dir", type=Path, help="local Quarto output containing the chapter .html files")
    parser.add_argument("--out", type=Path, required=True, help="new staging directory for scripts.add_to_index")
    args = parser.parse_args()
    urls = chapters()
    docs = []
    with httpx.Client(timeout=30) as client:
        for url in urls:
            if args.html_dir:
                html = (args.html_dir / url.rsplit("/", 1)[1]).read_text(encoding="utf-8")
            else:
                html = client.get(url).raise_for_status().text
            docs.extend(sections(html, url))
    export(docs, args.out)
    print(f"{len(urls)} chapters, {len(docs)} section documents written to {args.out}")


if __name__ == "__main__":
    main()
