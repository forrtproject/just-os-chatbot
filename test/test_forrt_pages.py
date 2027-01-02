"""Decision-model router and FORRT page router (#15, #34): offline, no index or network."""

import contextlib
import json
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
from bs4 import BeautifulSoup

from just_os import decisions, forrt_checks, forrt_pages, qualle
from just_os.forrt_pages import ForrtPages, extract, trim
from test_qualle import CONFIG, completion, make_qualle


# --- extraction


def test_extract_drops_menus_keeps_headings_links_and_meta():
    html = """<html><head><title>Teams | FORRT</title><meta name="description" content="unused"></head><body>
      <nav><a href="/about/">About FORRT</a> Awards Calendar</nav>
      <section><h3>Team Credit</h3><p>Recognise contributions. <a href="https://forrt.slack.com/x">Join Us</a></p></section>
      <footer>footer text</footer></body></html>"""
    page = extract(html, "https://forrt.org/about/teams/")
    assert page["title"] == "Teams"
    assert "### Team Credit" in page["markdown"]
    assert "[Join Us](https://forrt.slack.com/x)" in page["markdown"]
    assert "About FORRT" not in page["markdown"] and "footer text" not in page["markdown"]
    app = extract('<html><head><title>FReD Explorer</title><meta name="description" content="Browse the FORRT '
                  'Replication Database."></head><body><div id="app"></div></body></html>', "https://forrt.org/explorer/")
    assert "Browse the FORRT Replication Database." in app["markdown"]  # JavaScript app: meta description kept


# --- checks in code


def test_links_not_in_the_pages_are_removed_and_citations_cleaned():
    pages = [{"n": 1, "url": "https://forrt.org/about/teams/",
              "excerpt": "Join [Slack](https://join.slack.com/t/forrt/abc). Mail ombuds@forrt.org"}]
    answer = ("Join [Slack](https://join.slack.com/t/forrt/abc) or https://forrt.org/slack. "
              "Mail [ombuds](mailto:ombuds@forrt.org) or [x](mailto:fake@forrt.org) 【1】 [7]")
    text, removed = forrt_checks.strip_unsupported_links(answer, pages)
    text = forrt_checks.clean_citations(text, 1)
    assert removed == ["mailto:fake@forrt.org", "https://forrt.org/slack"]
    assert "(https://join.slack.com/t/forrt/abc)" in text and "mailto:ombuds@forrt.org" in text
    assert "[1]" in text and "[7]" not in text and "【" not in text


def test_past_events_called_upcoming_are_flagged():
    flagged = forrt_checks.past_events_called_upcoming(
        "The upcoming conference takes place 28–30 September 2026. Another is on 3 March 2027 and upcoming.",
        date(2026, 11, 12))
    assert len(flagged) == 1 and "September" in flagged[0]


# --- decision router


def test_decision_route(monkeypatch):
    reply = {"answers": {"route": {"choice": "forrt", "probabilities": {"forrt": 0.9, "open_science": 0.1}}},
             "usage": {"cost": 0.0001}}
    monkeypatch.setattr(decisions.httpx, "post", lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: reply))
    route, p, info = decisions.DecisionClient({"LLM_API_KEY": "k"}).route("cloudflare/clef", "Which teams can I join?")
    assert (route, p, info["cost"]) == ("forrt", 0.9, 0.0001)


def test_unsure_or_failed_decision_falls_back_to_the_llm_classifier():
    q = make_qualle(True, [], [], "unused")
    q.config = {**CONFIG, "DECISION_ROUTER": True, "DECISION_ROUTER_MIN_CONFIDENCE": 0.5}
    q.decisions = SimpleNamespace(route=lambda model, query: ("forrt", 0.3, {}))
    assert q.route("question") == "open_science"  # 0.3 < 0.5: the fallback classifier decides
    q.decisions = SimpleNamespace(route=lambda model, query: ("neither", 0.95, {}))
    assert q.route("weather?") == "off_topic"
    q.decisions = SimpleNamespace(route=lambda model, query: (None, 0.0, {"error": "HTTP 500"}))
    assert q.route("question") == "open_science"


# --- FORRT page router


def make_pages(tmp_path, answers, probs):
    records = [
        {"url": "https://forrt.org/about/teams/", "title": "Teams", "section": "about", "summary": "All FORRT teams",
         "use_when": "join a team", "example_questions": ["Which teams can I join?"]},
        {"url": "https://forrt.org/post/2026-10-presentations/", "title": "FORRT at BTSCON2026", "section": "post",
         "date": (date.today() - timedelta(days=36)).isoformat(), "summary": "talks", "use_when": "", "example_questions": []},
    ]
    (tmp_path / "index.json").write_text(json.dumps(records))
    np.save(tmp_path / "vectors.npy", np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))
    config = {**CONFIG, "FORRT_PAGES_DIR": str(tmp_path), "FORRT_TOP_K": 2}
    client = SimpleNamespace(calls=[], create_chat_completion=None)
    queue = list(answers)

    def chat(**kwargs):
        client.calls.append(kwargs)
        return completion(content=queue.pop(0))

    client.create_chat_completion = chat
    decide = lambda model, state, questions: ({f"page_{i + 1}": {"noul": p} for i, p in enumerate(probs)}, {})  # noqa: E731
    embed = SimpleNamespace(get_query_embedding=lambda q: [1.0, 0.0])
    pages = ForrtPages(config, embed, client, SimpleNamespace(decide=decide))
    pages.http = FakeWeb(LIVE_PAGES)  # pages are always read live: a fake forrt.org
    return pages, client


LIVE_PAGES = {
    "https://forrt.org/about/teams/": "<html><body><main><h3>Team Credit</h3><p>Recognise contributions. "
                                      "<a href='https://forrt.slack.com/x'>Join Us</a></p></main></body></html>",
    "https://forrt.org/post/2026-10-presentations/": "<html><body><main><p>FORRT presented at BTSCON 2026 "
                                                     "(1 October 2026).</p></main></body></html>",
}


