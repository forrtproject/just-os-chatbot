"""Audit source rows or a LlamaIndex docstore. Write proposals and a review queue to a new directory."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from just_os.references import plain_metadata
from scripts.metadata_registry import (
    CACHE, PUBLICATIONS, assess, author_warning, citation_title, fetch, identifiers, key, load, lookups, registered, work_ids,
)

FIELDS = ("title", "creators", "pub_year", "doi", "link_to_resource", "material_type", "work_doi")
ARTICLE = {"creators": "authors", "pub_year": "year", "link_to_resource": "url", "material_type": "type"}


def metadata(row):
    return {name: row[name] if name in row else row[ARTICLE[name]] for name in FIELDS
            if name in row or (name in ARTICLE and ARTICLE[name] in row)}


def apply(row, patch, article=False):
    for name, value in patch.items():
        # Mixed exports such as forrt_need_pdf.csv use creators and link_to_resource but year.
        alias = ARTICLE.get(name)
        dest = alias if alias and name not in row and (article or alias in row) else name
        row[dest] = value


def prepare(rows, records, article=False):
    """Offline build path. Keep unresolved rows visible and report counts even without a cache."""
    identities = work_ids(records)
    counts = Counter()
    if not records:
        print(f"Bibliography cache missing or empty ({CACHE}). No registry verification. "
              "Run python -m scripts.audit_metadata with --fetch to populate it.")
    for row in rows:
        decision, patch = assess(metadata(row), records, identities)
        counts["author warnings"] += int(author_warning(metadata(row), records))
        apply(row, patch, article)
        counts[decision] += 1
    print("Bibliography (run scripts.audit_metadata for details):", dict(counts))


def prepare_table(table):
    """Run before calculating metadata exclusions and embedding documents."""
    import pandas as pd

    # Index writers consume canonical field names even when there is no repair to apply.
    table = table.rename(columns={alias: name for name, alias in ARTICLE.items() if name not in table})
    rows = table.fillna("").to_dict("records")
    prepare(rows, load())
    return pd.DataFrame(rows, index=table.index).fillna("") if rows else table


def from_index(data):
    """Group identical metadata across chunks. Keep references to the originals for staging."""
    groups = {}
    for node_id, entry in data["docstore/data"].items():
        node = entry["__data__"]
        meta = metadata(plain_metadata(node["metadata"]))
        groups.setdefault(json.dumps(meta, sort_keys=True), (node_id, meta, []))[2].append(node)
    for node_id, meta, nodes in groups.values():
        yield {"source": "index", "row": node_id, **meta}, nodes


def update_node(node, patch):
    node["metadata"].update(patch)
    for field in ("excluded_llm_metadata_keys", "excluded_embed_metadata_keys"):
        if patch:
            node[field] = sorted(set(node.get(field) or []) | (patch.keys() - {"title"}))


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)


def report(rows, records, out):
    identities = work_ids(records)
    counts = defaultdict(Counter)
    details = []
    by_title = defaultdict(set)
    for i, (row, nodes) in enumerate(rows, 2):
        meta = metadata(row)
        decision, patch = assess(meta, records, identities)
        source = row.get("source", "csv")
        ids = identifiers(meta)
        work = registered(ids[0], records) if ids else None
        note = {"source": source, "row": row.get("row", i), "chunks": len(nodes), "decision": decision,
                **meta, "identifiers": " | ".join(ids), "registry": (work or {}).get("registry", ""),
                "destination": (work or {}).get("url", ""), "registered_title": (work or {}).get("title", ""),
                "registered_creators": ", ".join((work or {}).get("authors", [])),
                "registered_year": (work or {}).get("year", ""),
                "registered_versions": " | ".join((work or {}).get("versions", [])),
                "author warning": "order or spelling" if author_warning(meta, records) else "",
                "patch": json.dumps(patch, ensure_ascii=False)}
        if decision == "FORRT publication":
            note.update(registry=PUBLICATIONS, destination=patch["link_to_resource"])
        details.append(note)
        counts[source]["rows"] += 1
        counts[source]["missing DOI"] += int(not ids)
        counts[source]["registry hits"] += int(bool(work))
        counts[source]["rows changed"] += int(bool(patch))
        counts[source][decision] += 1
        counts[source]["author warnings"] += int(bool(note["author warning"]))
        counts[source]["identity updates"] += int("work_doi" in patch)
        counts[source]["titles corrected"] += int("title" in patch)
        for node in nodes:
            update_node(node, patch)
        apply(row, patch, any(alias in row for alias in ARTICLE.values()) and "creators" not in row)
        title = str(row.get("title") or "")
        if citation_title(title) and not (work and key(title) == key(work["title"])):
            counts[source]["remaining citation titles"] += 1
        if ids and key(title):
            by_title[key(title)].add(ids[0])
    # Same title is evidence for human review. Never collapse source rows or DOI identities here.
    for note in details:
        title = json.loads(note["patch"]).get("title", note.get("title"))
        duplicates = by_title.get(key(title), set())
        note["same title, different DOIs"] = " | ".join(sorted(duplicates)) if len(duplicates) > 1 else ""
    write_csv(out / "audit.csv", details)
    write_csv(out / "review.csv", [r for r in details if r["decision"].startswith("review:") or
                                  r["author warning"] or r["same title, different DOIs"] or r["decision"] == "no DOI"])
    columns = list(dict.fromkeys(column for c in counts.values() for column in c))
    write_csv(out / "summary.csv", [{"source": s, **{k: c[k] for k in columns}} for s, c in counts.items()])
    return sum(counts.values(), Counter())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--csv", type=Path, help="metadata.csv, article list, or DOI/year table")
    inputs.add_argument("--index", type=Path, help="directory containing docstore.json")
    inputs.add_argument("--sources", action="store_true", help="read original exports before article list merge")
    parser.add_argument("--out", type=Path, required=True, help="new directory for private reports and candidate copy")
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--fetch", action="store_true", help="query public registries for uncached DOIs")
    parser.add_argument("--check", action="store_true", help="fail for pending repairs, citation titles or unresolved registry checks")
    args = parser.parse_args(argv)
    if args.fetch and (args.index or args.csv):
        original = args.index / "docstore.json" if args.index else args.csv
        if args.cache.resolve() == original.resolve():
            parser.error("Cache must be separate from the input")
    if args.index:
        data = json.loads((args.index / "docstore.json").read_text(encoding="utf-8"))
        rows = list(from_index(data))
    elif args.sources:
        from scripts.forrt_article_list import records
        rows = [({"source": src, "row": i, **r}, []) for src, i, r in records()]
    else:
        with args.csv.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or ("title" not in reader.fieldnames and set(reader.fieldnames) != {"doi", "year"}):
                parser.error("Expected title column or doi,year table")
            rows = [(r, []) for r in reader]
    if not rows:
        parser.error("No records to audit")
    args.out.mkdir(parents=True, exist_ok=False)
    catalog = load(args.cache)
    if args.fetch:
        needed = {d for row, _ in rows for d in lookups(metadata(row))}
        # Local FORRT Markdown documents are added separately from the five exports.
        if args.sources:
            needed.add(PUBLICATIONS)
        catalog = fetch(needed, args.cache)
    totals = report(rows, catalog, args.out)
    if args.index:
        with (args.out / "docstore.json").open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
    else:
        write_csv(args.out / "clean.csv", [row for row, _ in rows])
    remaining = totals["remaining citation titles"]
    unresolved = sum(n for decision, n in totals.items() if decision.startswith("review:"))
    print(f"{len(rows)} records, {totals['registry hits']} primary DOI matches, "
          f"{totals['missing DOI']} without DOI, {unresolved} unresolved checks, "
          f"{totals['author warnings']} author order or spelling warnings, "
          f"{remaining} possible citation titles remain. See {args.out / 'summary.csv'}")
    if not catalog:
        print(f"Bibliography cache missing or empty ({args.cache}). No registry verification. "
              "Use --fetch to populate the cache.")
    if args.check and (remaining or totals["rows changed"] or unresolved):
        raise SystemExit("Review pending repairs or unresolved metadata checks in audit.csv")


if __name__ == "__main__":
    main()
