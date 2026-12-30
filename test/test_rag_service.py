"""just_os/rag_service.py: create_retriever wires SEARCH_MODE to the retriever (#48)."""

from types import SimpleNamespace

from just_os import rag_service


def test_create_retriever_reads_the_docstore_only_for_bm25_and_hybrid(monkeypatch):
    docs = {"n1": SimpleNamespace(get_content=lambda: "open data", node_id="n1"),
            "n2": SimpleNamespace(get_content=lambda: "HARKing", node_id="n2")}
    vector = object()
    index = SimpleNamespace(docstore=SimpleNamespace(docs=docs), as_retriever=lambda similarity_top_k: vector)
    monkeypatch.setattr(rag_service.FaissVectorStore, "from_persist_dir", lambda path: object())
    monkeypatch.setattr(rag_service.StorageContext, "from_defaults", lambda **kwargs: object())
    monkeypatch.setattr(rag_service, "load_index_from_storage", lambda **kwargs: index)
    seen = {}

    def search_retriever(mode, retriever, nodes, top_k, excluded_ids=frozenset()):
        seen[mode] = (retriever, nodes, top_k)
        return mode

    monkeypatch.setattr(rag_service, "search_retriever", search_retriever)
    for mode in ("vector", "bm25", "hybrid"):
        assert rag_service.create_retriever({"VECTOR_STORE": "x", "RETRIEVER_TOP_K": 20, "SEARCH_MODE": mode}, None) == mode
    assert seen["vector"] == (vector, [], 20)
    assert seen["bm25"][1] == list(docs.values()) and seen["hybrid"][1] == list(docs.values())


def test_concurrent_first_requests_load_the_service_once_and_a_failure_is_not_retried_at_once(monkeypatch):
    """Eight requests at start-up: one load (each holds ~4 GB), not eight; a failed load is not repeated by every
    request (an out-of-memory retry storm), only after INIT_RETRY_SECONDS."""
    import threading
    import time

    monkeypatch.setattr(rag_service, "_rag_service_instance", None)
    monkeypatch.setattr(rag_service, "_rag_init_error", None)
    monkeypatch.setattr(rag_service, "_rag_init_failed_at", 0.0)
    calls, gate = [], threading.Event()

    def failing_build(config, chat_manager):
        calls.append(1)
        gate.wait(2)
        raise MemoryError("index too big")

    monkeypatch.setattr(rag_service, "_build_rag_service", failing_build)
    errors = []

    def request():
        try:
            rag_service.create_rag_service({}, object())
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=request) for _ in range(8)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1 and len(errors) == 8
    assert rag_service.rag_status() == (False, "MemoryError: index too big")

    # after INIT_RETRY_SECONDS one caller tries again; a success clears the error
    monkeypatch.setattr(rag_service, "_rag_init_failed_at", time.monotonic() - rag_service.INIT_RETRY_SECONDS - 1)
    service = object()
    monkeypatch.setattr(rag_service, "_build_rag_service", lambda config, chat_manager: calls.append(1) or service)
    assert rag_service.create_rag_service({}, object()) is service
    assert rag_service.create_rag_service({}, object()) is service and len(calls) == 2
    assert rag_service.rag_status() == (True, None)