class FakeWeb:
    def __init__(self, pages):
        self.pages, self.calls = dict(pages), []

    def get(self, url):
        self.calls.append(url)
        if url not in self.pages:
            raise ConnectionError("forrt.org unreachable")
        return SimpleNamespace(raise_for_status=lambda: None, text=self.pages[url])

    @contextlib.contextmanager
    def stream(self, method, url, timeout=None):
        """httpx.Client.stream: ForrtPages reads the body in pieces (MAX_PAGE_BYTES)."""
        resp = self.get(url)
        body = resp.text.encode("utf-8") if isinstance(resp.text, str) else resp.text
        yield SimpleNamespace(is_redirect=getattr(resp, "is_redirect", False), headers=getattr(resp, "headers", {}),
                              raise_for_status=resp.raise_for_status, encoding="utf-8",
                              iter_bytes=lambda: (body[i:i + 65536] for i in range(0, len(body), 65536)))


def test_forrt_answer_from_the_picked_page(tmp_path):
    pages, client = make_pages(tmp_path, ["Join Team Credit on [Slack](https://forrt.slack.com/x) [1] or forrt.org/slack."],
                               [0.95, 0.1])
    result = pages.answer("Which teams can I join?")
    assert result["found"] and result["trace"]["selected"] == ["https://forrt.org/about/teams/"]
    assert "https://forrt.slack.com/x" in result["text"]
    assert [(s["n"], s["title"], s["url"]) for s in result["sources"]] == [(1, "Teams", "https://forrt.org/about/teams/")]
    assert "Team Credit" in result["sources"][0]["excerpt"]  # the page text the model read (eval/run.py saves it)
    assert "forrt.org/about/teams" not in result["text"]  # the page goes to the Sources box, not the text
    assert "Team Credit" in client.calls[0]["messages"][1]["content"]  # the page text reached the model


def test_a_typical_long_page_reaches_the_model_whole(tmp_path):
    # /about/us/ is ~8,400 characters; with a 6,000 limit the trim kept the blocks sharing words with
    # "When was FORRT founded?" and dropped the History section, which says "initiated", not "founded"
    pages, client = make_pages(tmp_path, ["FORRT was initiated at the 2018 SIPS meeting [1]."], [0.95, 0.1])
    mission = "".join(f"<p>FORRT supports educators who teach open and reproducible science, point {i}. "
                      + "It builds pedagogical infrastructure, community and teaching resources. " * 5 + "</p>"
                      for i in range(20))
    history = ("<h2>History</h2><p>This project was initiated at the 2018 meeting of the Society for the Improvement of "
               "Psychological Science. " + "The initial framework was developed by a working group of researchers. " * 12 + "</p>")
    pages.http.pages["https://forrt.org/about/teams/"] = f"<html><body><main>{mission}{history}</main></body></html>"
    pages.answer("When was FORRT founded?")
    assert "initiated at the 2018 meeting" in client.calls[0]["messages"][1]["content"]


def test_a_huge_list_keeps_the_entry_the_question_asks_about():
    # /contributors/ is ~212,000 characters in one block (a list without blank lines): the trim kept
    # only the intro, so "What has Rohan contributed to FORRT?" got "not found"
    entries = "\n".join(f"- **[Person {i}](https://orcid.org/{i})** contributed to\n  - Project {i} with *Writing*"
                        for i in range(3000))
    target = "- **[Rohan V. Tondlekar](https://orcid.org/x)** contributed to\n  - FLoRA Extractor with *Software*"
    markdown = "FORRT is driven by a large community of contributors.\n\n" + entries.replace(
        "- **[Person 2500]", target + "\n- **[Person 2500]")
    kept = trim(markdown, "What has Rohan contributed to FORRT?", 12000)
    assert len(kept) < 13000 and "Rohan V. Tondlekar" in kept and "FLoRA Extractor" in kept


def test_a_page_cut_in_its_head_stays_within_the_limit():
    # forrt.org/open-research-course/ is 26 MB; read up to MAX_PAGE_BYTES it ends inside <head>, one line of
    # base64 fonts: the always-kept first piece put ~840,000 tokens in the prompt (evaluation.md 3.34)
    junk = "html Open Research <link href=\"data:text/css," + "A%2B" * 300_000
    assert len(trim(junk + "\n\nOpen access raises citations.", "open access citations", 12000)) < 13000
    assert "A%2BA%2B" not in extract(f"<html><body><p>{junk}</p><p>Open access raises citations.</p></body></html>",
                                     "https://forrt.org/x/")["markdown"]


def test_placeholder_citations_are_removed():
    # Llama 3.1 8B wrote "[no specific page number]" after each bullet instead of [1]
    text = forrt_checks.clean_citations("FLoRA Extractor with *Software* [no specific page number]\n* Zotero plugin [1]", 1)
    assert "no specific page number" not in text and "Zotero plugin [1]" in text


def test_nothing_relevant_gives_the_no_sources_message(tmp_path):
    pages, client = make_pages(tmp_path, [], [0.05, 0.02])
    result = pages.answer("Who won the world cup?")
    assert not result["found"] and client.calls == []


def test_cited_list_continuation_keeps_links_without_a_rewrite(tmp_path):
    url = "https://forrt.org/about/teams/"
    pages, client = make_pages(tmp_path, [f"1. Teams:\n\n    See ({url}) [1]."], [0.95, 0.1])
    result = pages.answer("Which teams can I join?")
    assert len(client.calls) == 1 and not result["trace"]["rewrite"]
    assert f"(<{url}>) [1]" in result["text"]


def test_wrong_language_and_stale_dates_get_one_rewrite(tmp_path):
    english = "FORRT presented its work at the Big Team Science Conference, see the Zenodo community for all the talks [1]."
    dutch = "FORRT presenteerde zijn werk op de Big Team Science Conference; alle presentaties staan op Zenodo [1]."
    pages, client = make_pages(tmp_path, [english, dutch], [0.95, 0.9])
    result = pages.answer("Waar kan ik de presentaties van FORRT op de Big Team Science Conference vinden?")
    assert len(client.calls) == 2 and "Dutch" in client.calls[1]["messages"][1]["content"]
    assert result["text"].startswith("FORRT presenteerde")


def test_forrt_route_in_get_response_does_not_call_the_paper_path(tmp_path):
    pages, _ = make_pages(tmp_path, ["See the teams page [1]."], [0.95, 0.1])
    q = make_qualle(True, [], [], "unused")
    q.config = {**CONFIG, "DECISION_ROUTER": True}
    q.decisions = SimpleNamespace(route=lambda model, query: ("forrt", 0.9, {}))
    q.forrt_pages = pages
    q.document_retriever.retrieve_and_rerank = lambda query, *timings: (_ for _ in ()).throw(AssertionError("no paper search"))
    final = list(q.get_response("Which teams can I join?", "chat"))[-1]
    assert final["status"] == "complete" and final["outcome"] == "forrt"
    assert final["metadata"]["references"][0]["url"] == "https://forrt.org/about/teams/"  # in the Sources box
    assert final["metadata"]["sources"] == "[1] Teams. https://forrt.org/about/teams/"


