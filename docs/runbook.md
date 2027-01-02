# Runbook: running the public bot

For the people who keep JUST-OS running on the University of Münster servers. Setup: [deploy/kubernetes/README.md](../deploy/kubernetes/README.md); why things are as they are: [deployment-checklist.md](deployment-checklist.md).

## Freeze and verify release data

For the standard bge-m3 configuration, run `python3 -m scripts.release_data > release-data.json` on a stable copy **before** evaluation. Keep this file privately with the results, commit, image digest, model revision, provider settings and a backup of that copy. The index and the PDFs are not public release assets. The check covers the three indexes, Atlas files and serving CSVs. It catches changes between copies. It cannot assess source quality or model outputs.

Stage each release in a new, empty data directory or new PVC with the paths from [the deployment guide](../deploy/kubernetes/README.md#4-copy-the-data-and-the-model-once). Use the same checkout and Python 3.12 on the destination.

- With Compose, securely copy the private `release-data.json` from the evaluated build to the project root on the destination alongside `compose.yaml` (see [transfer steps](deploy-contabo.md#3-data-local-from-a-machine-with-the-index)). Run the remaining commands from that directory. Explicitly export `PROD_DATA_DIR` as the absolute path of the staged directory. For a fresh default install use `export PROD_DATA_DIR="$PWD/data"`. Run `python3 -m scripts.release_data --data "${PROD_DATA_DIR:?export the staged absolute path}" --check release-data.json`. After success, persist that same path in the project `.env` and start Compose from this shell. The exported value controls both mounts and overrides any previous value in `.env`.
- On Kubernetes, use the [copy pod instructions](../deploy/kubernetes/README.md#4-copy-the-data-and-the-model-once). The helper mounts the staged PVC at `/data`. Copy the script and fingerprint to `/tmp` on the pod and run `python /tmp/release_data.py --data /data --check /tmp/release-data.json` in it.

Do not switch traffic on any mismatch. Keep the old data and image together until the rollback has been rehearsed.

## Check source metadata before a build

Run this on the private build host from the repository root. Use the original exports listed in
[forrt_article_list.py](../scripts/forrt_article_list.py). A merged article list can hide bad rows.
Keep the exports, reports and registry cache together with the build date. The audit writes to a new
directory and leaves the inputs alone.

```sh
audit=$(mktemp -d)
uv run --frozen --with openpyxl==3.1.5 --with et-xmlfile==2.0.0 python -m scripts.audit_metadata --sources --fetch --out "$audit/sources"
uv run --frozen python -m scripts.audit_metadata --csv data/lists/resources/pub_years.csv --fetch --out "$audit/years"
```

Use `--csv` with a curation metadata CSV or the exported article list to check that input separately.
Only `--fetch` requests public records. It sends DOI identifiers to Crossref and DataCite and reads
[FORRT publications](https://forrt.org/publications/) for unlinked FORRT documents. The cache at
`data/cache/bibliography.json` keeps successful lookups. Archive it and start a fresh cache to refresh
registry records. Run a second pass offline against the same cache for reproducible comparisons.

Review `summary.csv` by source. Each row in `audit.csv` gives the input location, decision, registered
fields and destination, version relations and proposed changes. The decision is the first blocking
discrepancy. `review.csv` includes missing identifiers, conflicts and repeated titles with multiple
DOIs. Compare bylines, dates and editions against the linked works. Correct confirmed errors in the
upstream sheet or a reviewed export. Keep separate citations and titles in separate columns.
`clean.csv` is a candidate copy of the input rows. It includes only supported changes and preserves
unresolved records. A registry destination does not establish that a separate PDF link still works.

With the same cache available to each build process, article-list generation checks records before
merging. Curation checks them before matching PDFs. Both embedding paths check metadata before
creating documents. The FORRT content builder matches local headings to unambiguous publication
cards. These steps run offline and print decision counts. Without the cache they leave unresolved
records in place. Regenerate the article list, abstract cards and indexes after reviewing changes.
Keep the cache available across steps, including inside the build container.

The audit requires matching registry evidence before removing a citation prefix. It uses posted dates
for preprints and published dates for articles. It never assigns a date or author from the prefix.
An optional `work_doi` groups explicit versions or a matching preprint and journal article with the
same long title and ordered byline. The group identifier has no bearing on which link opens. Title
collisions without that evidence keep distinct DOI keys. A DOI-less copy joins by Unicode title only
when the identified records agree on the work.
A FORRT work link alone does not identify the version's date or byline.

### Check an existing index without changing it

Start with a private, complete release copy in `data`. Allow room for two copies of the docstores.
These commands stage the file layout required by `release_data`. Keep reports outside it.

```sh
audit=$(mktemp -d)
stage="$audit/data"
mkdir -p "$stage/indexes" "$stage/lists/resources"
cp -RL data/indexes/open_science_papers data/indexes/forrt_content data/indexes/forrt_pages "$stage/indexes/"
cp data/lists/resources/pub_years.csv data/lists/resources/forrt_sheet1_261028.csv \
   data/lists/resources/forrt_article_list.csv "$stage/lists/resources/"
for name in open_science_papers forrt_content; do
  uv run --frozen python -m scripts.audit_metadata --index "$stage/indexes/$name" --fetch --out "$audit/$name"
done
```

Review both reports before copying any changes. The candidate preserves chunk text, IDs and licences.
Metadata-only staging leaves old embeddings and abstract card text in place. Rebuild for retrieval
evaluation when titles or text changed. After reviewing the candidates, validate the staged copy offline.

```sh
(
  set -e
  for name in open_science_papers forrt_content; do
    cp "$audit/$name/docstore.json" "$stage/indexes/$name/docstore.json"
    uv run --frozen python -m scripts.audit_metadata --index "$stage/indexes/$name" --check --out "$audit/check-$name"
  done
)
```

`--check` exits nonzero for pending changes, remaining citation-like titles or any `review:` decision.
Author names that differ from the registry only in spelling, initials or order are warnings. They are
counted in the output and listed in `review.csv` but do not fail the check. Missing, added or different
authors still fail, and so do nicknames that do not start like the full name (Mike for Michael),
family names that differ by more than a small typo, and lists shortened with "et al.".
A DOI absent from the cache fails this check, even for a clean title. A web page without a DOI can
pass. Check the number of registry matches and review records without DOIs separately. Run
`python3 -m scripts.release_data --data "$stage" > "$audit/release-data.json"` before evaluation.
Restart with a fresh answer cache for evaluation. The cache fingerprint reads the paper docstore's
size and modification time at startup and does not track every FORRT-only change.

## Deploy a new version

1. Run the tests on the commit you deploy: `docker compose exec web python -m pytest -q` (all green).
2. Build and push the image with the commit as tag: `docker build --target app -t <registry>/just-os/web:$(git rev-parse --short HEAD) .` and `docker push …`.
3. Set the new tag in `deploy/kubernetes/just-os.yaml` and `kubectl -n just-os apply -f deploy/kubernetes/just-os.yaml`. The rolling update keeps one pod serving.
4. Check: `kubectl -n just-os get pods` (all ready), `curl https://<host>/up` (`ok`) and `curl https://<host>/ready` (`"status": "ready"`), one question on the forrt.org widget that cites papers, and `https://<host>/eval` gives 404.

## Update the index (new papers, abstract cards, FORRT content)

**FORRT pages and glossary:** `./run forrt-content`, then restart the web container. It rebuilds only when a text changed. Run it weekly once a server is up.

**Papers:** the live index is `data/indexes/open_science_papers`. Build on a copy, never on the live folder:

1. `cp -r data/indexes/open_science_papers data/indexes_other/bge-m3/vs_<YYMMDD>` (keep the old one: it is the rollback).
2. Add what is new, in this order (full text first, so it wins over a card):
   - full texts: `./run curate --csv rows.csv --no-index`, then `python -m scripts.add_to_index data/curation/<YYMMDD>/markdown data/curation/<YYMMDD>/metadata.csv --index data/indexes_other/bge-m3/vs_<YYMMDD>` ([curators.md](curators.md));
   - abstract cards: `python -m scripts.forrt_article_list`, `python -m scripts.build_abstract_cards`, then `add_to_index` with `data/markdown/abstract_cards`.
3. `python -m scripts.fix_index_titles data/indexes_other/bge-m3/vs_<YYMMDD>` (corrected titles of `config/index_corrections.json`).
4. Run the eval on the copy (`python eval/scorecard.py <config with VECTOR_STORE=data/indexes_other/bge-m3/vs_<YYMMDD>> --route open_science`) and compare with the last run ([evaluation.md](evaluation.md)).
5. Copy the folder into the data volume ([deploy/kubernetes/README.md](../deploy/kubernetes/README.md) step 4), set `VECTOR_STORE` in the ConfigMap, apply, `kubectl -n just-os rollout restart deployment/just-os-web`.

Embedding is slow on one CPU core, and the web service sets `OMP_NUM_THREADS=1` for its containers: run `add_to_index` with `DATA_WRITE=rw` set and `-e OMP_NUM_THREADS=8` (`docker compose run --rm -T --no-deps -e OMP_NUM_THREADS=8 -v ./data/processed:/app/data/processed web python -m scripts.add_to_index …`). On one core, 141 full papers (~4,600 chunks) took about 4 hours.

A document whose text turns out to be another work: add its DOI to `exclude` in `config/index_corrections.json` and deploy (no index change needed).

## Roll back

- **Code:** set the previous image tag in the Deployment and apply.
- **Index:** set `VECTOR_STORE` back to the previous folder (still in the data volume) and restart the Deployment.
- **Model:** set `CITATION_MODEL` / `GENERAL_MODEL` in the ConfigMap and restart.

## Rotate a key

1. Make the new key (uniGPT: the uniGPT team; OpenRouter: openrouter.ai, Keys).
2. `kubectl -n just-os create secret generic just-os-keys --from-literal=UNIGPT_API_KEY=… --from-literal=OPENROUTER_API_KEY=… --dry-run=client -o yaml | kubectl -n just-os apply -f -`
3. `kubectl -n just-os rollout restart deployment/just-os-web`, ask one question, then revoke the old key.

Never put a key in the image, in Git or in a team bundle.

## When something is wrong

| Symptom | Look at | Usual cause |
|---|---|---|
| Every answer: "I'm sorry, I encountered an error" | pod logs: `OpenAI API error (… 401 …)` | uniGPT key wrong or expired: rotate it |
| Same, with `429` or time-outs | pod logs | uniGPT busy or over its parallel-request limit; ask the uniGPT team for a higher limit |
| Many questions refused as off-topic | pod logs: `decision` errors | OpenRouter's decision API down; the LLM classifier takes over, less accurate |
| Pods restart | `kubectl describe pod` | out of memory (raise the limit) or the startup probe too short (the model loads for ~1 min) |
| A source shows a wrong title or the wrong paper | the document's DOI | add it to `config/index_corrections.json` |