def test_concurrent_first_requests_share_one_successful_load(monkeypatch):
    import threading

    monkeypatch.setattr(rag_service, "_rag_service_instance", None)
    monkeypatch.setattr(rag_service, "_rag_init_error", None)
    calls, service, gate = [], object(), threading.Event()

    def build(config, chat_manager):
        calls.append(1)
        gate.wait(2)
        return service

    monkeypatch.setattr(rag_service, "_build_rag_service", build)
    got = []
    threads = [threading.Thread(target=lambda: got.append(rag_service.create_rag_service({}, object()))) for _ in range(8)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1 and got == [service] * 8


def test_the_gunicorn_preload_goes_through_the_app(monkeypatch):
    """post_worker_init loads through the app gunicorn loaded, so the service shares its config and chat manager."""
    from types import SimpleNamespace
    from config import gunicorn

    loaded, logged, warmed = [], [], []
    service = SimpleNamespace(warm_up=lambda: warmed.append(1))
    flask_app = SimpleNamespace(get_rag_service=lambda: loaded.append(1) or service)
    worker = SimpleNamespace(wsgi=SimpleNamespace(extensions={"just_os": flask_app}), log=SimpleNamespace(error=logged.append))
    monkeypatch.setattr(rag_service, "create_rag_service", lambda *a, **k: (_ for _ in ()).throw(AssertionError("second config")))
    gunicorn.post_worker_init(worker)
    assert loaded == [1] and warmed == [1] and logged == []  # warm-up: the first visitor does not wait for it
    flask_app.get_rag_service = lambda: None  # the load failed: logged, the worker still starts
    gunicorn.post_worker_init(worker)
    assert logged and "/ready" in logged[0]


def test_the_app_registers_itself_for_the_preload():
    import fakeredis
    from just_os.app import FlaskApp

    flask_app = FlaskApp()
    flask_app.chat_manager.redis = fakeredis.FakeRedis()
    assert flask_app.app.extensions["just_os"] is flask_app


def test_start_up_and_the_first_question_rebuild_the_docstore_nodes_once(tmp_path, monkeypatch):
    """index.docstore.docs rebuilds every node from JSON on each access (166k nodes in the full index): start-up
    reads it once and shares it (retriever exclusions, reference lookup, glossary, excluded FAISS rows, cluster
    centroids); the first question reads it no more."""
    import json

    import faiss
    from llama_index.core import StorageContext, VectorStoreIndex
    from llama_index.core.embeddings import MockEmbedding
    from llama_index.core.schema import TextNode
    from llama_index.core.storage.docstore.keyval_docstore import KVDocumentStore
    from llama_index.vector_stores.faiss import FaissVectorStore

    import numpy as np

    from config.settings import get_config
    from just_os.reference_lookup import match
    from just_os.references import GLOSSARY_TYPE

    embed = MockEmbedding(embed_dim=8)
    nodes = [TextNode(id_="x", text="Another work's text.", metadata={"title": "Wrong file", "doi": "10.1234/excluded"}),
             TextNode(id_="g", text="# Preregistration\nA plan filed in advance.",
                      metadata={"title": "Preregistration", "material_type": GLOSSARY_TYPE, "language": "english"}),
             *(TextNode(id_=f"p{i}", text=f"Chunk {i} on replication.", metadata={"title": f"Paper {i}", "doi": f"10.1234/{i}"})
               for i in range(6))]
    store = FaissVectorStore(faiss_index=faiss.IndexFlatL2(8))
    index = VectorStoreIndex(nodes, storage_context=StorageContext.from_defaults(vector_store=store), embed_model=embed)
    corrections = tmp_path / "corrections.json"
    corrections.write_text(json.dumps({"exclude": {"10.1234/excluded": "another work"}}), encoding="utf-8")
    clusters = tmp_path / "clusters.csv"
    clusters.write_text("title,doi,clusters\nPaper 1,10.1234/1,Research Integrity\n", encoding="utf-8")

    reads = []
    original = KVDocumentStore.docs

    def counted(self):
        reads.append(1)
        return original.fget(self)

    monkeypatch.setattr(KVDocumentStore, "docs", property(counted))
    monkeypatch.setattr(rag_service, "create_embedding_model", lambda config: embed)
    monkeypatch.setattr(rag_service, "load_index", lambda config, embed_model: index)
    config = get_config()
    config.update(INDEX_CORRECTIONS_FILE=str(corrections), CLUSTERS_FILE=str(clusters), CLUSTER_BOOST=0.02,
                  REFERENCE_LOOKUP=True, SEARCH_MODE="vector", FORRT_PAGES=False, DECISION_ROUTER=False,
                  ANSWER_CACHE_TTL=0, RERANK=False, VERIFY_CITATIONS=False, FORRT_LOOKUP=False, FORRT_CONTENT_STORE="")  # whatever the shell sets
    rag = rag_service._build_rag_service(config, SimpleNamespace())
    assert len(reads) == 1
    assert rag.excluded_rows(None) == {0}  # built at start-up: FAISS row of the excluded document
    assert list(rag.document_retriever.glossary_terms) == ["preregistration"]
    assert np.linalg.norm(rag.document_retriever.cluster_boost.centroids, axis=1).max() > 0.99  # Paper 1's cluster
    rag.similarities("How do I replicate a study?")  # topic check: nearest paper chunk, minus excluded rows
    found, _ = match("What does 10.1234/1 show?", rag.references.papers)
    assert [n.node.node_id for n in rag.references.chunks("q", found, 7)] == ["p1"]  # paper named by DOI
    assert len(reads) == 1  # the first question reads no node table


def test_release_inputs_fail_before_loading_models(monkeypatch, tmp_path):
    import pytest

    from config.settings import get_config

    config = get_config()
    config.update(REQUIRE_RELEASE_INPUTS=True, LLM_API_KEY="missing-UNIGPT_API_KEY", DECISION_API_KEY="test")
    monkeypatch.setattr(rag_service, "create_embedding_model", lambda config: pytest.fail("should not load"))
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        rag_service._build_rag_service(config, object())
    config.update(LLM_API_KEY="test", DECISION_API_KEY=" ")
    with pytest.raises(ValueError, match="DECISION_API_KEY"):
        rag_service._build_rag_service(config, object())
    corrections = tmp_path / "corrections.json"
    corrections.write_text("{}")
    config.update(DECISION_API_KEY="test", INDEX_CORRECTIONS_FILE=str(corrections))
    with pytest.raises(ValueError, match="exclusions"):
        rag_service._build_rag_service(config, object())


    corrections.write_text('{"exclude": {}}')
    years, clusters = tmp_path / "years.csv", tmp_path / "clusters.csv"
    config.update(PUB_YEARS_FILE=years, CLUSTERS_FILE=clusters)
    clusters.write_text("")
    for bad in ("", "doi,year\n", "doi,date\n10.1234/x,2020", "doi,year\ninvalid,2020",
                "doi,year\n10.1234/x,2020\n10.1234/y,xyz"):
        years.write_text(bad)
        with pytest.raises(ValueError, match="PUB_YEARS_FILE"):
            rag_service._build_rag_service(config, object())
    for year in (2020, 2021):
        years.write_text(f"doi,year\n10.1234/x,2020\nhttps://doi.org/10.1234/X,{year}\n")
        with pytest.raises(ValueError, match="Duplicate DOI in PUB_YEARS_FILE row 3"):
            rag_service._build_rag_service(config, object())
    years.write_text("doi,year\n10.1234/x,2020\n")
    with pytest.raises(ValueError, match="CLUSTERS_FILE"):
        rag_service._build_rag_service(config, object())
    clusters.write_text("doi,clusters\n10.1234/x,Research Integrity\n")
    rag_service.check_release_inputs(config)


def test_release_requires_the_full_retrieval_service(tmp_path):
    import numpy as np
    import pytest

    from just_os.manifest import write_manifest

    content, pages = tmp_path / "content", tmp_path / "pages"
    content.mkdir()
    pages.mkdir()
    config = dict(FORRT_CONTENT_STORE=content, FORRT_PAGES_DIR=pages, EMBEDDING_MODEL="test",
                  ATLAS_MAX_PAGES=2, CLUSTER_BOOST=0.02)
    write_manifest(content, "test", 4, vector_count=1)
    write_manifest(pages, "test", 4, vector_count=2)
    centers = np.ones((len(rag_service.CLUSTERS), 4))
    service = SimpleNamespace(forrt_content=SimpleNamespace(pages=[1], nodes=[1], atlas=[1]),
                              forrt_pages=SimpleNamespace(records=[1, 2]), client_manager=SimpleNamespace(client=object()),
                              document_retriever=SimpleNamespace(cluster_boost=SimpleNamespace(table={1: 1}, centroids=centers)))
    rag_service.check_release_service(config, service)
    for invalid in (0, np.nan):
        centers[-1] = invalid
        with pytest.raises(ValueError, match="centroids"):
            rag_service.check_release_service(config, service)
    centers[-1] = 1
    for key, directory in (("FORRT_CONTENT_STORE", pages), ("FORRT_PAGES_DIR", content)):
        with pytest.raises(ValueError, match=key):
            rag_service.check_release_service({**config, key: directory}, service)
    for obj, field in ((service, "forrt_content"), (service.forrt_content, "atlas"), (service, "forrt_pages"),
                       (service.document_retriever, "cluster_boost"), (service.client_manager, "client")):
        old = getattr(obj, field)
        setattr(obj, field, None)
        with pytest.raises(ValueError):
            rag_service.check_release_service(config, service)
        setattr(obj, field, old)
    with pytest.raises(ValueError, match="count"):
        rag_service.check_release_index(config, "FORRT_CONTENT_STORE", 2)