def test_legacy_both_route_adds_forrt_links_to_the_paper_answer(tmp_path):
    from test_qualle import node
    pages, _ = make_pages(tmp_path, [], [0.95, 0.1])
    q = make_qualle(True, [node("Paper")], [node("Paper")], "Answer [0].")
    q.config = {**CONFIG, "DECISION_ROUTER": True}
    q.config["EVIDENCE_ROUTING"] = False
    q.decisions = SimpleNamespace(route=lambda model, query: ("both", 0.8, {}))
    q.forrt_pages = pages
    final = list(q.get_response("How can I learn more about credit with FORRT?", "chat"))[-1]
    refs = final["metadata"]["references"]
    assert final["outcome"] == "both" and "Paper" in final["metadata"]["sources"]
    assert refs[-1]["url"] == "https://forrt.org/about/teams/" and refs[-1]["number"] == len(refs)  # after the papers
    assert "https://forrt.org/about/teams/" in final["metadata"]["sources"]


def test_a_moved_page_is_read_at_its_new_address(tmp_path):
    pages, _ = make_pages(tmp_path, [], [])
    stub = "<html><head><meta http-equiv=refresh content=\"0; url=https://forrt.org/glossary/english/\"></head></html>"
    pages.http = FakeWeb({"https://forrt.org/glossary/": stub,
                          "https://forrt.org/glossary/english/": "<html><body><main><p>Phase 2 is open.</p></main></body></html>"})
    assert pages.fetch("https://forrt.org/glossary/")["markdown"] == "Phase 2 is open."
    pages.records = [{"url": "https://forrt.org/glossary/", "title": "Glossary"},
                     {"url": "https://forrt.org/glossary/english/", "title": "Glossary"}]
    pages.select = lambda question, candidates: pages.records
    pages.retrieve = lambda question: []
    pages.client_manager.create_chat_completion = lambda **kw: completion(content="Phase 2 is open [1].")
    assert [s["url"] for s in pages.answer("How can I contribute to the glossary?")["sources"]] == ["https://forrt.org/glossary/"]


def test_small_talk_gets_the_introduction_without_a_topic_check():
    for text in ["Hello", "hi!", "Who are you?", "Hello, what can you do?", "thanks", "Wer bist du?"]:
        assert qualle.small_talk(text), text
    for text in ["What is open science?", "Hi, what is preregistration?", "Can you help me with my preregistration?",
                 "Who are the FORRT team leads?", "", "?!"]:
        assert not qualle.small_talk(text), text
    q = make_qualle(True, [], [], "unused")
    q.route = lambda *a, **k: (_ for _ in ()).throw(AssertionError("no topic check"))
    final = list(q.get_response("Hello", "chat"))[-1]
    assert final["outcome"] == "small_talk" and "JUST-OS" in final["message"]


def test_pages_are_read_live_cached_and_skipped_when_unreachable(tmp_path):
    pages, _ = make_pages(tmp_path, [], [0.95, 0.1])
    url = "https://forrt.org/about/teams/"
    assert pages.fetch(url)["status"] == "live" and pages.fetch(url)["status"] == "cache"
    assert pages.http.calls == [url]  # the second read came from the in-memory cache
    pages.config = {**pages.config, "FORRT_CACHE_TTL": 0}
    pages.http.pages.clear()  # forrt.org goes down
    got = pages.fetch(url)
    assert got["status"] == "cache (expired)" and "Team Credit" in got["markdown"]
    assert pages.fetch("https://forrt.org/never-fetched/") == {"markdown": "", "status": "failed"}
    assert pages.fetch("https://example.org/page/")["status"] == "failed"  # other domains are never fetched


def test_qualle_class_defaults_keep_the_old_paths():
    assert qualle.Qualle.forrt_pages is None and qualle.Qualle.decisions is None


def test_short_questions_do_not_force_a_guessed_language():
    # lingua read "what is forrt" as Hungarian (confidence 0.07) and the whole answer came out in Hungarian
    assert forrt_checks.question_language("what is forrt") is None
    assert "language of the question" in forrt_checks.language_name(None)
    assert forrt_checks.question_language("Wie kann ich bei FORRT mitmachen?") == "de"
    assert forrt_checks.question_language("我想看之前那个关于元科学AI的在线会议回放") == "zh"


def test_what_is_forrt_is_not_answered_in_hungarian(tmp_path):
    # the FORRT route told the model "write the whole answer in Hungarian" for "what is forrt"
    pages, client = make_pages(tmp_path, ["FORRT is a framework for open and reproducible research training [1]."], [0.95, 0.1])
    pages.answer("what is forrt")
    prompt = client.calls[0]["messages"][0]["content"] + client.calls[0]["messages"][1]["content"]
    assert "Hungarian" not in prompt and "language of the question" in prompt


def test_bare_urls_become_links():
    text = "Join here: https://join.slack.com/t/forrt/x. Or see [Get involved](https://forrt.org/about/get-involved/) or <https://forrt.org/>."
    out = forrt_checks.autolink(text)
    assert "<https://join.slack.com/t/forrt/x>." in out  # the full stop stays outside the link
    assert "[Get involved](https://forrt.org/about/get-involved/)" in out and "<https://forrt.org/>" in out
    assert out.count("<https://forrt.org/>") == 1  # an existing autolink is not wrapped twice
    html = qualle.render_markdown(out)  # what the page gets: sanitized, the link kept
    assert 'href="https://join.slack.com/t/forrt/x"' in html


