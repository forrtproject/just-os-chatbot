"""Make the doi,year table for reference years (issue R1) from OpenAlex.

    python -m scripts.get_pub_years [index-dir] [output.csv]

Reads every DOI in the index docstore and asks OpenAlex (free, no key) for the
publication year, 50 DOIs per request. Standard library only.
Default: data/indexes/open_science_papers → data/lists/resources/pub_years.csv (tracked in Git).
"""

import csv
import json
import sys
import time
import urllib.parse
import urllib.request

from just_os.references import normalize_doi, plain_metadata, verified_fields

OPENALEX = "https://api.openalex.org/works"
BATCH = 50


def index_years(index_dir):
    """Preserve reviewed dates even when OpenAlex lacks the preprint."""
    nodes = json.load(open(f"{index_dir}/docstore.json", encoding="utf-8"))["docstore/data"]
    dois, reviewed = set(), {}
    for node in nodes.values():
        meta = plain_metadata(node["__data__"]["metadata"])
        doi = normalize_doi(meta.get("doi")) or normalize_doi(meta.get("link_to_resource"))
        if doi:
            dois.add(doi)
            if "pub_year" in verified_fields(meta):
                reviewed[doi] = meta["pub_year"]
    return sorted(dois), reviewed


def fetch_works(dois, select):
    """The OpenAlex records (fields in `select`, which must include doi) of the DOIs it knows."""
    for start in range(0, len(dois), BATCH):
        # "|" and "," separate values in an OpenAlex filter, so such DOIs cannot be asked for
        batch = [d for d in dois[start : start + BATCH] if "|" not in d and "," not in d]
        query = urllib.parse.urlencode({"filter": "doi:" + "|".join(batch), "per-page": BATCH, "select": select})
        with urllib.request.urlopen(f"{OPENALEX}?{query}", timeout=60) as response:
            yield from (work for work in json.load(response)["results"] if normalize_doi(work.get("doi")))
        time.sleep(0.2)  # stay well under the OpenAlex rate limit


def fetch_years(dois):
    return {
        normalize_doi(work["doi"]): work["publication_year"]
        for work in fetch_works(dois, "doi,publication_year")
        if work.get("publication_year")
    }


if __name__ == "__main__":
    index_dir = sys.argv[1] if len(sys.argv) > 1 else "data/indexes/open_science_papers"
    output = sys.argv[2] if len(sys.argv) > 2 else "data/lists/resources/pub_years.csv"
    dois, reviewed = index_years(index_dir)
    years = {**fetch_years([doi for doi in dois if doi not in reviewed]), **reviewed}
    with open(output, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["doi", "year"])
        writer.writerows(sorted(years.items()))
    print(f"{len(years)} of {len(dois)} DOIs have a year → {output}")
