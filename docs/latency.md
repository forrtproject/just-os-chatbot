# Investigating slow retrieval

Three of 34 turns exceeded 30 seconds in the [1 January QA session](https://github.com/forrtproject/just-os-chatbot/issues/104). Three testers were active. Re-ranking and the answer cache were off. These examples cannot establish a production percentile or whether a worker had just started.

| Turn | What the original timing shows |
|---|---|
| Direct replication | 53 s in the UI. No server breakdown available from the screenshot. |
| DOI | 31.60 s total. Finding sources took 20.70 s, including 10.77 s of search. The parallel page job ran from 0.03 to 10.65 s. Its page search began at 9.92 s. The trace cannot attribute the 9.93 s outside search to embedding or waiting. Answer generation took 9.53 s. |
| FAIR follow-up | 50.66 s total. Search alone took 43.61 s of the 43.62 s sources span. The parallel page job took 11 ms. Answer generation took 5.32 s. |

## Reading the next trace

Open **Time and cost** on the team chat. Compare start and end times. A child is part of its parent, and the page job can overlap paper retrieval. Adding all bars double-counts work. The chart uses measured search starts because the first consumer of a query vector can create it inside the sources span, before search starts.

- **Query embedding** times the model call. **Embedding wait** measures acquisition of this turn's vector lock, which the paper and page paths share. Reusing a vector makes no second embedding bar.
- **Router FAISS** is the topic check's nearest-neighbour lookup. **Search** on the normal vector path includes the **FAISS** vector store query, document reads, conversion and exclusions. A large difference warrants checking those surrounding operations. The separate **reference match** checks the typed question and rewrite. **Reference chunks** reads and scores the named papers. In exclusive mode the older `search_s` counter covers the reference path including vector resolution.
- **Page queue** measures submission to job start for jobs that run. Wait bars rounding to zero are omitted. Page and atlas fetches include cache access and, for parallel batches, elapsed time for the whole batch. `forrt_wait_s` measures the join on the answer path. Both QA traces rounded it to zero. Work still running at export may lack a completed span.
- **Answer** includes generation. Hover over a timed retrieval row for calling-thread CPU time (`thread_cpu_ms` in the raw trace). Less CPU than elapsed time can reflect scheduling, I/O, locks or native helper threads. It does not identify the cause.
- The trace starts inside `Qualle.get_response`, after worker dispatch and service acquisition. For a long client delay outside this trace, compare client, proxy and worker timestamps if available. The difference also includes transport and request handling. It cannot isolate Gunicorn queue time on its own.

Share only timing fields and counts. The existing raw trace can contain questions, sources and model details. The new timings add no content to logs or cached answers.

## Offline replay

From the root of a CPU checkout with the [CI environment](../.github/workflows/tests.yml) installed, run on Linux with a 150-second process limit.

```sh
PYTHONPATH=. UV_PYTHON=3.12 HF_HUB_OFFLINE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false \
  nice -n 10 timeout 150 uv run --frozen python test/latency_probe.py
```

The [probe](../test/latency_probe.py) runs the three question pairs three times each, first serially and then with three synchronized clients. Each pair starts with empty history. The process and index persist across all turns. Timing starts after the barrier and ends after consuming the response. There is no web worker queue. The first two follow-ups are added examples.

The fixture exercises the chat pipeline, reference lookup, banded router, page search, llama-index and a real float16 FAISS scan at the [historical size](deployment-checklist.md) of 166,449 × 1,024. Only 2,048 synthetic documents can be returned. Distant padding fills the scan. The fixture replays page vectors, forces the papers path, returns 20 hits and keeps seven. It uses one OpenMP thread and skips index exclusions and their extra reads, per-document caps, reference-list filtering, cluster boosting, re-ranking, model inference, stored FORRT content, live page reads and Redis. Rewriting is an identity function and generation returns a fixed citation. The live paper index and BGE-M3 weights were unavailable.

### Local results on 1 January

Milliseconds, nine turns per row. The shared four-core machine had a one-minute load average of 6.05–6.21 during the instrumented run. Other tasks were active. Timing differences across runs cannot be attributed solely to concurrency or tracing.

| Clients | Turn | Total median / max | Search median | FAISS median | Reference match median | Page search median | Mock answer median |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 | First | 83 / 294 | 39 | 38 | 1 | 0 | 6 |
| 1 | Follow-up | 81 / 147 | 37 | 36 | 2 | 0 | 4 |
| 3 | First | 304 / 539 | 122 | 117 | 1 | 0 | 6 |
| 3 | Follow-up | 270 / 538 | 78 | 77 | 2 | 0 | 4 |

No stalls reproduced. Across four runs, 0/144 turns exceeded 30 s and 0/144 exceeded 15 s. With 18 turns per concurrency level the nearest-rank p95 is the maximum. It was 157/223 ms for one/three clients before instrumentation (one-minute load 8.41) and 294/539 ms with instrumentation. A repeat with explicit assertions for seven retained hits and both searches gave 147/176 ms (load 4.50–4.63). After the trace ordering fix, the same probe gave 557/621 ms (load 4.65–5.00). The [15 s p95 target](https://github.com/forrtproject/just-os-chatbot/issues/13) applies to complete answers. These offline figures cannot establish live compliance or justify changing retrieval or provisioning.