def test_parenthesized_addresses_and_link_labels_stay_single_links():
    nexus = "https://forrt.org/nexus/"
    wiki = "https://en.wikipedia.org/wiki/Replication_(statistics)"
    text = (f"See ({nexus}), ({wiki}). [Nexus]({nexus}), [{nexus}]({nexus}), "
            f'<{wiki}>, [<{nexus}>]({nexus}) and <a href="{wiki}"><strong>{wiki}</strong></a>.')
    pages = [{"url": nexus, "excerpt": wiki}]
    for source in (text, forrt_checks.autolink(text)):
        checked, removed = forrt_checks.strip_unsupported_links(source, pages, strict=True)
        assert not removed
        soup = BeautifulSoup(qualle.render_markdown(checked), "html.parser")
        assert soup.get_text() == f"See ({nexus}), ({wiki}). Nexus, {nexus}, {wiki}, {nexus} and {wiki}."
        assert [link["href"] for link in soup.select("a")] == [nexus, wiki, nexus, nexus, wiki, nexus, wiki]
        assert soup.select_one("a > strong").text == wiki
        assert not soup.select("a a") and all(link.get_text(strip=True) for link in soup.select("a"))


def test_autolink_leaves_code_and_reference_labels_alone():
    url = "https://forrt.org/nexus/"
    for text in [f"[{url}][1].\n\n[1]: {url}", f"[{url}] [1].\n\n[1]: {url}", f"[{url}].\n\n[{url}]: {url}",
                 f"[{url} [v2]]({url})", f"[Read\n{url}]({url})"]:
        answer = f"Run `curl {url}` or see {text}"
        for draft in (answer, forrt_checks.autolink(answer)):
            checked, removed = forrt_checks.strip_unsupported_links(draft, [{"url": url}], strict=True)
            assert not removed
            soup = BeautifulSoup(qualle.render_markdown(checked), "html.parser")
            assert [a["href"] for a in soup.select("a")] == [url], checked
            assert url in soup.a.text and soup.code.text == f"curl {url}"


def test_forrt_and_mixed_render_allowed_addresses_once(tmp_path):
    from test_evidence_routing import default_chat, respond

    nexus = "https://forrt.org/nexus/"
    osf = "https://osf.io/th254/"
    answer = (f"See ({nexus}) and ({osf}), or [{nexus}]({nexus}). "
              f"Try [plans]({osf}) or <{nexus}>. Exclude (https://example.org/bogus). [1]")
    for route in ("forrt", "both"):
        q = default_chat(tmp_path, route, answer)
        q.forrt_pages, _ = make_pages(tmp_path, [answer], [0.95, 0.1])
        q.forrt_pages.http.pages["https://forrt.org/about/teams/"] = (
            f"<html><body><main><p>Join a team. Visit {nexus} or {osf} for teaching material.</p></main></body></html>")
        final, _ = respond(q, "Which teams can I join?")
        assert final["outcome"] == route
        soup = BeautifulSoup(final["message"], "html.parser")
        links = soup.select("a:not(.reference-link)")
        assert [(a["href"], a.text) for a in links] == [
            (nexus, nexus), (osf, osf), (nexus, nexus), (osf, "plans"), (nexus, nexus)]
        assert len(soup.select("a.reference-link")) == 1
        assert "bogus" not in final["message"]


def test_book_chapter_urls_keep_their_html_ending():
    """forrt.org/replication-handbook/planning.html/ is a 404: the index must keep the file URL."""
    from scripts.build_forrt_pages import norm_url

    assert norm_url("https://forrt.org/replication-handbook/planning.html") == "https://forrt.org/replication-handbook/planning.html"
    assert norm_url("https://forrt.org/replication-handbook/index.html") == "https://forrt.org/replication-handbook/"
    assert norm_url("/replication-hub#x") == "https://forrt.org/replication-hub/"


# --- FORRT_IN_PAPERS: forrt.org pages next to the papers


def test_extra_sources_need_a_close_page_and_a_clear_yes(tmp_path):
    pages, _ = make_pages(tmp_path, [], [0.95, 0.1])
    found = pages.extra_sources("Which teams can I join?", min_score=0.5)
    assert [p["url"] for p in found] == ["https://forrt.org/about/teams/"] and "Team Credit" in found[0]["text"]
    asked = []
    pages.decisions = SimpleNamespace(decide=lambda *a: asked.append(a) or ({}, {}))
    assert pages.extra_sources("Which teams can I join?", min_score=5.0) == [] and not asked  # no close page: no call
    for answers in ({"page_1": {"noul": 0.5}, "page_2": {"noul": 0.3}}, None):  # unsure or failed: nothing added
        pages.decisions = SimpleNamespace(decide=lambda *a, answers=answers: (answers, {}))
        assert pages.extra_sources("Which teams can I join?", min_score=0.0) == []


def forrt_in_papers_qualle(tmp_path, route, answer="Join a team [1] and read the paper [0]."):
    from test_qualle import node
    pages, _ = make_pages(tmp_path, [], [0.95, 0.1])
    q = make_qualle(True, [node("Paper")], [node("Paper")], answer)
    # Fixture for the old FORRT_IN_PAPERS behaviour, also used to compare eval records.
    q.config = {**CONFIG, "DECISION_ROUTER": True, "EVIDENCE_ROUTING": False,
                "FORRT_IN_PAPERS": True, "FORRT_IN_PAPERS_MIN_SCORE": 0.5}
    q.decisions = SimpleNamespace(route=lambda model, query: (route, 0.9, {}))
    q.forrt_pages = pages
    return q


def test_legacy_papers_route_reads_a_matching_forrt_page_next_to_the_papers(tmp_path):
    q = forrt_in_papers_qualle(tmp_path, "open_science")
    final = list(q.get_response("Which teams can I join?", "chat"))[-1]
    prompt = q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert "[0] Title: Paper" in prompt and "[1] Title: Teams" in prompt and "Team Credit" in prompt
    urls = [r["url"] for r in final["metadata"]["references"]]
    assert final["outcome"] == "answered" and "https://forrt.org/about/teams/" in urls and "https://x" in urls
    q.config = {**q.config, "FORRT_IN_PAPERS": False}  # off: the papers alone
    q.forrt_pages.extra_sources = lambda *a: (_ for _ in ()).throw(AssertionError("not asked"))
    list(q.get_response("Which teams can I join?", "chat2"))


def test_both_route_reads_the_forrt_page_instead_of_only_linking_it(tmp_path):
    q = forrt_in_papers_qualle(tmp_path, "both")
    final = list(q.get_response("Which teams can I join?", "chat"))[-1]
    assert "Team Credit" in q.response_generator.client_manager.calls[0]["messages"][-1]["content"]  # the page was read
    urls = [r["url"] for r in final["metadata"]["references"]]
    assert urls.count("https://forrt.org/about/teams/") == 1  # and cited once, not linked again


