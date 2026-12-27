import json

import httpx
import pytest

from scripts import staging_load

ANSWER = {"status": "complete", "message": "A cited answer", "outcome": "answered",
          "metadata": {"references": [{"title": "Paper", "url": "https://doi.org/10.1234/x"}]}}


@pytest.mark.parametrize("problem", ["", "timeout", "slow"])
def test_load_batch_uses_separate_chats_and_fails_on_errors_or_slow_answers(monkeypatch, problem):
    seen = {}
    if problem == "slow":
        from types import SimpleNamespace
        from threading import local
        clock = local()

        def monotonic():
            clock.now = getattr(clock, "now", 0) + 16
            return clock.now

        monkeypatch.setattr(staging_load, "time", SimpleNamespace(monotonic=monotonic))

    def post(request):
        assert request.url.path == "/chat"
        body = json.loads(request.content)
        seen[body["chat_id"]] = body["message"]
        if problem == "timeout" and body["message"] == staging_load.QUESTIONS[0]:
            raise httpx.ReadTimeout("read")
        return httpx.Response(200, text='{"status":"in-progress"}\n' + json.dumps(ANSWER) + "\n")

    with httpx.Client(transport=httpx.MockTransport(post), base_url="https://stage.invalid") as client:
        report = staging_load.run_batch(client)
    assert len(seen) == report["requests"] == 10
    assert set(seen.values()) == set(staging_load.QUESTIONS)
    assert report["errors"] == int(problem == "timeout")
    assert report["passed"] == (not problem)


def test_load_check_rejects_bad_final_events_and_http_errors():
    for text in ("", "bad", '{"status":"in-progress"}', json.dumps({**ANSWER, "outcome": "error"}),
                 json.dumps({**ANSWER, "metadata": {}})):
        assert staging_load.failure(httpx.Response(200, text=text))
    assert staging_load.failure(httpx.Response(429)) == "HTTP 429"


def test_load_check_requires_usable_citations():
    def check(refs):
        return staging_load.failure(httpx.Response(200, json={**ANSWER, "metadata": {"references": refs}}))

    paper = {"title": "Paper", "authors": "A. Writer", "year": "2020", "url": None}
    assert check([paper]) is None
    for refs in ("paper", {}, [], [None], [{}], [paper, {"title": "Paper"}],
                 [{**paper, "year": "n.d."}], [{**paper, "title": " "}], [{**paper, "authors": "Unknown Author"}]):
        assert check(refs)
    for url in (123, "#", "https://", "https://bad host", "https://bad:port", "javascript:alert(1)"):
        assert check([{**paper, "url": url}])


@pytest.mark.parametrize("body", [None, "not JSON", "null", "[]", "{}", '{"status":"degraded"}'])
def test_failed_preflight_never_sends_chats(monkeypatch, capsys, body):
    def respond(request):
        assert request.method == "GET" and request.url.path == "/ready"
        if body is None:
            raise httpx.ConnectError("unreachable")
        return httpx.Response(200, text=body)

    client = httpx.Client(transport=httpx.MockTransport(respond), base_url="https://stage.invalid")
    monkeypatch.setattr(httpx, "Client", lambda **kw: client)
    monkeypatch.setattr("sys.argv", ["staging_load", "--staging-url", "https://stage.invalid"])
    with pytest.raises(SystemExit) as exc:
        staging_load.main()
    assert exc.value.code == 2
    assert "No chat requests sent" in capsys.readouterr().err
