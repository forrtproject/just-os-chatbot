# Evidence and further reading in chat

A reader asking how to preregister a replication needs methodological guidance. The library can supply it from papers and the stored FORRT content (handbook, glossary). The chat can also offer a link to a FORRT resource after the answer. A reader asking where to find a FORRT template needs the website itself.

These rules are **off by default**; `EVIDENCE_ROUTING=true` turns them on for chat and the end-to-end evaluation. The stored FORRT content (`FORRT_CONTENT_STORE`, `./run forrt-content`) is searched together with the papers.

| Question | Evidence for the answer | If evidence is missing |
| --- | --- | --- |
| Research, replication results, methods or definitions | Papers and stored FORRT content, plus matching replication atlas studies (read live). A named definition can reserve a slot even when semantic search missed it. | Report no sources. |
| FORRT organisation, tools, navigation or events | FORRT pages | Use the configured sheet lookup if the page backend is absent. Otherwise report no sources. |
| Both research and FORRT services | Search both sources once. A stored FORRT page among the passages counts as website evidence. The default combined passage budget is 14,000 characters. | Ask the writer to identify the gap and answer the supported part. Return `metadata.missing_evidence` and skip caching. With neither source, report no sources. |

An explicit DOI still goes through classification. A matched DOI can rescue an off-topic prediction. Mixed answers retain named papers, including title matches. The banded router sends invalid measurements and explicit FORRT mentions to its middle classifier. The separate arena remains a comparison of writers on library passages.

An exact definition can correct a website prediction. Requests to find an entry stay with the website. Exact and semantic glossary matches share the same limit. A forced website evaluation bypasses this correction. The no-check option searches both sources without requiring both to return a result.

For library answers, chat can show up to two **Learn more at FORRT** links. It reuses the question vector to rank local descriptions, skipping posts, newsletters, events, news listings and cited links. The initial minimum score is 0.6. If the vector or index is absent, it skips suggestions. No pages are fetched for suggestions. Clients can render `metadata.suggestions` as a list of titles and URLs. Only the existing source fields participate in citation numbering and follow-up edits.

## Deployment checks

1. Check chapter links, exact definitions and up to three distinct concepts with language preference confined to editions of the same term.
2. Recalibrate the similarity bands on the changed index. Compare the current and proposed policies on the same library and question bank. Keep an unchanged-index baseline to distinguish the effect of indexing from routing.
3. Run the main and FORRT sets, all ten handbook questions and the seven historical mixed cases through chat. Check refusals separately from missing evidence. Review glossary and chapter coverage in both the passages sent and the citations used. Inspect the planning checklist case individually.
4. Review the legacy mixed labels before interpreting route accuracy. Four questions about replication findings alone historically expected a FORRT tool URL as well as research. Keep these comparison cases visible. Score suggested links separately, never as support for a finding. Include genuinely compound questions, missing pages and named papers in manual review.
5. Check source support, selection of useful suggestions, context size and latency on the serving hardware. To restore the earlier routing and automatic website excerpts, set `EVIDENCE_ROUTING=false` and `FORRT_IN_PAPERS=true`. To restore single-entry glossary search too, set `GLOSSARY_BY_CONCEPT=false`. The answer cache separates the policies.

## Comparison of 20 December 2026

`main,forrt,handbook` (182 questions), one run each, `google/gemma-4-31b-it`, same code and indexes. No LLM judge.

| Setting | Refused what it should | hit, main (108) | hit, FORRT (32) | hit, handbook (10) |
| --- | --- | --- | --- | --- |
| current (both flags off) | 23 of 28 | 0.69 | 0.91 | 0.6 |
| `GLOSSARY_BY_CONCEPT=true` | 23 of 28 | 0.68 | 0.88 | 0.5 |
| both flags on | 22 of 28 | 0.66 | 0.84 | 0.6 |

The policy stays off: two off-topic questions (`off03`, `off16`) were answered, "What is Re-SearchTerms?" (`p11`) went to the papers, two tool questions (`new09`, `new66`) went to FORRT pages and lost their papers, and a suggestion appeared on 43 answers without anyone checking its relevance. Replication atlas studies and mixed questions worked. The router is not fully repeatable between runs, so single-question differences can be noise.