def test_decision_models_keep_their_own_key_when_answers_go_elsewhere():
    key = lambda **config: decisions.DecisionClient(config).api_key  # noqa: E731
    unigpt = "https://gpt.uni-muenster.de/v1"
    assert key(LLM_API_KEY="unigpt", DECISION_API_KEY="openrouter", BASE_URL=unigpt) == "openrouter"  # set
    assert key(LLM_API_KEY="openrouter", DECISION_API_KEY="") == ""  # set but empty: never another key
    assert key(LLM_API_KEY="unigpt", DECISION_API_KEY="", BASE_URL=unigpt) == ""
    # unset: the answer key only when the answers go to the decisions API's host (OpenRouter by default)
    assert key(LLM_API_KEY="openrouter") == "openrouter"
    assert key(LLM_API_KEY="openrouter", DECISION_API_KEY=None, BASE_URL="https://openrouter.ai/api/v1") == "openrouter"
    assert key(LLM_API_KEY="unigpt", BASE_URL=unigpt) == ""  # a uniGPT key is never sent to OpenRouter
    assert key(LLM_API_KEY="unigpt", DECISION_API_KEY=None, BASE_URL=unigpt) == ""
    assert key(LLM_API_KEY="rug", BASE_URL="https://openrouter.ai.evil.example/v1") == ""  # hostname, not a prefix


def test_auto_selected_decision_keys_are_bound_to_the_full_origin():
    key = lambda **config: decisions.decision_api_key(config, config.pop("url", decisions.DEFAULT_DECISION_URL))  # noqa: E731
    openrouter = "https://openrouter.ai/api/v1"
    # same origin: the answer key may go along (an explicit :443 is the default port)
    assert key(LLM_API_KEY="or", BASE_URL=openrouter) == "or"
    assert key(LLM_API_KEY="or", BASE_URL="https://openrouter.ai:443/api/v1") == "or"
    assert key(LLM_API_KEY="or", BASE_URL="https://OpenRouter.ai/api/v1", url="https://openrouter.ai:443/api/alpha/decisions") == "or"
    # same host, another scheme or port: another origin, no key
    assert key(LLM_API_KEY="or", BASE_URL=openrouter, url="http://openrouter.ai/api/alpha/decisions") == ""
    assert key(LLM_API_KEY="or", BASE_URL=openrouter, url="https://openrouter.ai:8443/api/alpha/decisions") == ""
    assert key(LLM_API_KEY="local", BASE_URL="http://llm.example:8080/v1", url="http://llm.example:9090/decide") == ""
    # the auto-sourced OpenRouter key only for OpenRouter's own decisions origin; also when the answer model is on
    # OpenRouter without LLM_API_KEY (the dev default: Jev and Clef had sent "Bearer " and always failed, #69)
    assert key(OPENROUTER_API_KEY="or") == "or" == key(OPENROUTER_API_KEY="or", BASE_URL=openrouter)
    assert key(OPENROUTER_API_KEY="or", BASE_URL=openrouter, url="http://openrouter.ai/api/alpha/decisions") == ""
    assert key(OPENROUTER_API_KEY="or", BASE_URL="https://gpt.uni-muenster.de/v1") == "or"
    assert key(OPENROUTER_API_KEY="or", BASE_URL="https://gpt.uni-muenster.de/v1", url="https://decide.example/api") == ""
    assert key(OPENROUTER_API_KEY="or", url="http://openrouter.ai/api/alpha/decisions") == ""
    # cross-origin needs an explicit DECISION_API_KEY; a bad URL gets nothing
    assert key(DECISION_API_KEY="explicit", OPENROUTER_API_KEY="or", url="https://decide.example/api") == "explicit"
    assert key(LLM_API_KEY="or", OPENROUTER_API_KEY="or", url="https://openrouter.ai:99999/x") == ""
    assert key(LLM_API_KEY="or", BASE_URL="ftp://openrouter.ai/", url="ftp://openrouter.ai/") == ""


def test_the_decision_call_never_carries_the_unigpt_key(monkeypatch):
    sent = []
    monkeypatch.setattr(decisions.httpx, "post", lambda url, **k: sent.append((url, k["headers"])) or SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"answers": {}}))
    decisions.DecisionClient({"LLM_API_KEY": "unigpt-secret", "BASE_URL": "https://gpt.uni-muenster.de/v1"}).decide(
        "cloudflare/clef", "state", {})
    assert sent and "unigpt-secret" not in sent[0][1]["Authorization"]


class RedirectWeb(FakeWeb):
    """FakeWeb with HTTP redirects: redirects maps a URL to its Location header."""

    def __init__(self, pages, redirects):
        super().__init__(pages)
        self.redirects = redirects

    def get(self, url):
        if url in self.redirects:
            self.calls.append(url)
            return SimpleNamespace(is_redirect=True, headers={"location": self.redirects[url]}, raise_for_status=lambda: None, text="")
        return super().get(url)


def test_redirects_are_followed_only_within_the_allowed_domains(tmp_path):
    pages, _ = make_pages(tmp_path, [], [])
    page = "<html><body><main><p>Phase 2 is open.</p></main></body></html>"
    # a redirect within forrt.org (relative Location) is read at its new address
    pages.http = RedirectWeb({"https://forrt.org/glossary/english/": page}, {"https://forrt.org/glossary/": "/glossary/english/"})
    assert pages.fetch("https://forrt.org/glossary/")["markdown"] == "Phase 2 is open."
    # a redirect to another site, or to a non-http scheme, is never requested
    for location in ("https://evil.example/steal", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd",
                     "https://forrt.org.evil.example/"):
        pages.cache.clear()
        pages.http = RedirectWeb({location: page}, {"https://forrt.org/moved/": location})
        assert pages.fetch("https://forrt.org/moved/") == {"markdown": "", "status": "failed"}
        assert pages.http.calls == ["https://forrt.org/moved/"]
    # a later hop leaving forrt.org is caught too
    pages.http = RedirectWeb({"https://evil.example/": page}, {"https://forrt.org/a/": "https://forrt.org/b/",
                                                              "https://forrt.org/b/": "https://evil.example/"})
    assert pages.fetch("https://forrt.org/a/")["status"] == "failed" and "https://evil.example/" not in pages.http.calls
    # a redirect loop ends after MAX_REDIRECTS hops
    pages.http = RedirectWeb({}, {"https://forrt.org/loop/": "https://forrt.org/loop/"})
    assert pages.fetch("https://forrt.org/loop/")["status"] == "failed"
    assert len(pages.http.calls) == forrt_pages.MAX_REDIRECTS + 1
    # a meta-refresh stub pointing off-site is not followed
    stub = "<html><head><meta http-equiv=refresh content=\"0; url=https://evil.example/\"></head><body><main><p>Moved.</p></main></body></html>"
    pages.http = FakeWeb({"https://forrt.org/stub/": stub, "https://evil.example/": page})
    assert pages.fetch("https://forrt.org/stub/")["markdown"] == "Moved." and pages.http.calls == ["https://forrt.org/stub/"]


