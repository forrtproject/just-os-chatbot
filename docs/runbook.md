# Runbook: running the public bot

For the people who keep JUST-OS running on the University of Münster servers. Setup: [deploy/kubernetes/README.md](../deploy/kubernetes/README.md); why things are as they are: [deployment-checklist.md](deployment-checklist.md).

## Freeze and verify release data

For the standard bge-m3 configuration, run `python3 -m scripts.release_data > release-data.json` on a stable copy **before** evaluation. Keep this file privately with the results, commit, image digest, model revision, provider settings and a backup of that copy. The index and the PDFs are not public release assets. The check covers the three indexes, Atlas files and serving CSVs. It catches changes between copies. It cannot assess source quality or model outputs.

Stage each release in a new, empty data directory or new PVC with the paths from [the deployment guide](../deploy/kubernetes/README.md#4-copy-the-data-and-the-model-once). Use the same checkout and Python 3.12 on the destination.

- With Compose, securely copy the private `release-data.json` from the evaluated build to the project root on the destination alongside `compose.yaml` (see [transfer steps](deploy-contabo.md#3-data-local-from-a-machine-with-the-index)). Run the remaining commands from that directory. Explicitly export `PROD_DATA_DIR` as the absolute path of the staged directory. For a fresh default install use `export PROD_DATA_DIR="$PWD/data"`. Run `python3 -m scripts.release_data --data "${PROD_DATA_DIR:?export the staged absolute path}" --check release-data.json`. After success, persist that same path in the project `.env` and start Compose from this shell. The exported value controls both mounts and overrides any previous value in `.env`.
- On Kubernetes, use the [copy pod instructions](../deploy/kubernetes/README.md#4-copy-the-data-and-the-model-once). The helper mounts the staged PVC at `/data`. Copy the script and fingerprint to `/tmp` on the pod and run `python /tmp/release_data.py --data /data --check /tmp/release-data.json` in it.

Do not switch traffic on any mismatch. Keep the old data and image together until the rollback has been rehearsed.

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

### Check source metadata before release

The bot applies the reviewed `citations` and `forrt_document_links` in [index_corrections.json](../config/index_corrections.json) when reading existing chunks. Set `INDEX_CORRECTIONS_FILE` in the process environment before startup to use a different file. Restart after changes. Its hash is part of the answer cache key. Existing saved answers keep their original citations.

To persist the repairs, run these commands at the repository root on the build host with the source indexes mounted read-only. The commands create fresh copies and never promote them.

```bash
mkdir -p data/indexes_other &&
stage=$(mktemp -d data/indexes_other/metadata.XXXXXX) &&
mkdir -p "$stage/data/indexes" "$stage/data/lists/resources" &&
cp -RL data/indexes/{open_science_papers,forrt_content,forrt_pages} "$stage/data/indexes/" &&
cp data/lists/resources/{pub_years,forrt_sheet1_261028,forrt_article_list}.csv "$stage/data/lists/resources/" &&
python3 -m scripts.fix_index_titles --check "${stage:?}/data/indexes/open_science_papers" "$stage/data/indexes/forrt_content"
```

Exit 1 indicates pending changes. Inspect the reported titles, including any older cluster PDF rules. Other citation-like titles marked `Review (unchanged)` are leads only. Check their identifiers and versions against the original source before adding rules. In the same shell, apply the reviewed changes to the copies and check again.

```bash
python3 -m scripts.fix_index_titles "${stage:?}/data/indexes/open_science_papers" "$stage/data/indexes/forrt_content" &&
python3 -m scripts.fix_index_titles --check "${stage:?}/data/indexes/open_science_papers" "$stage/data/indexes/forrt_content"
```

Expect zero pending changes. The script backs up each changed docstore once per day and leaves chunk text and vectors intact. Repeat the check after a rebuild, including a conversion with `build_open_science` that copies stored chunks.

Move all docstore backups outside the release data directory before fingerprinting the staged copy. The release check hashes every file directly inside each index directory, including old backups copied from the source.

```bash
(
    set -e
    backups=$(mktemp -d "${stage:?}/backups.XXXXXX")
    for name in open_science_papers forrt_content; do
        mkdir "$backups/$name"
        for file in "$stage/data/indexes/$name"/docstore.json.bak-*; do
            if [ -f "$file" ]; then mv "$file" "$backups/$name/"; fi
        done
    done
    python3 -m scripts.release_data --data "$stage/data" > "$stage/release-data.json"
    python3 -m scripts.release_data --data "$stage/data" --check "$stage/release-data.json"
)
```

Keep the backups and fingerprint private. Evaluate the copy in `$stage/data`. Use its `indexes/` and `lists/` directories for the release and verify the destination against `$stage/release-data.json` as described above before promotion.

#### Evidence for [#103](https://github.com/forrtproject/just-os-chatbot/issues/103)

The [FORRT disciplines list](https://github.com/forrtproject/forrtproject.github.io/blob/8fdaf1a5452aa319b822c74a74786e5e000d045e/data/disciplines.json) supplies the three exact citation strings. The corrections use the ordered creators, titles and dates from Crossref. Conflicting DOIs prevent a match. The article list applies them before building abstract cards, `add_to_index` also handles older CSVs, and `get_pub_years` preserves the reviewed years.

- The 2020 [SocArXiv preprint](https://api.crossref.org/works/10.31235/osf.io/pz9jr) and [journal article](https://journals.sagepub.com/doi/10.1177/1609406920976417) have the same Delphi study title and nine authors in the same order. Their name forms and DOIs differ. They share a citation number while each popover links to the cited version. The [2019 two-author paper](https://doi.org/10.1080/08989621.2019.1580147) stays separate.
- [Dowdy, Tincani and Schneider](https://pubmed.ncbi.nlm.nih.gov/32407557/) published the meta-analysis in 2020. The [Crossref record](https://api.crossref.org/works/10.1002/jaba.724) confirms the DOI and title.
- [Rutgers](https://scholarship.libraries.rutgers.edu/esploro/outputs/book/991031550227704646) identifies its copy as Mullen’s [2019 PsyArXiv preprint](https://api.crossref.org/works/10.31234/osf.io/2d7um). Its repository DOI is an accepted alternate. Keep the preprint separate from the revised monograph.
- The local FORRT Markdown importer has only the heading. [FORRT lists version 1](https://forrt.org/publications/) from 2025. [Version 5](https://api.crossref.org/works/10.31222/osf.io/ad2w6_v5) is from 2026 and has a different author order. For this exact unlinked FORRT document, use the [OSF work link](https://osf.io/ad2w6) without assigning a version, author list or year to the local copy.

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
