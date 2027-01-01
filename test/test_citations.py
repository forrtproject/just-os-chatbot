"""Citation decisions from raw writer output through saved history and repeat edits."""

import json

from bs4 import BeautifulSoup
import pytest

from just_os import citations, forrt_checks, qualle
from test_forrt_pages import make_pages
from test_qualle import FakeClient, completion
from test_query_embeddings import CountingEmbed, full_turn_qualle
from test_transform_followup import MemoryChatManager


PAGES = {n: {"title": f"Page {n}", "url": f"https://forrt.org/{n}/"} for n in range(1, 5)}


@pytest.mark.parametrize("marker", ["[3][1]", "[ 3, 1 ]", "[3; 1]", "【3, 1】", "【3†source】[1]", "[cite:3][cite:1]"])
def test_markers_survive_two_edits_without_reinterpreting_intervals(marker):
    processor = qualle.ReferenceProcessor()
    literals = r"95% CI [0, 1]. Bounds [10, 13] and [1, 4]. Literal \[1\]. Use `x[2]`."
    result = processor.render_forrt_answer(f"Result {marker}. {literals}", PAGES)
    for _ in range(3):
        html, _, refs, saved, snapshot = result
        soup = BeautifulSoup(html, "html.parser")
        assert soup.get_text() == "Result [1][2]. 95% CI [0, 1]. Bounds [10, 13] and [1, 4]. Literal [1]. Use x[2]."
        badges = soup.select("a.reference-link")
        assert [json.loads(a["data-reference"])["url"] for a in badges] == [PAGES[n]["url"] for n in (3, 1)]
        assert [r["url"] for r in refs] == [PAGES[n]["url"] for n in (3, 1)]
        assert snapshot["pages"] == {"1": PAGES[3], "2": PAGES[1]}
        assert citations.citation_ids(saved, {1, 2}) == [1, 2]
        result = processor.render_from_snapshot(saved, snapshot)


@pytest.mark.parametrize("literal", [
    "95% CI [0, 1]", "99% CrI [2; 4]", "Range [2, 3]", "limits [10, 13]", "[1, 4]",
    r"\[2\]", "&#91;3&#93;", "$CI=[1,2]$", "[2](https://forrt.org/)",
    '> Quote\n>\n>     data[1] = 0', '<a href="https://forrt.org/">See [1]</a>',
])
def test_literal_numbers_cannot_supply_evidence(literal):
    assert not citations.citation_ids(literal, range(5))
    processor = qualle.ReferenceProcessor()
    html, _, refs, saved, snap = processor.render_forrt_answer(literal + "\n\nDetails [3].", PAGES)
    assert [r["title"] for r in refs] == ["Page 3"]
    assert processor.render_from_snapshot(saved, snap)[0] == html


def test_explicit_markers_keep_other_brackets_literal():
    text = "Labels [2] and [3, 1] are examples [cite:4]. See [cite:99].\n\nThe label is [1]."
    html, _, refs, saved, snap = qualle.ReferenceProcessor().render_forrt_answer(text, PAGES)
    assert BeautifulSoup(html, "html.parser").get_text().startswith("Labels [2] and [3, 1] are examples [1].")
    assert [r["title"] for r in refs] == ["Page 4"] and "99" not in saved
    assert qualle.ReferenceProcessor().render_from_snapshot(saved, snap)[0] == html


def test_editor_uses_only_stored_ids_and_keeps_literal_numbers():
    prior = r"Label [3], escaped \[2\], CI [1, 2]. Claim [1]."
    assert citations.for_editor(prior, {1, 2}) == r"Label \[3\], escaped \[2\], CI \[1, 2\]. Claim [cite:1]."


def test_stale_link_format_cannot_replay_a_cached_answer(monkeypatch):
    from test_answer_cache import cache

    current = cache()
    with monkeypatch.context() as previous:
        previous.setattr(current, "LINK_FORMAT", current.LINK_FORMAT - 1)
        current.store("What is open data?", {"message": "Plain [1]"}, "Plain [1]")
        assert current.lookup("What is open data?") is not None
    assert current.lookup("What is open data?") is None


def test_legacy_groups_after_claims_and_links_keep_only_supported_ids():
    text = "Exploration is hypothesis-generating and curiosity-driven [2, 3]. See [Teams](https://forrt.org/) [1, 2]."
    assert citations.citation_ids(text, PAGES) == [2, 3, 1, 2]
    assert citations.citation_ids("Result [3]. The confidence interval was [1, 4].", PAGES) == [3]
    assert citations.citation_ids("The value was 2 [1, 4].", PAGES) == []
    assert citations.citation_ids("An unsupported group [1, 9].", PAGES) == []


def test_legacy_groups_follow_claims_even_when_the_sentence_continues():
    text = ("The scale has high reliability [2, 3] and predicts outcomes [1, 3]. "
            "The vector and array methods agree [1, 2]. "
            "The 95% CIs were [1, 2] and [2, 3] for both groups [3, 4].")
    assert citations.citation_ids(text, PAGES) == [2, 3, 1, 3, 1, 2, 3, 4]
    assert not citations.citation_ids("Use the vector [1, 2] on a scale of [1, 4].", PAGES)
    assert not citations.citation_ids("The CI for the effect was [1, 4].", PAGES)