def test_the_live_client_does_not_follow_redirects_by_itself(tmp_path):
    pages, _ = make_pages(tmp_path, [], [])
    live = ForrtPages(pages.config, pages.embed_model, pages.client_manager, pages.decisions)
    assert live.http.follow_redirects is False  # ForrtPages.get checks every hop instead


def test_settings_tell_an_unset_decision_key_from_an_empty_one():
    """config/settings.py: DECISION_API_KEY set (even empty) wins; an empty OPENROUTER_API_KEY counts as unset, so the
    same-host fallback in decisions.decision_api_key still applies."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent

    def key(**env):
        clean = {k: v for k, v in os.environ.items() if k not in ("DECISION_API_KEY", "OPENROUTER_API_KEY")}
        out = subprocess.run([sys.executable, "-c", "from config.settings import DEFAULT_CONFIG as c; print(repr(c['DECISION_API_KEY']))"],
                             cwd=root, env={**clean, "PYTHONPATH": str(root), **env}, capture_output=True, text=True, check=True)
        return out.stdout.strip()

    assert key() == "None"
    assert key(OPENROUTER_API_KEY="") == "None"
    # the OpenRouter key is not folded into DECISION_API_KEY: it stays an auto-sourced key, bound to OpenRouter's origin
    assert key(OPENROUTER_API_KEY="or-key") == "None"
    assert key(OPENROUTER_API_KEY="or-key", DECISION_API_KEY="dec-key") == "'dec-key'"
    assert key(OPENROUTER_API_KEY="or-key", DECISION_API_KEY="") == "''"



def mock_http(handler):
    import httpx

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_a_page_body_is_read_only_up_to_the_byte_cap(tmp_path):
    import httpx

    pages, _ = make_pages(tmp_path, [], [])
    served = {}

    def handler(request):
        body = b"<html><body><main><p>Start of a huge page.</p><!--" + b"x" * (3 * 1024 * 1024) + b"--></main></body></html>"
        served["bytes"] = len(body)

        def pieces():
            for i in range(0, len(body), 65536):
                served["read"] = i + 65536
                yield body[i:i + 65536]

        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=pieces())

    pages.http = mock_http(handler)
    text, final = pages.get("https://forrt.org/huge/", deadline=forrt_pages.time.monotonic() + 6)
    assert final == "https://forrt.org/huge/" and text.startswith("<html>")
    assert len(text.encode("utf-8")) == forrt_pages.MAX_PAGE_BYTES < served["bytes"]
    assert served["read"] <= forrt_pages.MAX_PAGE_BYTES + 65536  # the rest was never downloaded
    assert "Start of a huge page." in pages.fetch("https://forrt.org/huge/")["markdown"]


def test_redirects_and_the_refresh_hop_share_one_fetch_deadline(tmp_path, monkeypatch):
    import httpx

    pages, _ = make_pages(tmp_path, [], [])
    pages.config = {**pages.config, "FORRT_FETCH_TIMEOUT": 6}
    clock = {"now": 100.0}
    monkeypatch.setattr(forrt_pages.time, "monotonic", lambda: clock["now"])
    requested, timeouts = [], []

    def handler(request):  # every hop takes 4 s; each redirects to the next page
        requested.append(str(request.url))
        timeouts.append(request.extensions["timeout"]["read"])
        clock["now"] += 4
        return httpx.Response(302, headers={"location": f"/hop{len(requested)}/"})

    pages.http = mock_http(handler)
    assert pages.fetch("https://forrt.org/start/") == {"markdown": "", "status": "failed"}
    assert len(requested) == 2  # 0 s and 4 s; the third hop would start after the 6 s: not requested
    assert timeouts == [6, 2]  # each hop gets only the time left

    # a meta-refresh stub counts against the same deadline
    stub = "<html><head><meta http-equiv=refresh content=\"0; url=https://forrt.org/real/\"></head></html>"
    requested.clear()
    clock["now"] = 200.0

    def slow_stub(request):
        requested.append(str(request.url))
        clock["now"] += 7  # the stub alone used up the deadline
        return httpx.Response(200, html=stub)

    pages.http = mock_http(slow_stub)
    pages.cache.clear()
    assert pages.fetch("https://forrt.org/stub/")["status"] == "failed" and requested == ["https://forrt.org/stub/"]


def test_forrt_pages_stream_answer_max_tokens_history_and_cache(tmp_path):
    pages, client = make_pages(tmp_path, ["Fallback answer [1]."], [0.95, 0.1])
    stream_calls = []

    def stream_chat(**kwargs):
        stream_calls.append(kwargs)
        yield "Join Team Credit "
        yield "on [Slack](https://forrt.slack.com/x) [1] or https://forrt.org/fake."

    client.stream_chat_completion = stream_chat
    q = make_qualle(True, [], [], "unused")
    q.config = {**CONFIG, "DECISION_ROUTER": True}
    q.decisions = SimpleNamespace(route=lambda model, query: ("forrt", 0.9, {}))
    q.forrt_pages = pages
    stored = []
    q.answer_cache = SimpleNamespace(lookup=lambda *a, **k: None, store=lambda *a, **k: stored.append(a))

    events = list(q.get_response("Which teams can I join?", "chat", stream=True))
    partials = [e["delta"] for e in events if e["status"] == "partial"]
    final = events[-1]
    assert partials == ["Join Team Credit ", "on [Slack](https://forrt.slack.com/x) [1] or https://forrt.org/fake."]
    assert final["outcome"] == "forrt"
    assert "forrt.org/fake" not in final["message"]  # post-checks stripped unsupported URL
    assert stream_calls[0]["max_tokens"] == 2000  # aligned with MAX_ANSWER_TOKENS
    assert len(stored) == 1  # first-turn FORRT answer written to AnswerCache

    # Empty stream falls back cleanly to non-streamed _chat, and history reaches the model
    client.stream_chat_completion = lambda **kw: iter(())
    history = [{"role": "user", "content": "What is FORRT?"}, {"role": "assistant", "content": "A community."}]
    ev2 = list(pages.stream_answer("Which teams?", history=history))
    assert ev2[-1]["result"]["text"] == "Fallback answer [1]."
    assert client.calls[-1]["messages"][1:3] == history


def test_forrt_pages_stream_error_fallback_and_concurrency_isolation(tmp_path):
    pages, _ = make_pages(tmp_path, [], [0.95, 0.1])
    fallback_calls = []

    def _chunk(text, finish=None):
        return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text), finish_reason=finish)])

    class _Stream:  # the SDK stream: iterable and a context manager (qualle closes it)
        def __init__(self, gen):
            self.gen = gen

        def __enter__(self):
            return self.gen

        def __exit__(self, *exc):
            return False

    def _failing_stream():
        yield _chunk("Truncated start ")
        raise RuntimeError("stream interrupted")

    def _good_stream():
        yield _chunk("Good start ")
        yield _chunk("and finish [1].", "stop")

    streams = iter([_failing_stream(), _good_stream(), _failing_stream()])

    def fake_create(**kwargs):
        if kwargs.get("stream"):
            return _Stream(next(streams))
        fallback_calls.append(kwargs)
        return completion(content="Complete fallback answer [1].")

    manager = qualle.OpenAIClientManager.__new__(qualle.OpenAIClientManager)
    manager.config = {**CONFIG, "LLM_RETRIES": 0}
    manager.openscholar_client = None
    manager.client = SimpleNamespace(
        base_url="https://example.test",
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)),
    )
    pages.client_manager = manager

    # 1. Mid-stream exception discards partial output and falls back to non-streamed _chat
    ev_fail = list(pages.stream_answer("Which teams can I join?"))
    assert [e["delta"] for e in ev_fail if e["status"] == "partial"] == ["Truncated start "]
    assert ev_fail[-1]["result"]["text"] == "Complete fallback answer [1]."
    assert len(fallback_calls) == 1

    # 2. Interleaved streams on one shared OpenAIClientManager keep per-invocation error state isolated
    gen_ok = pages.stream_answer("Which teams can I join?")
    gen_err = pages.stream_answer("Which teams can I join?")
    assert next(gen_ok) == {"status": "partial", "delta": "Good start "}
    err_events = list(gen_err)
    assert err_events[-1]["result"]["text"] == "Complete fallback answer [1]."
    assert len(fallback_calls) == 2

    ok_rest = list(gen_ok)
    assert [e["delta"] for e in ok_rest if e["status"] == "partial"] == ["and finish [1]."]
    assert ok_rest[-1]["result"]["text"] == "Good start and finish [1]."
    assert len(fallback_calls) == 2  # the healthy stream did not spuriously fall back


def test_forrt_pages_conditional_304_freshness_ttl_and_refresh_stale(tmp_path):
    pages, _ = make_pages(tmp_path, [], [0.95, 0.1])
    pages._freshness["https://forrt.org/post/2026-10-presentations/"] = "changes_often"
    assert pages._ttl_for("https://forrt.org/about/teams/") == 86400
    assert pages._ttl_for("https://forrt.org/post/2026-10-presentations/") == 3600

    seen_headers = []

    class ETagWeb:
        def __init__(self):
            self.n = 0

        @contextlib.contextmanager
        def stream(self, method, url, timeout=None, headers=None):
            self.n += 1
            seen_headers.append(headers or {})
            if headers and headers.get("If-None-Match") == 'W/"v1"':
                yield SimpleNamespace(status_code=304, headers={"etag": 'W/"v1"'}, is_redirect=False,
                                      raise_for_status=lambda: None, iter_bytes=lambda: iter(()))
                return
            yield SimpleNamespace(
                status_code=200, is_redirect=False, encoding="utf-8",
                headers={"etag": 'W/"v1"', "last-modified": "Mon, 30 Nov 2026 00:00:00 GMT"},
                iter_bytes=lambda: iter([LIVE_PAGES[url].encode("utf-8")]),
                raise_for_status=lambda: None,
            )

    pages.http = ETagWeb()
    pages.config = {**pages.config, "FORRT_STALE_WHILE_REVALIDATE": False}
    url = "https://forrt.org/about/teams/"
    assert pages.fetch(url)["status"] == "live"
    # Expire the entry and confirm conditional 304 reuses Markdown without re-parsing
    pages.cache[url]["ts"] -= 90000
    res = pages.fetch(url)
    assert res["status"] == "cache (304)" and "Team Credit" in res["markdown"]
    assert seen_headers[-1]["If-None-Match"] == 'W/"v1"'
    assert seen_headers[-1]["If-Modified-Since"] == "Mon, 30 Nov 2026 00:00:00 GMT"

    # Stale-while-revalidate serves cached content immediately without blocking and refreshes in background
    import time as _time
    pages.config = {**pages.config, "FORRT_STALE_WHILE_REVALIDATE": True}
    before_calls = pages.http.n
    pages.cache[url]["ts"] -= 90000
    assert pages.fetch(url)["status"] == "cache (revalidating)"
    deadline = _time.time() + 2.0
    while url in pages._revalidating and _time.time() < deadline:
        _time.sleep(0.01)
    assert url not in pages._revalidating and pages.http.n == before_calls + 1

    # refresh_stale() conditionally refreshes expired/uncached URLs and ignores rejected domains in 'fresh'
    pages.cache[url]["ts"] -= 90000
    stats = pages.refresh_stale([url, "https://forrt.org/post/2026-10-presentations/", "https://example.org/bad/"])
    assert stats["not_modified"] == 1 and stats["live"] == 1 and stats["failed"] == 0 and stats["fresh"] == 0

    # Explicit FORRT_MAX_ANSWER_TOKENS=0 preserved; dynamic TTL capped by FORRT_CACHE_TTL
    pages.config = {**pages.config, "FORRT_MAX_ANSWER_TOKENS": 0, "FORRT_CACHE_TTL": 600, "FORRT_DYNAMIC_CACHE_TTL": 3600}
    assert pages._max_answer_tokens() == 0
    assert pages._ttl_for("https://forrt.org/post/2026-10-presentations/") == 600.0


def test_page_selection_without_openrouter_llm_and_search(tmp_path):
    """FORRT_SELECT_MODEL "llm" asks GENERAL_MODEL for page numbers, "search" keeps the search order; neither calls
    the decision API (#69)."""
    pages, client = make_pages(tmp_path, ["2", "none"], [0.9, 0.9])
    pages.decisions = SimpleNamespace(decide=lambda *a: (_ for _ in ()).throw(AssertionError("no decision call")))
    candidates = pages.retrieve("Which teams can I join?")
    pages.config = {**pages.config, "FORRT_SELECT_MODEL": "llm"}
    assert [r["title"] for r in pages.select("Which teams?", candidates)] == ["FORRT at BTSCON2026"]
    assert client.calls[0]["model"] == "general" and "1. Teams (https://forrt.org/about/teams/)" in client.calls[0]["messages"][1]["content"]
    assert pages.select("What is the weather?", candidates) == []  # "none": no page, as a clear no from the decision model
    pages.client_manager = SimpleNamespace(create_chat_completion=lambda **k: (_ for _ in ()).throw(ConnectionError()))
    assert len(pages.select("Which teams?", candidates)) == 2  # failed call: the top search results, as before
    assert pages.select("Which teams?", candidates, strict=True) == []  # next to the papers: nothing when it failed
    pages.config = {**pages.config, "FORRT_SELECT_MODEL": "search", "FORRT_MAX_PAGES": 1}
    assert [r["title"] for r in pages.select("Which teams?", candidates)] == ["Teams"]


def test_invalid_decision_responses_allow_the_fallback(monkeypatch, caplog):
    client = decisions.DecisionClient({"PROD_MODE": True})
    for reply in ([], {"answers": []}, {"route": {"choice": []}},
                  {"route": {"choice": "forrt", "confidence": "nan"}},
                  {"route": {"choice": "forrt", "probabilities": ["invalid"]}}):
        monkeypatch.setattr(decisions.httpx, "post", lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: reply))
        assert client.route("model", "question")[:2] == (None, 0.0)

    def fail(*args, **kwargs):
        raise ValueError("PRIVATE_QUESTION")

    monkeypatch.setattr(decisions.httpx, "post", fail)
    assert client.route("model", "question")[2]["error"] == "ValueError"
    assert "PRIVATE_QUESTION" not in caplog.text


