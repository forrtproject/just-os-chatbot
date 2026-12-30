import os
import warnings
from typing import Dict, Any

# Default configuration values
DEFAULT_CONFIG: Dict[str, Any] = {
    # Chunking settings
    "CHUNK_SIZE": 350,
    # LLM settings: any OpenAI-compatible API. Default is OpenRouter.
    # OpenScholar runs only on the RUG gateway: set BASE_URL=https://llm.hpc.rug.nl/,
    # LLM_API_KEY=<RUG key>, CITATION_MODEL=openscholar, GENERAL_MODEL=default-chat
    "BASE_URL": "https://openrouter.ai/api/v1",
    # Explicit answer-model key; when unset, OpenAIClientManager falls back to OPENROUTER_API_KEY
    # only when BASE_URL has OpenRouter's origin (never sent to uniGPT or another custom host)
    "LLM_API_KEY": None,
    "CITATION_MODEL": "meta-llama/llama-3.1-8b-instruct",
    # Rewrites follow-ups and is the topic check's fallback. Gemma 4 31B since 25 Nov 2026: Llama 3.1 8B copied the
    # previous answer into rewrites (docs/evaluation.md 3.25); web-prod uses the same model on uniGPT
    "GENERAL_MODEL": "google/gemma-4-31b-it",
    # Models that reason by default and can spend the whole MAX_ANSWER_TOKENS cap on hidden thinking
    # (Qwen 3.7 Flash on OpenRouter gave 172 empty answers, eval 13 Nov; DeepSeek-V4-Flash on uniGPT
    # spent all 2,000 tokens on reasoning on 7/10 sample questions). Only listed models get reasoning
    # switched off (OpenRouter: reasoning.enabled=False; vLLM/LiteLLM: chat_template_kwargs.enable_thinking=False).
    # Each model under both names, OpenRouter's and uniGPT's: DeepSeek V4 Flash on OpenRouter reasoned on 7 Dec and
    # wrote shorter answers with fewer citations than the same model on uniGPT (docs/evaluation.md 3.38).
    "NO_REASONING_MODELS": "qwen/qwen3.7-flash,DeepSeek-V4-Flash,deepseek/deepseek-v4-flash,Qwen3.8-27B,qwen/qwen3.8-27b",
    # A failed model call (provider error, time-out or an empty answer) is tried this many more times,
    # with a short pause, before the user sees an error and its Try again button. Not for OpenScholar,
    # whose answers take minutes. All tries share LLM_DEADLINE. With MAX_CONCURRENT_LLM_CALLS a try may first
    # wait for a free slot; a try that gets none within LLM_TIMEOUT ends the retries
    "LLM_RETRIES": 3,
    # Optional OpenRouter chat routing rules. Production always requests ZDR and denies data collection
    # on OpenRouter chat and decision calls, including when this is empty. Additional chat rules control
    # which eligible endpoints can serve the answer and rewrite models.
    # compose.contabo.yaml sets it for Gemma 4 31B (zero data retention, price cap, no OpenInference); the prices in it fit
    # that model only. docs/deploy-contabo.md
    "LLM_PROVIDER_ROUTING": "",
    # Seconds before an LLM call gives up (the answer then shows an error, not a hang)
    "LLM_TIMEOUT": 60,
    # Seconds for all tries of one call (slot waits, requests, pauses, Retry-After), and for the whole answer step
    # (the stream, the call after a failed stream, the citation re-ask), so retries never multiply LLM_TIMEOUT. Each
    # other call (rewrite, topic check; a structured-output fallback is a second call) has its own. Gemma 4 answers
    # took at most 76 s in the eval runs (median 4-7 s), so a healthy answer stays well inside. Not for OpenScholar
    # (OPENSCHOLAR_TIMEOUT)
    "LLM_DEADLINE": 120,
    # LLM calls (answers, rewrites, streams) one process makes at once, across all requests; 0 = no limit. Others wait
    # up to LLM_TIMEOUT for a free slot. Prod sets 2: two pods against uniGPT's 4 parallel requests per key
    "MAX_CONCURRENT_LLM_CALLS": 0,
    # Longest answer in tokens. Without a cap Llama 3.1 8B looped in Kannada and Marathi up to
    # 16k tokens (12 min, eval 12 Nov); English answers stay under ~1k. 0 = no cap
    "MAX_ANSWER_TOKENS": 2000,
    # Self-hosted OpenScholar (OpenAI-compatible). When OPENSCHOLAR_BASE_URL is set,
    # calls for OPENSCHOLAR_MODEL go to that server; all other models stay on BASE_URL.
    "OPENSCHOLAR_BASE_URL": "",
    "OPENSCHOLAR_API_KEY": os.getenv("OPENSCHOLAR_API_KEY"),
    "OPENSCHOLAR_MODEL": "openscholar-8b",
    # Seconds for one OpenScholar answer (the self-hosted CPU server needs minutes)
    "OPENSCHOLAR_TIMEOUT": 600,
    # uniGPT Münster for its own model ids (decisions.UNIGPT_MODELS: DeepSeek-V4-Flash, Qwen3.8-27B) while BASE_URL is
    # elsewhere: uniGPT runs that make the /eval top 10 can then be picked in chat next to the OpenRouter models.
    # Off without a key; when BASE_URL is uniGPT itself (web-prod) every model goes there anyway
    "UNIGPT_BASE_URL": "https://gpt.uni-muenster.de/v1",
    "UNIGPT_API_KEY": os.getenv("UNIGPT_API_KEY"),
    # Multilingual; must match VECTOR_STORE. English-only option: BAAI/bge-small-en-v1.5
    # with data/indexes_other/bge-small-en-v1.5/vs_latest_bge-small-en-v1.5
    "EMBEDDING_MODEL": "BAAI/bge-m3",
    # Local CrossEncoder on CPU; multilingual (bge-reranker-base is English-focused and
    # dropped German/Spanish questions as "no sources", eval 5 Nov)
    "RERANK_MODEL": "BAAI/bge-reranker-v2-m3",
    # CPU threads for the re-ranker (20 chunks: ~25 s with 1 thread, ~13 s with 6); set only with RERANK or
    # VERIFY_CITATIONS, otherwise OMP_NUM_THREADS decides (also for the embedding)
    "RERANK_THREADS": 6,
    # Follow-up questions: "rephrase" (one LLM call makes a stand-alone question), "history" (no
    # rephrase; the earlier turns go into the answer prompt) or "hybrid" (the rephrased question for
    # the topic check and the search; the earlier turns, the question as typed and the rewrite for the
    # answer). hybrid: 92% of follow-ups fully answered on held-out chats, rephrase 87% (docs/evaluation.md 3.16)
    "CONTEXT_METHOD": "hybrid",
    # Check each cited sentence against its source with the re-ranker; mark weak ones
    "VERIFY_CITATIONS": False,
    # A question naming library paper(s) (by DOI, title, or authors/author+year) boosts those papers' chunks into
    # the context (just_os/reference_lookup.py). "boost" merges up to REFERENCE_LOOKUP_SLOTS chunks from the matched
    # paper(s) with normal search so comparisons, criticisms, and follow-up studies stay visible.
    # "exclusive" uses matched papers only for library answers. Mixed answers still use both sources.
    "REFERENCE_LOOKUP": True,
    "REFERENCE_LOOKUP_MODE": "boost",
    "REFERENCE_LOOKUP_SLOTS": 4,
    # Documents whose text is another work ("exclude", never returned by the search) and wrong titles (fixed in the
    # index by scripts/fix_index_titles.py), from the topic map's checks
    "INDEX_CORRECTIONS_FILE": "config/index_corrections.json",
    "VERIFY_MIN_SCORE": 0.1,
    # FORRT lookup mode: route "where/how on FORRT" questions to a search of the FORRT sheet
    "FORRT_LOOKUP": False,
    "FORRT_SHEET_FILE": "data/lists/resources/forrt_sheet1_261028.csv",
    "FORRT_LOOKUP_TOP_K": 5,
    # Decision-model router: one call to a decision model (TypeSafe Jev, Cloudflare Clef or
    # Clef-flash via OpenRouter's decisions API) classifies the question as open_science /
    # forrt / both / neither. Below DECISION_ROUTER_MIN_CONFIDENCE, or when the call fails,
    # the LLM classifier above decides. Models: typesafe/jev-1.14, cloudflare/clef, cloudflare/clef-flash
    "DECISION_ROUTER": True,
    # Default topic check for every question (empty = DECISION_ROUTER as below); one of the keys
    # of ROUTERS in just_os/decisions.py. The chat and arena pages can choose another per question.
    # banded: tied with Jev for the best accuracy and cheaper (docs/evaluation.md 3.17, 3.18)
    "ROUTER": "banded",
    # Cosine router: nearest paper chunk / nearest FORRT page description (bge-m3 cosine);
    # calibrated on eval/questions.jsonl + eval/forrt_questions.jsonl, docs/evaluation.md 3.7
    "COSINE_PAPER_MIN": 0.62,
    "COSINE_PAGE_MIN": 0.51,
    # Banded router (ROUTER=banded): below both LOW → refuse; paper at or above BAND_PAPER_HIGH and
    # page below BAND_PAGE_HIGH → papers; both with no model call. Anything else, including every
    # question close to a FORRT page, → BAND_MIDDLE_ROUTER (a ROUTERS key). Set on held-out questions
    # by eval/tune_bands.py, strictly: an answered off-topic question is the worse error
    # eval/results/bands_261112.csv, docs/evaluation.md 3.11
    "BAND_PAPER_LOW": 0.586,
    "BAND_PAPER_HIGH": 0.701,
    "BAND_PAGE_LOW": 0.461,
    "BAND_PAGE_HIGH": 0.606,
    "BAND_MIDDLE_ROUTER": "jev",
    # Key for the decision models (Jev, Clef; OpenRouter's decisions API): DECISION_API_KEY when set (set but empty
    # means no key). Unset: LLM_API_KEY when BASE_URL has DECISION_URL's origin (scheme, host, port), else
    # OPENROUTER_API_KEY when DECISION_URL is on OpenRouter's origin, else none: a uniGPT key (web-prod) never goes to
    # OpenRouter, and no key goes to another DECISION_URL without an explicit DECISION_API_KEY (decisions.decision_api_key)
    "DECISION_API_KEY": os.getenv("DECISION_API_KEY"),
    "OPENROUTER_API_KEY": os.getenv("OPENROUTER_API_KEY") or None,
    "DECISION_ROUTER_MODEL": "cloudflare/clef-flash",  # best of Jev/Clef/Clef-flash in docs/evaluation.md 3.6
    "DECISION_ROUTER_MIN_CONFIDENCE": 0.5,
    "DECISION_URL": "https://openrouter.ai/api/v1/decisions",
    "DECISION_TIMEOUT": 8,  # seconds; on timeout or error the LLM classifier decides
    # FORRT page router (just_os/forrt_pages.py): "forrt" questions are answered from forrt.org's
    # own pages. Mixed questions need both website and library evidence. Needs the page
    # index from scripts/build_forrt_pages.py in FORRT_PAGES_DIR.
    "FORRT_PAGES": True,
    "FORRT_PAGES_DIR": "data/indexes/forrt_pages",  # in Git (~1 MB); rebuild with scripts/build_forrt_pages.py
    "FORRT_SELECT_MODEL": "cloudflare/clef",  # picks the pages: a decision model, "llm" (GENERAL_MODEL, no OpenRouter) or "search" (#69, evaluation.md 3.39)
    "FORRT_ANSWER_MODEL": "",  # empty = CITATION_MODEL
    "FORRT_DESCRIBE_MODEL": "openai/gpt-oss-20b",  # writes the page descriptions (build script)
    "FORRT_TOP_K": 12,  # candidate pages from the search
    "FORRT_MAX_PAGES": 4,  # pages read for one answer
    # FORRT_IN_PAPERS (default): papers answers also read forrt.org pages that the decision model clearly picks
    # among those scoring >= FORRT_IN_PAPERS_MIN_SCORE (`both` skips the floor; docs/evaluation.md 3.14).
    # EVIDENCE_ROUTING replaces it: only mixed questions read website text, other answers get suggested links.
    "EVIDENCE_ROUTING": False,  # off: the 20 Dec comparison was no better (docs/evidence-routing.md)
    "MIXED_CONTEXT_CHARS": 14000,
    "FORRT_SUGGESTION_MIN_SCORE": 0.6,
    "FORRT_IN_PAPERS": True,
    "FORRT_IN_PAPERS_MIN_SCORE": 0.6,
    "FORRT_IN_PAPERS_MAX_PAGES": 2,
    "FORRT_IN_PAPERS_MAX_CHARS": 3000,  # per page, the parts that best match the question
    "FORRT_IN_PAPERS_TIMEOUT": 10,  # seconds to wait after the paper search; then the papers alone
    "FORRT_DECISION_THRESHOLD": 0.7,  # keep pages with p >= this ...
    "FORRT_DECISION_FLOOR": 0.2,  # ... or, if none, the plausible ones above this; below = not found
    "FORRT_FETCH_TIMEOUT": 6,
    # Daily conditional refresh (ETag / Last-Modified) for static pages; shorter TTL for dynamic/listing pages.
    # Stale-while-revalidate serves cached Markdown immediately while refreshing in the background.
    "FORRT_CACHE_TTL": 86400,
    "FORRT_DYNAMIC_CACHE_TTL": 3600,
    "FORRT_STALE_WHILE_REVALIDATE": True,
    "FORRT_FETCH_DOMAINS": "forrt.org",
    "FORRT_MAX_CHARS_PER_PAGE": 12000,  # a typical long page whole (/about/us/ ~8,400); longer pages are trimmed
    "FORRT_MAX_ANSWER_TOKENS": 2000,  # aligned with MAX_ANSWER_TOKENS so non-English FORRT answers do not truncate
    "FORRT_LISTING_URLS": "https://forrt.org/post/",  # read first for news/event questions
    "FORRT_LEXICAL_WEIGHT": 0.1,
    "FORRT_RECENCY_WEIGHT": 0.1,
    "FORRT_RECENCY_HALF_LIFE": 90,
    "FORRT_EXTRA_URLS_FILE": "config/forrt_extra_urls.txt",  # FORRT project sites missing from the sitemap
    # Answer prompt: "openscholar" (long, made for OpenScholar) or "short" (model-neutral)
    "PROMPT_STYLE": "openscholar",
    # Semantic answer cache: seconds to keep answers (0 = off); reuse if cosine >= limit
    "ANSWER_CACHE_TTL": 0,
    "ANSWER_CACHE_MIN_SIMILARITY": 0.95,
    "ANSWER_CACHE_MAX_ITEMS": 500,
    # Temperature settings
    "TEMPERATURE": 0.3,
    "TEMPERATURE_GENERAL": 0.15,
    # Vector store settings
    # Three vector spaces in data/indexes/: the papers (VECTOR_STORE), the downloaded FORRT content
    # (FORRT_CONTENT_STORE, scripts/build_forrt_content.py) and the forrt.org page links (FORRT_PAGES_DIR).
    # Papers and FORRT content are searched together (just_os/forrt_content.py); empty FORRT_CONTENT_STORE = papers only.
    # Fallback, the single index used until 19 Dec 2026:
    # data/indexes_other/bge-m3/vs_latest_bge-m3_glossary_fp16 with FORRT_CONTENT_STORE empty
    "VECTOR_STORE": "data/indexes/open_science_papers",
    "FORRT_CONTENT_STORE": "data/indexes/forrt_content",
    "RETRIEVER_TOP_K": 20,
    # Replication atlas pages (data/indexes/forrt_content/atlas.json, ./run forrt-content): extra sources next to the
    # papers and FORRT pages when a study's description is at least this close to the question, or its DOI is named
    "ATLAS_MIN_SIMILARITY": 0.6,  # sample questions: matches 0.55-0.72, others mostly below 0.6
    "ATLAS_MAX_PAGES": 2,  # 0 = off
    "ATLAS_MAX_CHARS": 4000,  # per page
    # RANKING SETTINGS
    "MIN_RELEVANCE": 0.1,
    "MAX_CHUNKS": 7,
    # Rank distinct glossary concepts before picking the edition of each. Share MAX_CHUNKS.
    "GLOSSARY_BY_CONCEPT": False,  # off: without the promotion some definitions fall out (docs/data.md)
    "GLOSSARY_MAX_CONCEPTS": 3,
    # Adaptive top-k (N5, #33): keep the re-ranked chunks that score at least ADAPTIVE_TOP_K_RATIO
    # of the best chunk's score, but at least ADAPTIVE_TOP_K_MIN; MAX_CHUNKS stays the maximum
    # and MIN_RELEVANCE / MAX_CHUNKS_PER_DOC still apply. Off: always up to MAX_CHUNKS
    "ADAPTIVE_TOP_K": False,
    "ADAPTIVE_TOP_K_RATIO": 0.5,
    "ADAPTIVE_TOP_K_MIN": 3,
    # At most this many chunks of one paper in the context (0 = no limit), for variety
    "MAX_CHUNKS_PER_DOC": 2,  # 2 since 25 Nov 2026: 4.6 instead of 4.1 papers per answer, same score (evaluation.md 3.23)
    # Search: "vector" (FAISS), "bm25" (keywords) or "hybrid" (both, merged by reciprocal
    # rank fusion); just_os/hybrid.py. Replaces HYBRID_SEARCH=true, now SEARCH_MODE=hybrid
    "SEARCH_MODE": "vector",
    # Re-rank the found chunks with RERANK_MODEL and drop those at or below MIN_RELEVANCE;
    # false keeps the search order and does not load the re-ranker (unless VERIFY_CITATIONS).
    # Off since 14 Nov: plain vector search finds the expected papers more often and saves 15-38 s
    # per question on CPU (docs/evaluation.md 3.17, 3.18)
    "RERANK": False,
    # With RERANK=false: "no sources" when the best vector match of the question has a lower
    # cosine (vector and hybrid search; 0 = no check). 0.55 from docs/evaluation.md 3.4 (#21)
    "MIN_VECTOR_SIMILARITY": 0.55,
    # doi,year table for the reference year (scripts/get_pub_years.py); missing → "n.d."
    "PUB_YEARS_FILE": "data/lists/resources/pub_years.csv",
    # FORRT cluster of each resource (scripts/forrt_article_list.py; just_os/clusters.py)
    "CLUSTERS_FILE": "data/lists/resources/forrt_article_list.csv",
    # Cluster boost (vector search, RERANK=false): when the question is closer to one FORRT cluster's centroid
    # than to the next by CLUSTER_BOOST_MARGIN, that cluster's chunks get CLUSTER_BOOST added to their cosine
    # before the cut to MAX_CHUNKS. 0 = off. On since 26 Nov: hit@7 0.648 -> 0.704, judge support level or better
    # (docs/evaluation.md 3.26); costs ~7 s at start and one more question embedding per search
    "CLUSTER_BOOST": 0.02,
    "CLUSTER_BOOST_MARGIN": 0.02,
    # Leave out reference-list and near-empty chunks (references.is_reference_chunk) before the cut to MAX_CHUNKS;
    # glossary entries and abstract cards are kept. On since 26 Nov: reference-list passages 43 -> 13 of ~900,
    # judge support 0.806 -> 0.823, hit@7 level (docs/evaluation.md 3.28)
    "SKIP_REFERENCE_CHUNKS": True,
    # Redis settings
    "REDIS_HOST": "redis",
    "REDIS_PORT": 6379,
    "REDIS_DB": 0,
    # Seconds to connect to Redis and to wait for one reply (chat memory, rate limiter, /ready). Without it a Redis
    # that stops answering (node lost, paused) blocks requests and probes instead of failing fast
    "REDIS_TIMEOUT": 2,
    # see https://flask-limiter.readthedocs.io/en/stable/configuration.html#ratelimit-string
    # Shared across IPs on /chat. Empty disables the aggregate limit.
    "GLOBAL_CHAT_LIMIT": "",
    "RATE_LIMIT": "100/minute;500/hour;2000/day",
    # Answers being written at once (/chat and /arena/chat), per process; 0 = no limit. An answer holds one of the
    # PYTHON_MAX_THREADS (16) server threads for up to minutes. Per client IP: 429 (people behind one university
    # network share it). All clients together: 503, so threads stay free for the page, /up and /ready
    "MAX_ANSWERS_PER_IP": 3,
    "MAX_ANSWERS": 12,
    # Number of trusted reverse proxies in front of the app (0 = none). Set to 1 behind
    # one proxy, so the rate limit uses the client IP, not the proxy IP. Never set it
    # without a proxy: clients could then fake their IP.
    "PROXY_FIX_X_FOR": 0,
    # CORS settings
    "ALLOWED_ORIGINS": ["https://forrt.org"],
    # Input validation
    "MAX_MESSAGE_LENGTH": 2000,
    "MIN_MESSAGE_LENGTH": 3,
    # Chat settings
    # The chat memory (Redis chat:<chat_id>, also in PROD_MODE): each question as typed and each answer, for
    # follow-ups. Kept MESSAGE_TTL seconds after the chat's last message (1 hour), at most MAX_HISTORY_MESSAGES
    # messages (the newest; a question and its answer are two)
    "MESSAGE_TTL": 3600,
    "MAX_HISTORY_MESSAGES": 20,
    # Debug panel on the built-in chat page: per turn the rewritten question, topic check scores,
    # source scores, step times and model costs. False: no panel, and /chat ignores "debug" requests
    "DEBUG_PANEL": True,
    # Production redirects / to FORRT, disables team pages, chat logs, feedback and debugging.
    # Access logs omit the request URL and IP. Application warnings about questions use only
    # their length. Follow-up context stays in Redis for MESSAGE_TTL (one hour by default).
    "PROD_MODE": False,
    # In PROD_MODE, /test-chat (the chat page with the debug panel) exists only for requests carrying this value in
    # the X-Test-Chat header, which the reverse proxy adds after its password (docs/deploy-contabo.md). Empty: off
    "TEST_CHAT_SECRET": "",
    # The public deployment refuses to start on partial data or missing provider credentials.
    "REQUIRE_RELEASE_INPUTS": False,
    # Require usable citations and retrieved links for library answers in /chat. The team arena
    # compares unfiltered citations. Token-truncated completions are rejected on both paths.
    # Enable during evaluation too, before accepting a release.
    "CHECK_LIBRARY_ANSWERS": False,
    # Arena (page /arena): the user picks models, each answers the same question from the
    # same sources, and the user rates each answer 1-5. Off by default: one LLM call per model.
    # The candidates of docs/evaluation.md 3.3 (all on OpenRouter) + the self-hosted
    # OpenScholar, which is hidden while OPENSCHOLAR_BASE_URL is not set.
    "ARENA_ENABLED": False,
    "ARENA_MODELS": "meta-llama/llama-3.1-8b-instruct,openai/gpt-oss-20b,qwen/qwen3-14b,"
    "qwen/qwen3.7-flash,google/gemma-3-12b-it,google/gemma-3-27b-it,"
    "mistralai/mistral-small-3.2-24b-instruct,openai/gpt-6-luna,deepseek/deepseek-v4-flash,"
    "openscholar-8b",
    # Most models one question may go to (cost and time)
    "ARENA_MAX_MODELS": 10,
    # true: hide the model names until the answers are rated (blind rating)
    "ARENA_BLIND": False,
    # Each rating is also appended here (JSON lines, in Git for the team); empty = Redis only
    "ARENA_RATINGS_FILE": "data/arena/ratings.jsonl",
    # Every arena question with all answers, rated or not (JSON lines); empty = not saved
    "ARENA_ROUNDS_FILE": "data/arena/rounds.jsonl",
    # true: at start-up the answer model (CITATION_MODEL) and the topic check (ROUTER) of chat and arena
    # are the eval winners in EVAL_RESULTS_DIR (eval_report.best_defaults, the /eval summary cards);
    # the settings above stay the fallback when the results cannot decide. A restart picks up new results
    "AUTO_DEFAULTS": False,
    # Page /review (#8): the questions, answers and sources people score (eval/build_review.py); scores
    # were saved as one CSV per reviewer and save in REVIEW_DIR until #54; since then as score rows in SCORES_DIR
    # Page /recommend: anyone on the team pastes DOIs or links of studies to add; one JSON line per study
    # here (time, doi, link_to_resource, note, name); `./run curate --recommendations` looks for an open copy
    # and adds it. Empty = no page. Off in PROD_MODE (a team page)
    "RECOMMENDATIONS_FILE": "data/curation/recommendations.jsonl",
    "REVIEW_ITEMS_FILE": "eval/human_review_items.json",
    "REVIEW_DIR": "data/reviews",
    # #54: answers people and judges score (eval/answers.py) and their score rows (eval/scores.py, the
    # judges, /review), compared on /eval
    "ANSWERS_DIR": "data/answers",
    "SCORES_DIR": "data/scores",
    # Page /eval reads the result CSVs of eval/run.py, eval/classify.py and eval/compare_embeddings.py here
    "EVAL_RESULTS_DIR": "eval/results",
    # Chat page: every answered turn (question, answer, outcome: answered/off_topic/
    # no_sources/error/forrt_lookup/forrt/both) and every Good/Bad feedback are appended here as JSON
    # lines. These paths are tracked for team tests. PROD_MODE disables both file writers.
    "CHAT_LOG_FILE": "data/chats/chats.jsonl",
    "CHAT_FEEDBACK_FILE": "data/chats/feedback.jsonl",
    # Google Drive settings
    "CREDENTIALS_FILE": "credentials.json",
    "GDRIVE_FOLDER_ID": "1EqOxpkb-ksYjRmvSHl1XjULlcPxZINdD",
    "URL_JUST_OS_DB": "https://drive.google.com/uc?id=1eMiimpcwcnVJT6k4PQ9xfz3Udvsejo6V",
    "GDRIVE_AUTHENTICATION_SERVER_PORT": 41813,
}


def env_value(raw: str, default_value: Any) -> Any:
    """An environment string as the type of the default: bool, int, float, list (comma-separated) or str."""
    # bool before int: bool is a subclass of int
    if isinstance(default_value, bool):
        return raw.lower() in ("true", "yes", "1")
    if isinstance(default_value, int):
        return int(raw)
    if isinstance(default_value, float):
        return float(raw)
    if isinstance(default_value, list):
        return [item.strip() for item in raw.split(",") if item.strip()]
    return raw


# Override defaults with environment variables
for key in DEFAULT_CONFIG:
    if os.environ.get(key):
        DEFAULT_CONFIG[key] = env_value(os.environ[key], DEFAULT_CONFIG[key])

if os.environ.get("HYBRID_SEARCH"):
    warnings.warn("HYBRID_SEARCH is no longer read; set SEARCH_MODE=hybrid instead", stacklevel=1)

# Export all configuration values to module level for backward compatibility
for key, value in DEFAULT_CONFIG.items():
    globals()[key] = value


def get_config() -> Dict[str, Any]:
    """Return the current configuration as a dictionary."""
    return {k: v for k, v in DEFAULT_CONFIG.items()}