def test_validated_source_discussion_numbers_keep_their_display_order():
    soup = BeautifulSoup("<p>Second [2] and first [1].</p>", "html.parser")
    qualle.ReferenceProcessor._link_citations(soup, soup.find_all(string=True), {1: 1, 2: 2}, PAGES.get)
    assert [a.text for a in soup.select("a.reference-link")] == ["[2]", "[1]"]


def test_inline_code_does_not_split_reference_labels_or_create_new_line_starts():
    url = PAGES[1]["url"]
    assert citations.citation_ids("Pay $5 [cite:1] or $10 [cite:2].", PAGES) == [1, 2]
    assert citations.citation_ids(f"See [1] [Guide][2].\n\n[2]: {url}", PAGES) == [1]
    for target in (url, "https://example.org/rejected"):
        text = f"See [the `teams` page][1] and details [2].\n\n[1]: {target}"
        safe, _ = forrt_checks.strip_unsupported_links(text, list(PAGES.values()))
        html, _, refs, saved, snap = qualle.ReferenceProcessor().render_forrt_answer(safe, PAGES)
        assert [r["title"] for r in refs] == ["Page 2"]
        assert ("rejected" not in saved) and ("teams" in saved)
        assert qualle.ReferenceProcessor().render_from_snapshot(saved, snap)[0] == html
        safe, _ = forrt_checks.strip_unsupported_links(f"Use `forrt` [1]: {target}\n\n[other]: {url}", list(PAGES.values()))
        assert citations.citation_ids(safe, PAGES) == [1]


def test_single_link_across_prose_and_markdown_boundaries():
    for url in ["https://forrt.org/a_(b_(c))", "https://forrt.org/你好/", "https://osf.io/th254/?a=1&b=2#part"]:
        for form in ("See [{0}] [1].", "[Nexus: {0}] [1].", "[{0}]: a resource hub [1].",
                     "[Use `cmd` at {0}]({0})", "[<{0}>][1].\n\n[1]: {0}",
                     "See ({0}).", "Link: {0}，谢谢。", "Visit {0}…", "使用（{0}）。"):
            text = form.format(url)
            checked, removed = forrt_checks.strip_unsupported_links(text, [{"url": url}], strict=True)
            soup = BeautifulSoup(qualle.render_markdown(forrt_checks.autolink(checked)), "html.parser")
            assert not removed and [a["href"] for a in soup.select("a")] == [url], text
            assert url in soup.a.get_text() and ("谢谢。" not in text or "谢谢。" in soup.get_text())


@pytest.mark.parametrize("route", ["forrt", "open_science", "both"])
def test_real_routing_validation_cache_and_two_edits(tmp_path, route):
    # Force only the inputs to the router (local vectors) and external model replies.
    # Keep route(), evidence selection, retry decisions, cache and rephrase parsing live.
    embed = CountingEmbed()
    q = full_turn_qualle(tmp_path, embed)
    q.config.update(EVIDENCE_ROUTING=True, CHECK_LIBRARY_ANSWERS=True, FORRT_IN_PAPERS=False)
    if route == "forrt":
        q.config["COSINE_PAPER_MIN"] = 0.99
    elif route == "both":
        q.config["ROUTER"] = "none"  # library + pages
    q.chat_manager = MemoryChatManager()
    question = "How do FORRT teams teach open science?"
    draft = "95% CI [0, 1]. `x[0]` and [0](https://forrt.org/)."
    source = {"forrt": 1, "open_science": 2, "both": 3}[route]
    revised = f"95% CI [0, 1]. Example [0]. Answer [cite:{source}]."
    if route == "forrt":
        q.forrt_pages, writer = make_pages(tmp_path, [draft, revised], [0.95, 0.1])
    else:
        writer = FakeClient(completion(content=draft), completion(content=revised))
        q.response_generator.client_manager = writer
    evidence = {}
    first = list(q.get_response(question, "first", evidence=evidence))[-1]
    assert evidence["prediction"] == route and len(writer.calls) == 2
    assert "[cite:" in writer.calls[0]["messages"][0]["content"]
    saved = q.chat_manager.messages[-1]
    assert len(first["metadata"]["references"]) == 1
    url = first["metadata"]["references"][0]["url"]
    q.chat_manager = MemoryChatManager()
    hit = list(q.get_response(question, "second"))[-1]
    assert hit["message"] == first["message"] and q.chat_manager.messages[-1] == saved

    mode = completion(tool_arguments=json.dumps({"mode": "transform_only", "reformulated_query": "Shorter"}))
    q.query_processor = qualle.QueryProcessor(FakeClient(mode, mode), q.config, q.chat_manager)
    editor = FakeClient(completion(content=revised), completion(content=revised))
    q.response_generator.client_manager = editor
    for question in ["Make it shorter", "Put that into a bullet"]:
        result = list(q.get_response(question, "second"))[-1]
        assert f"[cite:{source}]" in editor.calls[-1]["messages"][-1]["content"]
        soup = BeautifulSoup(result["message"], "html.parser")
        assert soup.get_text() == "95% CI [0, 1]. Example [0]. Answer [1]."
        assert [json.loads(a["data-reference"])["url"] for a in soup.select("a.reference-link")] == [url]
        snapshot = q.chat_manager.messages[-1]["citations"]
        assert list(snapshot.get("pages") or snapshot["chunks"]) == [str(source)]