def test_page_cache_bounds_both_text_and_entries_and_refresh_work(tmp_path, monkeypatch):
    import sys
    import time

    pages, _ = make_pages(tmp_path, [], [])
    monkeypatch.setattr(forrt_pages, "MAX_CACHE_PAGES", 2)
    first, second = LIVE_PAGES
    entry = {"markdown": "some text", "ts": time.time()}
    pages._cache_page(first, entry)
    pages._cache_page(second, entry)
    assert pages.fetch(first)["status"] == "cache"
    pages._cache_page("third", entry)
    assert list(pages.cache) == [first, "third"]
    size = sys.getsizeof(entry["markdown"])
    monkeypatch.setattr(forrt_pages, "MAX_CACHE_BYTES", size)
    pages._cache_page(first, entry)
    assert list(pages.cache) == [first] and pages._cache_bytes == size
    pages._cache_page("large", {"markdown": "a" * 500})
    assert list(pages.cache) == [first]
    pages._revalidating.update(["other", "another"])
    pages._revalidate_async(first, entry)
    assert first not in pages._revalidating


def test_page_stream_recovery_clears_the_draft_and_shares_the_deadline(tmp_path):
    pages, client = make_pages(tmp_path, ["Full answer [1]."], [0.95, 0.1])
    attempts = []

    def interrupted(**kwargs):
        attempts.append(kwargs)
        yield "Draft"
        raise qualle.StreamInterrupted("busy", retry_after=2, sent=5)

    client.stream_chat_completion = interrupted
    events = list(pages.stream_answer("Which teams can I join?"))
    assert [e["status"] for e in events] == ["partial", "in-progress", "complete"]
    assert client.calls[0]["deadline"] == attempts[0]["deadline"]
    assert client.calls[0]["first_wait"] == 2
    assert events[-1]["result"]["text"] == "Full answer [1]."

    def busy(**kwargs):
        raise qualle.LLMSlotTimeout("busy")

    client.stream_chat_completion = busy
    assert list(pages.stream_answer("Which teams can I join?"))[-1]["result"]["text"] is None
    assert len(client.calls) == 1


