"""eval/compare_embeddings.py: one API vector per text, in order, and a "Why" for every model on /eval."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
import compare_embeddings as ce  # noqa: E402

from just_os import eval_report  # noqa: E402


def test_every_model_has_a_why_and_its_language_and_price_on_eval():
    assert set(ce.MODELS) <= set(eval_report.EMBEDDING_WHY) and set(ce.MODELS) <= set(eval_report.EMBEDDING_INFO)


def api_model(monkeypatch, replies):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(ce.time, "sleep", lambda s: None)
    model = ce.ApiModel({"name": "baai/bge-m3", "api": True, "query": ""})
    calls = iter(replies)
    model.client = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **k: next(calls)))
    return model


def reply(indexes):
    return SimpleNamespace(usage=None, data=[SimpleNamespace(index=i, embedding=[float(i)]) for i in indexes])


def test_a_short_api_reply_is_retried_and_vectors_keep_the_order_of_the_texts(monkeypatch):
    model = api_model(monkeypatch, [reply([0, 2]), reply([2, 0, 1])])  # first reply drops a text
    assert model._embed(["a", "b", "c"]) == [[0.0], [1.0], [2.0]]


def test_a_reply_that_stays_short_stops_the_run(monkeypatch):
    model = api_model(monkeypatch, [reply([0])] * 6)
    with pytest.raises(RuntimeError):
        model._embed(["a", "b"])