def test_page_decisions_require_a_valid_probability_for_every_page(monkeypatch):
    client = decisions.DecisionClient({})
    questions = {"page_1": {"type": "noul"}, "page_2": {"type": "noul"}}
    for answers in ({}, {"page_1": 1}, *({"page_1": 0.5, "page_2": {"noul": p}}
                                        for p in (-1, 2, True, None, float("nan"), float("inf")))):
        monkeypatch.setattr(decisions.httpx, "post", lambda *a, **k: SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"answers": answers}))
        assert client.decide("model", "question", questions)[0] is None
    answers = {"page_1": 0, "page_2": {"noul": 1}}
    assert client.decide("model", "question", questions)[0] == answers


def test_public_decisions_require_private_routing_even_when_the_provider_refuses(monkeypatch):
    sent = []

    def blocked(url, **kwargs):
        sent.append((url, kwargs["json"]))
        raise decisions.httpx.ConnectError("unavailable")

    monkeypatch.setattr(decisions.httpx, "post", blocked)
    config = {"PROD_MODE": True, "LLM_PROVIDER_ROUTING": '{"max_price":{"prompt":0.2}}'}
    client = decisions.DecisionClient(config)
    assert client.route("typesafe/jev-1.14", "Topic?")[0] is None
    assert client.decide("cloudflare/clef", "Pages?", {"page_0": {"type": "noul"}})[0] is None
    assert decisions.DEFAULT_DECISION_URL == "https://openrouter.ai/api/v1/decisions"
    assert len(sent) == 2
    for url, payload in sent:
        assert url == decisions.DEFAULT_DECISION_URL
        assert payload["provider"] == {"data_collection": "deny", "zdr": True}

    for extra in ({"PROD_MODE": False}, {"DECISION_URL": "https://example.org/decisions"}):
        decisions.DecisionClient({**config, **extra}).route("model", "question")
        assert "provider" not in sent[-1][1]
