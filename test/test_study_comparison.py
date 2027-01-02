"""Regression for #102. The projects, cited passages and caveats must travel together."""

import itertools
import json

from bs4 import BeautifulSoup
import pytest

from just_os.qualle import QueryProcessor
from just_os.reference_lookup import Paper, ReferenceLookup, comparison_groups, link_works, match
from just_os.study_comparison import comparison_retry, study_sources
from test_qualle import FakeClient, completion, make_qualle, node
from test_reference_lookup import paper
from test_transform_followup import MemoryChatManager

QUESTION = ("Compare what the Open Science Collaboration (2015), Camerer et al. (2018) and Klein et al. (2018) "
            "found about replication rates.")
TABLE = "Put that into a table with one row per project: number of studies, replication rate, and a citation in each row."
OSC = paper("osc", "Estimating the reproducibility of psychological science", "10.1126/science.aac4716", "2015",
            "Open Science Collaboration")
CAM = paper("cam", "Evaluating the replicability of social science experiments in Nature and Science between 2010 and 2015",
            "10.1038/s41562-018-0399-z", "2018", "Colin Camerer et al.")
GUIDE = paper("guide", "A practical guide to transparency", year="2018", creators="Olivier Klein et al.")
LABS = paper("labs", "Many Labs 2: Investigating Variation in Replicability Across Samples and Settings",
             "10.1177/2515245918810225", "2018", "Richard A. Klein et al.")
EARLIER = paper("old", "Investigating Variation in Replicability: A Many Labs Replication Project",
                year="2014", creators="Richard Klein et al.")
CATALOG = [CAM, paper("copy", CAM.title + ".", CAM.doi, "2018", "Camerer"), GUIDE, EARLIER, OSC]


def test_mixed_comparison_retains_group_author_and_distinct_works():
    assert match(QUESTION, CATALOG) == ([OSC, CAM, GUIDE], "authors")
    assert match(QUESTION, CATALOG + [LABS]) == ([OSC, CAM, GUIDE, LABS], "authors")
    # The second group has a different year. Don't attach either year to both authors.
    other = paper("other", "Another report", year="2018", creators="Open Science Collaboration")
    duplicate = paper("preprint", CAM.title.lower(), year="2018", creators="Camerer")
    assert match("Compare Camerer 2018 with open science collaboration (2015)", link_works([*CATALOG, other, duplicate])) == (
        [CAM, OSC], "authors")


def test_numbered_title_distinguishes_projects_even_without_creator_metadata():
    indexed = paper("indexed", LABS.title, LABS.doi, "2018")
    third = paper("third", "Many Labs 3: Another study")
    assert match("Many Labs 2", [third, indexed]) == ([indexed], "title")
    for title in (LABS.title, "Many Labs 2"):
        question = f"What did Klein et al. (2018) find in {title}?"
        assert match(question, CATALOG + [indexed]) == ([indexed], "title")
        assert match(f"{QUESTION} By Klein I mean {title}.", CATALOG + [LABS]) == ([OSC, CAM, LABS], "authors")


PRIOR = ("Open Science Collaboration (2015) found 36% across 100 studies [0].\n"
         "Camerer et al. (2018) found 62% across 21 studies [1].\n"
         "Klein et al. (2018) is ambiguous. The guide reports no rate [2]. "
         "An earlier project had different results [3].")
GOOD = """| Project | Studies | Replication rate | Source |
|---|---|---|---|
| Open Science Collaboration (2015) | 100 | 36% | [0] |
| Camerer et al. (2018) | 21 | 62% | [1] |
| Klein et al. (2018) | Unavailable | Ambiguous, no rate in the guide | [2] |"""


def comparison(catalog=CATALOG, passages=(OSC, CAM, GUIDE), prior=PRIOR, question=QUESTION, rewrite=None):
    def passage(p):
        chunk = node(p.title, text=p.key)
        chunk.metadata = dict(title=p.title, creators=", ".join(p.authors + p.orgs), doi=p.doi, pub_year=p.year)
        return chunk

    q = make_qualle(True, [passage(EARLIER)], [], prior)
    q.config = {**q.config, "CONTEXT_METHOD": "hybrid"}
    q.chat_manager = MemoryChatManager()
    q.references = ReferenceLookup(catalog, {}, {}, None, None, None)
    q.references.chunks = lambda *args, **kw: list(map(passage, passages))
    if rewrite:
        q.chat_manager.add_turn("chat", "Which studies?", "The three projects.")
        q.query_processor.rephrase_with_mode = lambda *a, **kw: (rewrite, "retrieve")
    first = list(q.get_response(question, "chat"))[-1]
    assert first["outcome"] == "answered"
    q.query_processor.rephrase_with_mode = lambda query, *a, **kw: (query, "transform_only")
    return q


@pytest.mark.parametrize("bad", [
    GOOD.replace("Klein et al. (2018) | Unavailable | Ambiguous, no rate in the guide | [2]",
                 "Klein (2014) / Schweinsberg (2016) | 13 | >86% | [3]"),
    GOOD.replace("[0]", "[1]"),
    GOOD.replace("Ambiguous, no rate in the guide", "86%"),
    GOOD.replace("[2]", ""),
    GOOD.rsplit("\n", 1)[0],
])
def test_table_retries_substitution_wrong_citations_or_invented_numbers(bad):
    q = comparison()
    client = q.response_generator.client_manager = FakeClient(completion(bad), completion(GOOD))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert len(client.calls) == 2
    assert result["outcome"] == "answered"
    rows = BeautifulSoup(result["message"], "html.parser").select("tbody tr")
    assert [json.loads(row.select_one("a.reference-link")["data-reference"])["title"] for row in rows] == [
        OSC.title, CAM.title, GUIDE.title]
    assert "Ambiguous" in rows[-1].text and "86%" not in result["message"]


def test_persistent_substitution_is_never_shown_or_remembered():
    q = comparison()
    wrong = GOOD.replace("Klein et al. (2018)", "Klein (2014)")
    q.response_generator.client_manager = FakeClient(completion(wrong), completion(wrong))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "error" and "2014" not in result["message"]
    assert len(q.chat_manager.messages) == 2


def test_both_kleins_are_candidates_and_ambiguity_survives_table_edit():
    q = comparison([*CATALOG, LABS], (OSC, CAM, GUIDE, LABS), PRIOR.split("An earlier")[0] + "Another candidate [3].")
    prompt = q.response_generator.client_manager.calls[0]["messages"][-1]["content"]
    assert "Klein et al. (2018) (ambiguous): [cite:2] [cite:3]" in prompt
    assert "Open Science Collaboration (2015): [cite:0]" in prompt
    assert "Camerer et al. (2018): [cite:1]" in prompt
    client = q.response_generator.client_manager = FakeClient(
        completion(GOOD.replace("Unavailable", "13")), completion(GOOD))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2
    assert "Unavailable" in result["message"]


def test_unmatched_study_keeps_an_unavailable_row_without_borrowing_a_citation():
    q = comparison([OSC, CAM], (OSC, CAM), PRIOR.split("Klein")[0] + "Klein et al. (2018) is unclear.")
    unavailable = GOOD.replace("Ambiguous, no rate in the guide | [2]", "Unavailable | —")
    client = q.response_generator.client_manager = FakeClient(completion(GOOD.replace("[2]", "[1]")), completion(unavailable))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2
    last = BeautifulSoup(result["message"], "html.parser").select("tbody tr")[-1]
    assert "Klein et al. (2018)" in last.text and "Unavailable" in last.text and not last.find("a")


def test_summary_of_a_table_can_still_be_prose():
    q = comparison()
    transform = completion(tool_arguments=json.dumps({"mode": "transform_only", "reformulated_query": TABLE}))
    router = FakeClient(transform, transform)
    q.query_processor = QueryProcessor(router, q.config, q.chat_manager)
    q.response_generator.client_manager = FakeClient(completion(GOOD), completion("Results differed [0][1]."))
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert "one row per study" in router.calls[0]["messages"][0]["content"]
    result = list(q.get_response("Summarize the table in a sentence.", "chat"))[-1]
    assert result["outcome"] == "answered" and "Results differed" in result["message"]


@pytest.mark.parametrize("missing", ["Nosek 2018", "Nosek et al. (2018)", "Open Science Collaboration (2015)"])
def test_one_of_two_studies_missing(missing):
    q = comparison([CAM], [CAM], "Camerer found 62% [0].", f"Compare Camerer 2018 and {missing}.")
    studies = q.chat_manager.messages[-1]["citations"]["studies"]
    assert len(studies) == 2 and [study["ids"] for study in studies.values()] == [["0"], []]


def test_repeated_citation_is_not_a_comparison():
    assert not comparison_groups("What did Camerer et al. (2018) find and how did Camerer (2018) measure it?", CATALOG)


def test_named_series_in_comparison_without_creator_metadata():
    indexed = paper("indexed", LABS.title, LABS.doi, "2018")
    for title in ("Many Labs 2", "Many Labs 2 (2018)"):
        question = f"Compare Open Science Collaboration (2015), Camerer et al. (2018) and {title}."
        assert match(question, CATALOG + [indexed]) == ([OSC, CAM, indexed], "authors")
    assert match("Compare Camerer (2018) & Many Labs 2 (2018)", CATALOG + [indexed]) == ([CAM, indexed], "authors")
    assert match(f"{QUESTION} By Klein I mean Many Labs 2.", CATALOG + [indexed]) == ([OSC, CAM, indexed], "authors")


def test_rewrite_keeps_study_checks_and_accepts_alternative_citation_positions():
    prior = ("- Open Science Collaboration (2015) [0]: 100 studies, 36 percent.\n"
             "**Camerer et al. (2018)**\n- Studies: 21\n- Replication rate: 62% [1]\n"
             "Klein et al. (2018) is unclear [2].")
    q = comparison(prior=prior, question="Compare those projects", rewrite=QUESTION)
    table = GOOD.replace(" | [0]", " | ").replace("(2015)", "(2015) [0]").replace("Camerer et al.", "camerer et al")
    client = q.response_generator.client_manager = FakeClient(completion(GOOD.replace("[1]", "[0]")), completion(table))
    result = list(q.get_response("Put that in a comparison table", "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2


def test_ambiguity_can_name_the_series_and_year_without_claiming_a_result():
    q = comparison([*CATALOG, LABS], (OSC, CAM, GUIDE, LABS), PRIOR.split("An earlier")[0])
    table = GOOD.replace("no rate in the guide", "possibly Many Labs 2 (2018)")
    q.response_generator.client_manager = FakeClient(completion(table))
    result = list(q.get_response("Tabulate that", "chat"))[-1]
    assert result["outcome"] == "answered" and "Many Labs 2" in result["message"]


@pytest.mark.parametrize("lookup", [True, False])
def test_comparison_bypasses_semantic_answer_cache(lookup):
    q = comparison()
    if not lookup:
        q.references = None
    q.chat_manager = MemoryChatManager()
    q.answer_cache = object()  # neither lookup nor store may run
    result = list(q.get_response(QUESTION, "chat"))[-1]
    assert result["outcome"] == "answered"
    if lookup:
        assert len(q.chat_manager.messages[-1]["citations"]["studies"]) == 3


def test_unmatched_dates_are_not_missing_authors():
    for phrase in ("what changed in 2019", "trends through 2019", "data collected 2019", "published 2010-2015",
                   "in August 2018", "Studien seit 2010", "August 2018", "Aug 2018", "studies in Nature (2010–2015)"):
        assert not comparison_groups(f"Compare Camerer 2018 and {phrase}", CATALOG)
    august = paper("aug", "A paper", year="2018", creators="Jane August")
    assert comparison_groups("Compare Camerer 2018 and August 2018", [CAM, august])["August (2018)"] == [august]


def test_project_and_author_matching_different_copies_create_one_group():
    duplicate = paper("copy", LABS.title, LABS.doi, "2018")
    groups = comparison_groups(f"{QUESTION} Include Many Labs 2.", [duplicate, *CATALOG, LABS])
    assert len(groups) == 3 and groups["Klein et al. (2018)"] == [LABS]


@pytest.mark.parametrize("prior", [
    "[0] 100 studies, 36%. [1] 21 studies, 62%.",
    "Open Science Collaboration (2015) [0]: 100 studies, 36%. Camerer (2018) [1]: 21 studies, 62%.",
    "100 studies, 36% [0]. 21 studies, 62% [1].",
    "Open Science Collaboration (2015) [0] found 36% and 100 studies. Camerer (2018) reported 21 studies and 62% [1].",
    "Open Science Collaboration (2015) [0] tested 100 studies (36%), Camerer et al. (2018) [1] tested 21 studies (62%).",
    "**Open Science Collaboration (2015)** [0]\n- Studies: 100\n- Rate: 36%\n\n"
    "**Camerer et al. (2018)** [1]\n- Studies: 21\n- Rate: 62%",
    "1. **Open Science Collaboration (2015)** [0]: 100 studies, 36%.\n"
    "2. **Camerer et al. (2018)** [1]\n- Studies: 21\n- Rate: 62%",
    "Open Science Collaboration (2015) [0] found 36% across 100 studies. Camerer found 62% across 21 studies [1].",
    "Open Science Collaboration tested 100 studies, 36% [0]. Camerer (2018) [1] tested 21 studies, 62%.",
    "- Open Science Collaboration (2015) [0]: 100 studies. About 36% replicated.\n"
    "- Camerer (2018) [1]: 21 studies. About 62% replicated.",
])
def test_citation_layouts_keep_figures_with_their_studies(prior):
    q = comparison(prior=prior + "\nKlein is unclear [2].")
    client = q.response_generator.client_manager = FakeClient(completion(GOOD.replace("62%", "36%")), completion(GOOD))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2


def test_year_is_not_a_valid_study_count_in_an_ambiguous_row():
    q = comparison([*CATALOG, LABS], (OSC, CAM, GUIDE, LABS), PRIOR.split("An earlier")[0])
    client = q.response_generator.client_manager = FakeClient(
        completion(GOOD.replace("Unavailable", "2018 studies —")), completion(GOOD))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2


def test_uncited_result_after_guide_does_not_supply_its_rate():
    from just_os.study_comparison import check_answer

    q = comparison()
    snapshot = q.chat_manager.messages[-1]["citations"]
    for citation in ("", " [3]"):
        wrong = PRIOR.split("An earlier")[0] + f"An earlier project reported over 86%{citation}."
        assert not check_answer(wrong, snapshot["studies"], snapshot["chunks"], initial=True)
    client = q.response_generator.client_manager = FakeClient(
        completion(GOOD.replace("Ambiguous, no rate in the guide", "86%")), completion(GOOD))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2


@pytest.mark.parametrize("clarification", ["Klein et al. (2018) (Many Labs 2)", "Many Labs 2 (Klein et al., 2018)"])
def test_clarifying_title_retains_comparison_in_rewrite(clarification):
    indexed = paper("indexed", LABS.title, LABS.doi, "2018")
    rewrite = QUESTION.replace("Klein et al. (2018)", clarification)
    q = comparison([*CATALOG, indexed], (OSC, CAM, indexed), PRIOR.split("Klein")[0] + "Many Labs 2 [2].",
                   question="By Klein I mean Many Labs 2.", rewrite=rewrite)
    studies = q.chat_manager.messages[-1]["citations"]["studies"]
    assert len(studies) == 3 and studies["Klein et al. (2018)"]["ids"] == ["2"]
    assert q.references.match("Many Labs 2", rewrite) == ([OSC, CAM, indexed], "authors")


def test_project_number_is_neither_a_result_nor_a_reason_to_drop_it():
    prior = PRIOR.split("Klein")[0] + "3. Many Labs 2 (2018) [2]: 28 studies, 54%."
    q = comparison([*CATALOG, LABS], (OSC, CAM, LABS), prior, QUESTION + " By Klein (2018) I mean Many Labs 2.")
    table = GOOD.replace("Unavailable | Ambiguous, no rate in the guide", "28 | 54%")
    client = q.response_generator.client_manager = FakeClient(completion(table.replace("28", "2")), completion(table))
    result = list(q.get_response(TABLE, "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 2


def test_clarification_by_year_or_author_keeps_rewritten_comparison():
    indexed = paper("indexed", LABS.title, LABS.doi, "2018")
    rewrite = QUESTION + " By Klein et al. (2018) I mean Many Labs 2."
    for clarification, project in [("By Klein (2018) I mean Many Labs 2 (2018).", indexed),
                                   ("I mean Richard Klein (2018)", LABS)]:
        q = comparison([*CATALOG, project], (OSC, CAM, project), PRIOR.split("Klein")[0] + "Many Labs 2 [2].",
                       question=clarification, rewrite=rewrite)
        assert q.references.match(clarification, rewrite) == ([OSC, CAM, project], "authors")
        assert len(q.chat_manager.messages[-1]["citations"]["studies"]) == 3


@pytest.mark.parametrize("question", ["Compare Camerer (2018) and Many Labs 2.",
                                      "A comparison between Camerer 2018 and Many Labs 2"])
def test_one_year_and_numbered_project_comparison_skips_cache(question):
    q = comparison([*CATALOG, LABS], (CAM, LABS), "Camerer [0] and Many Labs 2 [1].", question=question)
    q.chat_manager = MemoryChatManager()
    q.answer_cache = object()
    result = list(q.get_response(question, "chat"))[-1]
    assert result["outcome"] == "answered"
    assert len(q.chat_manager.messages[-1]["citations"]["studies"]) == 2


@pytest.mark.parametrize("rewrite", [
    QUESTION + " By Klein et al. (2018) I mean Many Labs 2.",
    "Compare what the Open Science Collaboration 2015, Camerer et al 2018, and Many Labs 2 "
    "(Klein et al., 2018) found about replication rates.",
])
def test_rewrite_length_allows_restoring_study_names_but_not_pasting_results(rewrite):
    q = comparison([*CATALOG, LABS], (OSC, CAM, GUIDE, LABS), PRIOR.split("An earlier")[0])
    query = "Many Labs 2"
    router = FakeClient(*(completion(tool_arguments=json.dumps({"mode": "retrieve", "reformulated_query": text}))
                          for text in (rewrite, rewrite + " " + PRIOR)))
    processor = QueryProcessor(router, q.config, q.chat_manager)
    assert processor.rephrase_with_mode(query, "chat") == (rewrite, "retrieve")
    assert processor.rephrase_with_mode(query, "chat") == (query, "retrieve")


# Synthetic works and measurements, separate from the original replication-rate fixture.
ALLEN = paper("a", "River Delta: A survey", "10.1234/delta", "2020", "Jane Allen")
BAKER = paper("b", "Forest Canopy: A field experiment", "10.1234/canopy", "2021", "Jean Baker")
CHANGE = ("Allen (2020) reported a change of -12.5% in 120 people [0]. "
          "Baker (2021) reported 35% in 81 people [1].")
SIDE = """| Change (%) | Study | Participants |
|---|---|---|
| 35 | Baker (2021) [1] | 81 |
| −12.5 | Allen (2020) [0] | 120 |"""


def conversation(question, catalog, *answers, modes=(), evidence=None):
    """Use real matching, routing, rewriting, snapshot and rendering. Supply only model outputs and search hits."""
    q = make_qualle(True, [], [], "")
    q.config = {**q.config, "CONTEXT_METHOD": "hybrid", "ROUTER": "llm", "EVIDENCE_ROUTING": False}
    q.chat_manager = MemoryChatManager()
    q.references = ReferenceLookup(catalog, {}, {}, None, None, None)

    def chunks(query, found, *args, **kwargs):
        result = []
        for p in found:
            chunk = node(p.title, text=p.key)
            chunk.metadata.update(doi=p.doi, creators=", ".join(p.authors), pub_year=p.year)
            result.append(chunk)
        return result

    q.references.chunks = chunks
    classify = completion(tool_arguments='{"concerns_open_science":true}')
    responses = [] if q.references.match(question)[1] == "DOI" else [classify]
    for mode, rewrite in modes:
        responses.append(completion(tool_arguments=json.dumps({"mode": mode, "reformulated_query": rewrite})))
        if mode == "retrieve":
            responses.append(classify)
    q.query_processor = QueryProcessor(FakeClient(*responses), q.config, q.chat_manager)
    q.response_generator.client_manager = FakeClient(*map(completion, answers))
    first = list(q.get_response(question, "chat", stream=True, evidence=evidence))
    assert not any(part["status"] == "partial" for part in first)
    assert first[-1]["outcome"] == "answered"
    # Round trip the saved claims through JSON as Redis does.
    q.chat_manager.messages = json.loads(json.dumps(q.chat_manager.messages))
    return q


@pytest.mark.parametrize("request_text,bad", [
    ("Please use a two-column table.", SIDE.replace("−12.5", "+12.5")),
    ("Could you show those findings side by side?", SIDE.replace("Change (%)", "Change")),
    ("Compare the two in tabular form", SIDE.replace("Participants", "Studies")),
    ("Zeig die Ergebnisse nebeneinander", SIDE.replace("81", "120")),
    ("Put it in a grid", SIDE.replace("[1]", "[0]")),
    ("Restate this.", CHANGE.replace("Baker", "Smith")),
    ("Give me the highlights", CHANGE.split(" Baker")[0]),
    ("Turn this into bullets", CHANGE.replace("35%", "35 ms")),
    ("Shorten that", CHANGE + "\n\nThe sample size was 1300 participants."),
])
def test_real_followup_path_blocks_changes_to_identity_and_measurements(request_text, bad):
    good = SIDE if bad.startswith("|") else CHANGE.replace("reported a change of", "observed")
    q = conversation("Contrast Allen 2020 and Baker 2021", [ALLEN, BAKER], CHANGE, bad, good,
                     modes=[("transform_only", request_text)])
    evidence = {}
    final = list(q.get_response(request_text, "chat", evidence=evidence))[-1]
    assert final["outcome"] == "answered" and evidence["route"] == "transform_only"
    assert len(q.response_generator.client_manager.calls) == 3
    assert q.chat_manager.messages[-1]["content"].strip() == good


@pytest.mark.parametrize("subset", ["only Allen (2020)", "only the results for Allen (2020)",
                                    "only Allen (2020), not Baker (2021)"])
def test_non_numeric_summary_and_explicit_subset(subset):
    q = conversation("Contrast Allen 2020 and Baker 2021", [ALLEN, BAKER], CHANGE, "Results differed [0][1].",
                     "Allen (2020) found a decline [0].", modes=[("transform_only", "summary")] * 2)
    assert list(q.get_response("Summarize in prose", "chat"))[-1]["outcome"] == "answered"
    assert list(q.get_response(f"Give me {subset}", "chat"))[-1]["outcome"] == "answered"
    assert list(q.chat_manager.messages[-1]["citations"]["studies"]) == ["Allen (2020)"]


@pytest.mark.parametrize("question,labels", [
    ("Discuss the paper River Delta alongside Forest Canopy", ["River Delta (2020)", "Forest Canopy (2021)"]),
    ("Compare 10.1234/delta and 10.1234/canopy", ["10.1234/delta (2020)", "10.1234/canopy (2021)"]),
    ("Compare Allen 2020 with “Forest Canopy”", ["Allen (2020)", "Forest Canopy (2021)"]),
])
def test_title_doi_and_mixed_references_transposed_table(question, labels):
    prior = f"{labels[0]} [0], mean 8 ms, SD 3 ms. {labels[1]} [1], mean 9 ms, SD 4 ms."
    grid = f"""| Metric | {labels[1]} [1] | {labels[0]} [0] |
|---|---|---|
| SD (ms) | 4 | 3 |
| Mean (ms) | 9 | 8 |"""
    wrong = grid.replace("4 | 3", "4 | 8").replace("9 | 8", "9 | 3")
    q = conversation(question, [ALLEN, BAKER], prior, wrong, grid, modes=[("transform_only", "grid")])
    assert list(q.chat_manager.messages[-1]["citations"]["studies"]) == labels
    assert list(q.get_response("Transpose it.", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"].strip() == grid


def test_swapped_initial_sources_are_retried_before_stream_or_history():
    wrong = CHANGE.replace("[0]", "[1]")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], wrong, CHANGE)
    assert q.chat_manager.messages[-1]["content"] == CHANGE


def test_clarification_restores_studies_even_when_rewrite_omits_them():
    other = paper("other", "Hidden Valley", year="2021", creators="Alex Baker")
    prior = "Allen (2020) found a decline [0]. Baker (2021) is ambiguous [1][2]."
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER, other], prior, CHANGE,
                     modes=[("retrieve", "What did Forest Canopy find?")])
    assert list(q.get_response("I meant Forest Canopy.", "chat"))[-1]["outcome"] == "answered"
    studies = q.chat_manager.messages[-1]["citations"]["studies"]
    assert list(studies) == ["Allen (2020)", "Baker (2021)"]
    assert not studies["Baker (2021)"]["ambiguous"] and studies["Baker (2021)"]["keys"] == ["b"]


def test_absent_named_works_are_gaps():
    for title in ('"Hidden Valley"', 'the paper "Hidden Valley"', 'the article “Hidden Valley”',
                  "10.1234/absent", "New Survey 3"):
        groups = comparison_groups(f"Compare Allen 2020 with {title}", [ALLEN, BAKER])
        assert list(groups.values()) == [[ALLEN], []]
    for command in ("Summarize", "Include"):
        groups = comparison_groups(f"{command} Many Labs 2 and Allen 2020.", [ALLEN])
        assert groups == {"Allen (2020)": [ALLEN], "Many Labs 2": []}
    assert comparison_groups(QUESTION + " By Klein I mean Many Labs 2.", CATALOG)["Klein et al. (2018)"] == []


@pytest.mark.parametrize("question,missing", [
    ("Review Many Labs 2 and Allen 2020.", "Many Labs 2"),
    ("Discuss Ocean Currents 7 alongside Allen (2020).", "Ocean Currents 7"),
    ("Many Labs 2 vs Allen (2020)", "Many Labs 2"),
    ("Ocean Currents 7 (2019) vs. Allen (2020)", "Ocean Currents 7 (2019)"),
    ("How does Northern Lakes 12 compare with Allen (2020)?", "Northern Lakes 12"),
    ("What did Allen 2020 and Northern Lakes 12 find?", "Northern Lakes 12"),
    ("Weigh the results of River Basin Survey 3 and Allen 2020.", "River Basin Survey 3"),
    ("What are the findings of “Hidden Valley” versus Allen (2020)?", "Hidden Valley"),
    ("What did Allen 2020 and the paper ‘Hidden Valley’ (2017) report?", "Hidden Valley (2017)"),
    ("How does Allen (2020) differ from ‘Hidden Valley’?", "Hidden Valley"),
    ("Contrast Blue Moon 4 versus Allen (2020)", "Blue Moon 4"),
    ("Compare Blue Moon 4 against Allen (2020)", "Blue Moon 4"),
    ("South Coast Survey 5 and Allen (2020) compared", "South Coast Survey 5"),
    ("Contrast South Coast Survey 5 versus Allen (2020)", "South Coast Survey 5"),
    ("Compare South Coast Survey 5 against Allen (2020)", "South Coast Survey 5"),
    ("Eastern Glacier Census 17 alongside Allen 2020", "Eastern Glacier Census 17"),
    ("Please contrast Allen 2020 with Western Desert Soil Survey 8", "Western Desert Soil Survey 8"),
    ("Review Panel 2 and Allen 2020", "Review Panel 2"),
    ("Compare Allen 2020 to “Hidden Valley”.", "Hidden Valley"),
    ("Compare blue moon 4 to Allen (2020).", "blue moon 4"),
    ("Allen 2020 and The Blue Moon 4", "The Blue Moon 4"),
    ("Compare Allen 2020 and many labs 2.", "many labs 2"),
    ("How does Allen (2020) compare to south coast survey 5?", "south coast survey 5"),
    ("Discuss Open Science Collaboration (2015) and Allen 2020.", "Open Science Collaboration (2015)"),
])
def test_unindexed_peer_survives_retrieval_and_table_edit(question, missing):
    prior = f"Allen (2020) reported 35% [0].\n{missing} is unavailable."
    table = f"| Study | Rate |\n|---|---|\n| Allen (2020) [0] | 35% |\n| {missing} | — |"
    q = conversation(question, [ALLEN], prior, table.replace("—", "35% [0]"), table,
                     modes=[("transform_only", "Make a table.")])
    studies = q.chat_manager.messages[-1]["citations"]["studies"]
    assert set(studies) == {"Allen (2020)", missing}
    assert studies[missing]["ids"] == [] and studies[missing]["uncertain"]
    assert list(q.get_response("Make a table.", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"].strip() == table
    assert len(q.response_generator.client_manager.calls) == 3


def test_coordinate_titles_with_identified_works_only():
    for question, known in (("River Delta vs Mountain Range 8", "River Delta"),
                            ("Compare “River Delta” (2020) to Mountain Range 8", "River Delta"),
                            ("10.1234/delta (2020) vs Mountain Range 8", "10.1234/delta"),
                            ("Mountain Range 8 and 10.1234/delta", "10.1234/delta")):
        assert comparison_groups(question, [ALLEN]) == {f"{known} (2020)": [ALLEN], "Mountain Range 8": []}
    for question in ('What did Allen 2020 say about “Hidden Valley” and “Other Topics”?',
                     'Compare Allen 2020 and “open science”.',
                     'What did Allen (2020) mean by “successful replication”?',
                     'Did Allen (2020) study "p-hacking"?', 'Does Allen (2020) study "replication rates"?',
                     'In the article "successful replication", what did Allen (2020) find?',
                     'Summarize 10.1234/delta (2020)', 'Summarize River Delta (2020)',
                     'Compare Allen 2020 to data table 2.', 'Compare Allen 2020 and show only 2 rows.',
                     'What happened to Allen 2020 and data collection 2 years later?',
                     'Summarize Allen 2020 and list just 2 findings.',
                     'Review Study 2 and Allen 2020.', 'Data Table 2 versus Allen (2020)',
                     'Compare Allen 2020 and what changed in 2019.'):
        assert not comparison_groups(question, [ALLEN])


def test_dates_belong_to_the_named_work_and_not_the_opening_command():
    for title in ("Many Labs 2", LABS.doi):
        assert not comparison_groups(f"Summarize {title} (2018)", [LABS])
        groups = comparison_groups(f"Compare {title} (2018) and Camerer (2018)", [CAM, LABS])
        assert groups == {f"{title} (2018)": [LABS], "Camerer (2018)": [CAM]}


def test_audited_identity_beats_colliding_titles_and_preserves_original_doi():
    from just_os.reference_lookup import paper_from_metadata

    records = [
        dict(title="Bayes Factors", creators="Allen", pub_year="2020", doi="10.1234/one", work_doi="10.1234/one"),
        dict(title="An earlier title", creators="Allen", pub_year="2020", doi="10.1234/pre", work_doi="10.1234/one"),
        dict(title="Bayes Factors", creators="Baker", pub_year="2021", doi="10.1234/two", work_doi="10.1234/two"),
    ]
    catalog = [paper_from_metadata(str(i), meta, {}) for i, meta in enumerate(records)]
    assert catalog[1].doi == "10.1234/pre"
    nodes = [node(meta["title"]) for meta in records]
    for n, meta in zip(nodes, records):
        n.metadata = meta
    nodes.append(node("Bayes Factors"))
    question = "Compare Allen 2020 and Baker 2021"
    assert match(question, catalog)[0] == [catalog[0], catalog[2]]
    studies = study_sources(question, question, catalog, nodes)
    assert [s["ids"] for s in studies.values()] == [["0", "1"], ["2"]]


def test_editor_retains_label_and_date_in_a_separate_citation_column():
    prior = "According to Allen (2020) [0], 3 ms. Baker (2021) [1], 4 ms."
    table = """| Value | Study | Citation |
|---|---|---|
| 3 ms | Allen (2020) | Allen (2020) [0] |
| 4 ms | Baker (2021) | Baker (2021) [1] |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, table,
                     modes=[("transform_only", "reformat")])
    assert list(q.get_response("Change the layout", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("table", [
    """| Studie | Ergebnis |
| :--- | :--- |
| Park (2019) | Änderung von -8,5% bei 142 Teilnehmern [0] |
| Silva (2022) | Änderung von 11% bei 310 Teilnehmern [1] |""",
    """| Studie | Jahr | Ergebnis | Teilnehmer |
| :--- | :--- | :--- | :--- |
| Park | 2019 | -8,5% Änderung [0] | 142 [0] |
| Silva | 2022 | 11% Änderung [1] | 310 [1] |""",
    """| Year | Author | Change | Participants |
|---|---|---|---|
| 2022 | Silva [1] | 11% | 310 |
| 2019 | Park [0] | -8.5% | 142 |""",
])
def test_translated_decimal_and_separate_year_columns(table):
    catalog = [paper("park", "Reporting standards", year="2019", creators="Park"),
               paper("silva", "Workshop participation", year="2022", creators="Silva")]
    prior = ("Park (2019) reported a change of -8.5% in 142 participants [0].\n"
             "Silva (2022) reported a change of 11% in 310 participants [1].")
    wrong = table.replace("2019", "2022")
    request_text = "Fasse das tabellarisch auf Deutsch zusammen."
    q = conversation("Compare Park 2019 and Silva 2022", catalog, prior, wrong, table,
                     modes=[("transform_only", request_text)])
    result = list(q.get_response(request_text, "chat"))[-1]
    assert result["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"].splitlines()[2:] == table.splitlines()[2:]
    assert len(q.response_generator.client_manager.calls) == 3
    # The editor's system prompt owns citation syntax, including when it uses explicit tokens.
    instruction = q.response_generator.client_manager.calls[-1]["messages"][-1]["content"].split("User request:")[-1]
    assert "[n]" not in instruction and "[0]" not in instruction


@pytest.mark.parametrize("source,edit", [("1,234", "1.234"), ("1.234", "1,234"), ("1,234", "1234"),
                                          ("-12.5%", "12,5%"), ("-12.5%", "-12,5")])
def test_decimal_localization_does_not_infer_thousands_or_drop_units(source, edit):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = CHANGE.replace("-12.5%", source)
    saved = check_answer(prior, studies, {"0", "1"}, initial=True)
    assert saved and not check_answer(prior.replace(source, edit), saved, {"0", "1"})


def test_one_sentence_can_keep_two_studies_and_their_measurements():
    sentence = "Allen (2020) reported -12.5% [0], while Baker (2021) reported 35% [1]."
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], CHANGE, sentence,
                     modes=[("transform_only", "Shorten this to a sentence.")])
    result = list(q.get_response("Shorten this to a sentence.", "chat"))[-1]
    assert result["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == sentence
    calls = q.response_generator.client_manager.calls
    assert "its own line" in calls[0]["messages"][-1]["content"]
    assert "its own line" not in calls[-1]["messages"][-1]["content"]


def test_generic_catalog_prefixes_do_not_replace_a_group_author_or_name_studies():
    papers = [paper("os", "Open Science: A primer"), paper("rate", "Replication rates: A note"),
              paper("rr", "Registered report: Survey on attitudes and experiences"),
              paper("sharing", "Data sharing: A review")]
    assert match(QUESTION, CATALOG + papers)[0] == [OSC, CAM, GUIDE]
    assert not match("What is the difference between open science and data sharing?", papers)[0]
    assert not comparison_groups("In Table 1, summarize Allen 2020", [ALLEN])
    assert not comparison_groups("Summarize Study 1 from Allen 2020", [ALLEN])


def test_wrapped_node_without_metadata_keeps_source_document_identity():
    from llama_index.core.schema import NodeRelationship, NodeWithScore, RelatedNodeInfo, TextNode

    catalog = [paper("a", "", year="2020", creators="Allen"), paper("b", "", year="2021", creators="Baker")]
    nodes = [NodeWithScore(node=TextNode(relationships={NodeRelationship.SOURCE: RelatedNodeInfo(node_id=x)}))
             for x in ("b", "a")]
    studies = study_sources("Compare Allen 2020 and Baker 2021", "", catalog, nodes)
    assert [s["ids"] for s in studies.values()] == [["1"], ["0"]]


def test_ambiguous_candidate_does_not_capture_a_new_methods_question():
    previous = {"Baker (2021)": {"ambiguous": True, "ids": ["1"], "keys": ["b"]},
                "Allen (2020)": {"ambiguous": False, "ids": ["0"], "keys": ["a"]}}
    lookup = ReferenceLookup([ALLEN, BAKER], {}, {}, None, None, None)
    assert not lookup.clarify("What methods did Forest Canopy use?", previous)
    assert lookup.clarify("Forest Canopy", previous)["Allen (2020)"] == [ALLEN]
    assert lookup.clarify("What about Forest Canopy?", previous)["Allen (2020)"] == [ALLEN]


def test_standard_headers_and_caveats_keep_signed_values_and_roles():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = ("**Allen (2020) [0]**\n- Mean 8 ms (SD 3 ms), d = 0.45, range 20-30%.\n"
             "Subgroup results were not reported [0].\nBaker (2021) found 35% [1].")
    saved = check_answer(prior, studies, {"0", "1"}, initial=True)
    assert saved and not saved["Allen (2020)"]["uncertain"]
    table = """| Study | M (ms) | SD (ms) | Cohen's d | Rate |
|---|---|---|---|---|
| Allen (2020) [0] | 8 | 3 | 0.45 | 20–30% |
| Baker (2021) [1] | — | — | — | 35% |"""
    assert check_answer(table, saved, {"0", "1"})
    assert not check_answer(table.replace("20–30%", "-30%"), saved, {"0", "1"})
    assert not check_answer(table.replace("35%", "86% (Baker 2014)"), studies, {"0", "1"}, initial=True)


def test_cannot_borrow_another_studys_caveat_or_citation():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    chunks = {"0", "1", "9"}
    saved = check_answer(CHANGE, studies, chunks, initial=True)
    assert not check_answer("Baker (2021) is unavailable [1]. Allen (2020) found 99%.", studies, chunks, initial=True)
    assert not check_answer(CHANGE.replace("[0]", "[0][9]"), saved, chunks)
    assert not check_answer(CHANGE.replace("Baker (2021)", "Allen (2020) and Baker (2021)"), saved, chunks)


def test_distinct_titles_by_same_author_in_same_year_survive_as_two_rows():
    second = paper("second", "Forest Canopy: An experiment", year="2020", creators="Allen")
    question = "Compare River Delta (Allen 2020) with Forest Canopy (Allen 2020)"
    prior = "River Delta (2020) found 35% [0]. Forest Canopy (2020) found 62% [1]."
    table = """| Study | Percentage |
|---|---|
| River Delta (2020) [0] | 35 |
| Forest Canopy (2020) [1] | 62 |"""
    q = conversation(question, [ALLEN, second], prior, table.replace("[1]", "[0]"), table,
                     modes=[("transform_only", "table")])
    result = list(q.get_response("Make a table", "chat"))[-1]
    assert result["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_uncertainty_and_invalid_citations_in_prose():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": True}}
    prior = "Allen (2020) found 35% [0]. Baker (2021) is ambiguous [1]."
    assert check_answer(prior, studies, {"0", "1"}, initial=True)
    assert not check_answer(prior.replace("is ambiguous", "found an increase"), studies, {"0", "1"}, initial=True)
    assert not check_answer(prior.replace("[0]", "[0][9]"), studies, {"0", "1"}, initial=True)


def test_concepts_and_numbered_sections_are_not_required_studies():
    assert not comparison_groups("What did Camerer et al. (2018) mean by 'successful replication'?", CATALOG)
    assert not comparison_groups('Did Allen (2020) report "p-hacking"?', [ALLEN])
    for prefix in ("Did Study 2", "For Study 2,", "From Table 1,", "Does Phase 2", "The Experiment 1"):
        groups = comparison_groups(f'{prefix} compare Allen 2020 and Baker 2021 on "successful replication".',
                                   [ALLEN, BAKER])
        assert list(groups) == ["Allen (2020)", "Baker (2021)"]


@pytest.mark.parametrize("wrong", ["(Klein et al., 2014)", "Klein 2014", "Klein et al., 2014", "Klein (2014)"])
def test_wrong_year_cannot_seed_the_measurements_for_a_later_edit(wrong):
    bad = PRIOR.split("Klein")[0] + f"{wrong} found 86% across 13 studies [2]."
    retry = PRIOR.split("An earlier")[0].strip().replace("[0]", "【0】")
    q = conversation(QUESTION, CATALOG, bad, retry)
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == retry.replace("【0】", "[0]")
    assert saved["citations"]["studies"]["Klein et al. (2018)"]["uncertain"]


def test_retry_normalizes_grouped_citations_before_study_checks():
    prior = PRIOR.split("Klein")[0] + "Klein et al. (2018) is ambiguous [2, 3]."
    evidence = {}
    q = conversation(QUESTION, [*CATALOG, LABS], "Uncited.", prior, evidence=evidence)
    assert evidence["raw"] == prior
    assert evidence["answer"] == q.chat_manager.messages[-1]["content"]
    assert q.chat_manager.messages[-1]["content"].endswith("ambiguous [2][3].")


def test_cited_heading_can_repeat_its_own_name_and_keep_a_missing_value():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = "Allen (2020) [0]\nAllen reported 35%.\nBaker (2021) reported — [1]."
    saved = check_answer(prior, studies, {"0", "1"}, initial=True)
    assert saved and saved["Baker (2021)"]["uncertain"]
    assert not saved["Allen (2020)"]["uncertain"]
    switched = prior.replace("Allen reported", "Baker reported")
    assert not check_answer(switched, studies, {"0", "1"}, initial=True)
    attributed = switched.replace("35%.", "35% [1].")
    assert not check_answer(attributed, studies, {"0", "1"}, initial=True)  # Baker also says unavailable
    changed = check_answer(attributed.replace("Baker (2021) reported — [1]", "Allen (2020) reported — [0]"),
                           studies, {"0", "1"}, initial=True)
    assert changed and changed["Baker (2021)"]["claims"][0]["facts"][0][:2] == ("35", "%")
    assert not any(c["facts"] for c in changed["Allen (2020)"]["claims"])
    assert not check_answer(prior.replace("reported —", "found an increase"), saved, {"0", "1"})


def test_mean_abbreviation_is_not_a_length_unit():
    prior = "Allen (2020) reported M = 4.2, SD = 1.1 [0]. Baker (2021) reported M = 5.3, SD = 0.9 [1]."
    table = """| Study | Mean (M) | SD |
|---|---|---|
| Allen (2020) [0] | 4.2 | 1.1 |
| Baker (2021) [1] | 5.3 | 0.9 |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, table.replace("(M)", "(m)"),
                     table, modes=[("transform_only", "table")])
    assert list(q.get_response("Tabulate the results", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("connector", ["while", "compared to", "unlike", "versus", "with"])
def test_trailing_citation_before_a_conjunction_does_not_claim_the_next_number(connector):
    prior = f"Allen (2020) found a decline [0], {connector} 35% improved in Baker (2021) [1]."
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior)
    studies = q.chat_manager.messages[-1]["citations"]["studies"]
    assert not studies["Allen (2020)"]["claims"][0]["facts"]
    assert studies["Baker (2021)"]["claims"][0]["facts"][0][:2] == ["35", "%"]


def test_polite_reordering_keeps_all_rows_and_their_own_measurements():
    prior = "Allen (2020) found a decline [0], compared to 35% in Baker (2021) [1]."
    table = "| Study | Rate |\n|---|---|\n| Baker (2021) [1] | 35% |\n| Allen (2020) [0] | Decline |"
    swapped = table.replace("35%", "Decline").replace("[0] | Decline", "[0] | 35%")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, swapped, table,
                     modes=[("transform_only", "table")])
    assert list(q.get_response("Just put Baker (2021) first in the table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("correct_first", [True, False])
@pytest.mark.parametrize("prior,a,b", [
    ("As documented in the secondary analysis from Allen (2020) [0], 14% improved, while Baker (2021) [1] reported no change.",
     "14%", "No change"),
    ("In Allen (2020) [0], 14% improved — Baker (2021) [1] reported no change.", "14%", "No change"),
    ("Allen (2020) reported 14% [0] — Baker (2021) [1] reported 35%.", "14%", "35%"),
    ("Participation declined in Allen (2020) [0] while 35% improved in Baker (2021) [1].", "Decline", "35%"),
    ("Baker (2021) found a decline [1] — compared with 14% in Allen (2020) [0].", "14%", "Decline"),
    ("35% improved in Baker (2021) [1] versus 14% in Allen (2020) [0].", "14%", "35%"),
    ("Among 240 participants in Allen (2020) [0], 14% improved, whereas Baker (2021) [1] reported no change.",
     "14%", "No change"),
    ("Despite missing baseline data in Baker (2021) [1], 35% improved, while Allen (2020) [0] found a decline.",
     "Decline", "35%"),
    ("Allen (2020) found a decline [0], while 35% improved, Baker (2021) [1] reported.", "Decline", "35%"),
    ("Allen (2020) found a decline [0], while 35% improved — Baker (2021) [1] reported.", "Decline", "35%"),
    ("In the large replication by Allen (2020) [0], 14% improved, whereas Baker (2021) [1] reported no change.",
     "14%", "No change"),
    ("Among younger adults in Baker (2021) [1], 35% improved, while there was no change in Allen (2020) [0].",
     "No change", "35%"),
    ("The replication team led by Allen (2020) [0] found 14% and Baker (2021) [1] reported a decline.",
     "14%", "Decline"),
    ("According to Allen (2020) [0], 14% improved, while Baker (2021) [1] reported no change.", "14%", "No change"),
    ("In Baker (2021) [1], 35% improved, while 14% improved in Allen (2020) [0].", "14%", "35%"),
    ("The rate in Allen (2020) [0] was 14%, while Baker (2021) [1] reported 35%.", "14%", "35%"),
    ("The replication rate in Baker (2021) [1] was 35%, while Allen (2020) [0] reported no change.", "No change", "35%"),
    ("Allen (2020) [0] reported 14% and Baker (2021) [1] reported 35%.", "14%", "35%"),
    ("Participation declined in Allen (2020) [0] while 35% improved in Baker (2021) [1] overall.", "Decline", "35%"),
    ("Participation declined in Allen (2020) [0], while 35% improved, as reported in Baker (2021) [1].", "Decline", "35%"),
    ("The Allen (2020) study [0] found 14%, while 35% improved in Baker (2021) [1].", "14%", "35%"),
    ("Allen (2020) [0] found a decline, while no rate was reported in Baker (2021) [1].", "Decline", "Unavailable"),
    ("Allen (2020) found 14%. [0] Baker (2021) found 35%. [1]", "14%", "35%"),
    ("Baker (2021) found 35%.\n[1] Allen (2020) found 14%.\n[0]", "14%", "35%"),
    ("Allen (2020) found 14%\n[0] Baker (2021) found 35%\n[1]", "14%", "35%"),
    ("Summary. [0] Allen (2020) found 14%. [1] Baker (2021) found 35%.", "14%", "35%"),
    ("[0] Allen (2020) found 14%. [1] Baker (2021) found 35%.", "14%", "35%"),
    ("[1] Baker (2021) found 35%.\n[0] Allen (2020) found 14%.", "14%", "35%"),
])
def test_cited_clause_owns_measurement_in_saved_table(prior, a, b, correct_first):
    def table(x, y):
        return f"| Study | Outcome |\n|---|---|\n| Allen (2020) [0] | {x} |\n| Baker (2021) [1] | {y} |"

    good, swapped = table(a, b), table(b, a)
    drafts = [good, swapped] if correct_first else [swapped, good]
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, *drafts,
                     modes=[("transform_only", "table")])
    result = list(q.get_response("Put the results in a table.", "chat"))[-1]
    assert result["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == good
    assert len(q.response_generator.client_manager.calls) == (2 if correct_first else 3)


@pytest.mark.parametrize("prior", [
    "Allen (2020) found a decline [0], 35% improved, Baker (2021) [1] reported.",
    "Allen (2020) found a decline [0], 35% improved — Baker (2021) [1] reported.",
    "Allen (2020) found 14% [0], in 120 participants, Baker (2021) [1] found 35%.",
    "Allen (2020) [0] found 14%, across 120 participants, Baker (2021) [1] found 35%.",
    "Allen (2020) [0] reported 14% whereas among 120 people, Baker (2021) [1] reported 35%.",
    "Among 240 participants in Allen (2020) [0], 14% improved whereas no change was seen in Baker (2021) [1].",
    "Allen (2020) reported 14% [0]. Baker (2021) reported 35% [1], whereas another study reported 86%.",
    "Allen (2020) [0] tested 100 studies, 36% while 62% replicated in Baker (2021) [1].",
    "Allen (2020) found 35% [0]. An earlier project reported 86%. Baker (2021) found 62% [1].",
    "Allen (2020) [0] 14% versus 35% Baker (2021) [1].",
    "According to Allen (2020) [0], 14% improved whereas there was no change in Baker (2021) [1].",
    "Allen (2020) found 14%. [1] Baker (2021) found 35%. [0]",
    "Allen (2020) found 14%.\n\n[0] Baker (2021) found 35%. [1]",
])
def test_ambiguous_measurement_between_labels_requires_retry(prior):
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, CHANGE)
    assert q.chat_manager.messages[-1]["content"] == CHANGE


def test_first_uncited_caveat_and_comparison_introduction_are_separate_from_evidence():
    for separator in ("\n", " "):
        prior = f"Many Labs 2 is unavailable.{separator}[0] Allen (2020) found 35%."
        q = conversation("Compare Many Labs 2 and Allen 2020", [ALLEN], prior)
        studies = q.chat_manager.messages[-1]["citations"]["studies"]
        assert studies["Many Labs 2"]["uncertain"] and studies["Many Labs 2"]["claims"] == []
    intro = "Here is a comparison of Allen (2020) and Baker (2021):\n"
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], intro + CHANGE)
    assert q.chat_manager.messages[-1]["content"] == intro + CHANGE


def test_missing_project_number_in_caveat_cannot_supply_a_count():
    from just_os.study_comparison import check_answer

    prior = PRIOR.split("Klein")[0] + ("Klein et al. (2018) is ambiguous: the retrieved paper is a practical "
                                       "guide to transparency [2], not Many Labs 2, and reports no rate.")
    q = comparison(prior=prior)
    snapshot = q.chat_manager.messages[-1]["citations"]
    study = snapshot["studies"]["Klein et al. (2018)"]
    assert study["uncertain"] and not any(c["facts"] for c in study["claims"])
    table = GOOD.replace("Ambiguous, no rate in the guide", "Retrieved guide, not Many Labs 2; no rate")
    bullets = PRIOR.split("Klein")[0] + "- Klein et al. (2018): Ambiguous (guide, not Many Labs 2; no rate) [2]"
    for edit in (prior, bullets, table):
        assert check_answer(edit, snapshot["studies"], snapshot["chunks"])
        assert not check_answer(edit.replace("Many Labs 2", "Many Labs 3"), snapshot["studies"], snapshot["chunks"])
    q.response_generator.client_manager = FakeClient(completion(table.replace("Unavailable", "2")), completion(table))
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("noun", ["studies", "psychology studies"])
def test_study_counts_and_copied_year_range_are_preserved(noun):
    prior = (f"Open Science Collaboration (2015) replicated 100 {noun} and found 36% [0].\n"
             "Camerer et al. (2018) replicated 21 social science experiments in Nature and Science (2010–2015) "
             "and found 62% [1].")
    table = """| Project | Studies | Rate | Scope |
|---|---|---|---|
| Open Science Collaboration (2015) [0] | 100 | 36% | Psychology |
| Camerer et al. (2018) [1] | 21 | 62% | Nature and Science (2010–2015) |"""
    q = conversation("Compare Open Science Collaboration (2015) and Camerer et al. (2018)",
                     [OSC, CAM], prior, table.replace("2010–2015", "2011–2015"), table,
                     modes=[("transform_only", "table")])
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_distinct_dois_override_a_shared_title_without_a_work_identifier():
    first = paper("first", "Bayes Factors", "10.1234/one", "2020", "Allen")
    second = paper("second", "Bayes Factors", "10.1234/two", "2021", "Baker")
    for label in ("Allen 2020", first.doi):
        groups = comparison_groups(f"Compare {label} and {second.doi}", [first, second])
        assert list(groups.values()) == [[first], [second]]


def test_title_clarification_excludes_the_guide_even_without_project_authors():
    indexed = paper("indexed", LABS.title, LABS.doi, "2018")
    for question in (QUESTION.replace("Klein et al. (2018)", "Klein et al. (2018; Many Labs 2)"),
                     QUESTION.replace("Klein et al. (2018)", "Klein et al. (Many Labs 2, 2018)"),
                     QUESTION.replace("Klein et al. (2018)", "Many Labs 2 by Klein et al. (2018)"),
                     QUESTION.replace("Klein et al. (2018)", "Klein et al. (2018, Many Labs 2)"),
                     QUESTION.replace("Klein et al. (2018)", "Many Labs 2 (Klein et al., 2018)"),
                     QUESTION.replace("Klein et al. (2018)", "Klein et al. (2018) (Many Labs 2)"),
                     QUESTION.replace("Klein et al. (2018)", 'the paper "Many Labs 2" (Klein et al., 2018)'),
                     QUESTION + " By Klein I mean 'Many Labs 2'."):
        for projects in ([], [indexed]):
            groups = comparison_groups(question, CATALOG + projects)
            assert list(groups.values()) == [[OSC], [CAM], projects]


def test_instructions_and_sentence_openers_do_not_change_study_names():
    for instruction in ("highlight top 3 differences", "cite at least 2 passages", "use APA 7 format"):
        assert not comparison_groups(f"Summarize Allen 2020 and {instruction}.", [ALLEN])
    for opener in ("Does", "Between", "In"):
        groups = comparison_groups(f"{opener} Open Science Collaboration (2015) and Allen (2020)", [ALLEN])
        assert groups == {"Open Science Collaboration (2015)": [], "Allen (2020)": [ALLEN]}


def test_same_author_different_years_keep_separate_evidence():
    question = "Compare Klein et al. (2014) and Klein et al. (2018)"
    prior = ("Klein et al. (2014) found 86% across 13 studies [0].\n"
             "Klein et al. (2018) found 54% across 28 studies [1].")
    table = """| Study | Rate |
|---|---|
| Klein et al. (2018) [1] | 54% |
| Klein et al. (2014) [0] | 86% |"""
    q = conversation(question, [EARLIER, LABS], prior, table.replace("54%", "86%"), table,
                     modes=[("transform_only", "table")])
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_third_study_does_not_shift_a_result_to_the_first():
    prior = ("Participation declined in Allen (2020) [0], while 35% improved in Baker (2021) [1], "
             "and Camerer (2018) [2] found 62%.")
    table = """| Study | Result |
|---|---|
| Allen (2020) [0] | Decline |
| Baker (2021) [1] | 35% |
| Camerer (2018) [2] | 62% |"""
    swapped = table.replace("35%", "Decline").replace("[0] | Decline", "[0] | 35%")
    q = conversation("Compare Allen 2020, Baker 2021 and Camerer 2018", [ALLEN, BAKER, CAM], prior, swapped, table,
                     modes=[("transform_only", "table")])
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("prior", [
    "Among 240 people in Allen (2020) [0], 14% improved, whereas among 120 people, [1] Baker (2021) found 35%.",
    "Among 240 people in Allen (2020) [0], 14% improved, whereas among 120 in Baker (2021) [1], 35% improved.",
    "Among 120 people in [1] Baker (2021), 35% improved, while among 240 in [0] Allen (2020), 14% improved.",
    "Allen (2020) found 14% in 240 people [0], while Baker (2021) found 35% in 120 people [1].",
    "Among 120 people in Baker (2021) [1], 35% improved, compared with 14% in Allen (2020) [0] (240 people).",
])
def test_sample_and_outcome_stay_together_in_reordered_rows(prior):
    table = """| Study | Participants | Outcome |
|---|---|---|
| Baker (2021) [1] | 120 | 35% |
| Allen (2020) [0] | 240 | 14% |"""
    swapped = table.replace("14%", "35%").replace("120 | 35%", "120 | 14%")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, swapped, table,
                     modes=[("transform_only", "table")])
    assert list(q.get_response("Put Baker first in the table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("heading", ["Table 1.\n", "### Figure 2\n", "**Table 3.** ", "Section 4: Results\n"])
def test_numbered_caption_does_not_claim_the_next_study_citation(heading):
    prior = heading + "[0] Allen (2020) found 14%. [1] Baker (2021) found 35%."
    table = """| Study | Outcome |
|---|---|
| Allen (2020) [0] | 14% |
| Baker (2021) [1] | 35% |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior,
                     table.replace("14%", "1"), table, modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == prior
    studies = saved["citations"]["studies"]
    assert [c["facts"] for s in studies.values() for c in s["claims"]] == [[["14", "%", ""]], [["35", "%", ""]]]
    assert list(q.get_response("Tabulate those findings", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("bad_last", [
    "Klein et al. (2018) is a practical guide. Martinez found 86% [2].",
    "Klein et al. (2018) is a practical guide.\nMartinez found 86% [2].",
    "Klein et al. (2018) [2] is a practical guide (Many Labs 1 found 86%).",
    "Klein et al. (2018) [2] is a practical guide, and Many Labs 1 found 86%.",
    "Klein et al. (2018) [2] is a practical guide (Many Labs 1: 86%).",
    "Klein et al. (2018) [2] reported no change and a 3-site audit observed 86%.",
    "Klein et al. (2018) [2] reported no change and Martinez, in a follow-up, reported 86%.",
    "Klein et al. (2018) reported no change (86% in Martinez's study) [2].",
    "Klein et al. (2018) [2] is a practical guide to transparency (an earlier project found 86%).",
    "Klein et al. (2018) [2] reports no change and other researchers observe 86%.",
    "Klein et al. (2018) [2] reported no change, with 86% reported by an earlier project.",
    "Klein et al. (2018) found no change (others found 86%) [2].",
    "No rate was reported for Klein et al. (2018) [2] (86% in an earlier project).",
    "Klein et al. (2018) [2] according to an unrelated registry, 86%.",
    "Klein et al. (2018) [2] berichteten keine Änderung und andere Forscher berichteten 86%.",
    "Klein et al. (2018) [2] no informaron cambios y otros investigadores observaron 86%.",
    "Klein et al. (2018) is a guide with no rate; another project reported 86% [2].",
    "Klein et al. (2018) is ambiguous. An earlier project reported 86% [2].",
    "Klein et al. (2018) is a guide with no rate [2]. An earlier project reported 86% [2].",
    "**Klein et al. (2018)** [2]\n- The guide reports no rate.\n- An earlier project reported 86%.",
    "**Klein et al. (2018)**\n- The guide reports no rate.\n- An earlier project reported 86% [2].",
    "Klein et al. (2018) [2] reports no rate (an earlier project reported 86%).",
    "Klein et al. (2018) [2] reports no rate, although an earlier project reported 86%.",
    "Klein et al. (2018) [2] is a guide with no rate. An earlier project reported 86%.",
    "Klein et al. (2018) [2] is a guide with no rate; another study reported 86%.",
    "Klein et al. (2018) is a guide with no rate, whereas another study reported 86% [2].",
    "[2] Klein et al. (2018) is a guide with no rate and another study reported 86%.",
    "Klein et al. (2018) [2] is a guide with no rate, whereas another study reported 86%.",
    "Klein et al. (2018) [2] is a guide with no rate — another project reported 86%.",
    "Klein et al. (2018) [2]\nAn earlier study reported 86%.",
    "Schweinsberg 2016 found 86% [2].",
    "Klein et al. (2018) is ambiguous; Schweinsberg et al. 2016 found 86% [2].",
])
def test_wrong_project_cannot_supply_a_rate_to_saved_history_or_table(bad_last):
    prior = PRIOR.split("An earlier")[0].strip()
    bad = PRIOR.split("Klein")[0] + bad_last
    wrong_table = GOOD.replace("Ambiguous, no rate in the guide", "86%")
    q = conversation(QUESTION, CATALOG, bad, prior, wrong_table, GOOD, modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == prior
    klein = saved["citations"]["studies"]["Klein et al. (2018)"]
    assert klein["uncertain"] and not any(c["facts"] for c in klein["claims"])
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == GOOD


@pytest.mark.parametrize("first", [
    "Open Science Collaboration (2015) reported 36% across 100 studies [0]",
    "Open Science Collaboration (2015) [0] reported 36% across 100 studies",
])
def test_introductory_count_belongs_to_the_second_study(first):
    prior = (first + ", whereas across 21 studies, Camerer et al. (2018) [1] reported 62%.\n"
             "Klein et al. (2018) is ambiguous; the guide reports no rate [2].")
    wrong = GOOD.replace("21 | 62%", "— | 62%").replace("100 | 36%", "21 | 36%")
    q = conversation(QUESTION, CATALOG, prior, wrong, GOOD, modes=[("transform_only", "table")])
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == GOOD


def test_numbered_caveat_does_not_cancel_an_uncited_count_elsewhere():
    prior = PRIOR.split("Klein")[0] + "Klein et al. (2018) is ambiguous: the guide [2], not Many Labs 2, has no rate."
    bad = prior.replace("[1].", "[1], and 2 studies were excluded.")
    q = conversation(QUESTION, CATALOG, bad, prior)
    assert q.chat_manager.messages[-1]["content"] == prior


@pytest.mark.parametrize("other", [
    "Schweinsberg 2016", "Schweinsberg et al. 2018", "Schweinsberg's 2016 study", "Klein’s 2014 study",
    "Klein et al.'s 2014 study", "Many Labs 1, 2014",
])
def test_other_author_cannot_seed_numbers_in_prose_or_tables(other):
    from just_os.study_comparison import check_answer

    snapshot = comparison().chat_manager.messages[-1]["citations"]
    for draft in (PRIOR.split("Klein")[0] + f"{other} found 86% [2].",
                  GOOD.replace("Ambiguous, no rate in the guide", f"{other} found 86%")):
        assert not check_answer(draft, snapshot["studies"], snapshot["chunks"], initial=True)


@pytest.mark.parametrize("claim", [
    "Baker (2021) [1] reported 37% and other researchers reported 89%.",
    "Baker (2021) [1] reported 37%, yet another team reported 89%.",
    "[1] Baker (2021) measured 37%, a regional survey recorded 89%.",
    "Baker (2021) found 37% alongside a registry estimate of 89% [1].",
    "Baker (2021) reported 37% with a separate survey finding 89 participants [1].",
    "Baker (2021) [1] examined 37 studies and earlier studies reported 89%.",
])
def test_new_assertion_cannot_lend_a_second_result_to_the_cited_study(claim):
    prior = "Allen (2020) reported 14% [0]. Baker (2021) [1] reported 37%."
    bad = prior.split("Baker")[0] + claim
    table = """| Study | Outcome |
|---|---|
| Baker (2021) [1] | 37% |
| Allen (2020) [0] | 14% |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], bad, prior,
                     table.replace("37%", "89%"), table, modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == prior
    assert saved["citations"]["studies"]["Baker (2021)"]["claims"][0]["facts"] == [["37", "%", ""]]
    assert list(q.get_response("Put that into a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("result", [
    "37% to 49%", "37–49%", "37%, 43%, and 49%", "3e−5 and 4e−5",
    "M = 4.1 ms and SD = 1.3 ms", "37% (95% CI 31%–44%)",
    "37% at baseline and 49% at follow-up", "37% at baseline, 41% at 3 months, and 49% after 6 months",
    "37% in control versus 49% in treatment", "37 of 100 participants (37%)",
    "14% versus 20% in treatment and control", "37% at baseline vs. 49% at follow-up",
    "reported a 28% improvement (n = 320)", "found 24% adherence at baseline and 58% at follow-up",
    "found 38% in Study 1 and 44% in Study 2", "found 51% in Experiment 1 and 56% in Experiment 2",
    "untersuchte 120 Teilnehmende und fand eine Rate von 28%", "a évalué 120 participants et a trouvé 28%",
    "analizó 120 participantes y encontró un 28%", "beoordeelde 120 deelnemers en vond 28%",
    "avaliou 120 participantes e encontrou 28%", "100 participants, of whom 37% replicated", "100 studies, of which 37% replicated",
])
def test_related_measurements_stay_together_in_prose_and_tables(result):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    chunks = {"0", "1"}
    prior = f"Allen (2020) reported 14% [0]. Baker (2021) [1] reported {result}."
    table = f"""| Study | Outcome |
|---|---|
| Baker (2021) [1] | {result} |
| Allen (2020) [0] | 14% |"""
    saved = check_answer(prior, studies, chunks, initial=True)
    assert saved and check_answer(table, saved, chunks)
    assert not check_answer(table.replace(result, f"{result}, a registry reported 89%"), studies, chunks, initial=True)


def test_initial_table_keeps_uncertainty_and_rejects_an_inconsistent_year():
    question = "Compare Camerer 2018 and Klein 2018"
    table = """| Study | Year | Studies | Rate |
|---|---|---|---|
| Camerer (2018) [0] | 2018 | 21 | 62% |
| Klein (2018) [1] | 2018 | Unavailable (not Many Labs 2) | No rate in the guide |"""
    wrong_year = table.replace("[1] | 2018", "[1] | 2014")
    wrong_count = table.replace("Unavailable (not Many Labs 2)", "2")
    q = conversation(question, [CAM, GUIDE], wrong_year, table, wrong_count, table,
                     modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == table
    study = saved["citations"]["studies"]["Klein (2018)"]
    assert study["uncertain"] and not any(c["facts"] for c in study["claims"])
    assert list(q.get_response("Repeat the table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("noun", ["samples", "sample", "respondents", "patients", "subjects"])
def test_sample_counts_and_continuations_are_owned_by_their_study(noun):
    prior = (f"Among 2020 {noun} in Allen (2020) [0], 14% improved. "
             "Baker (2021) [1] reported 37%. The sample size was 145 participants.")
    table = """| Study | Count | Outcome |
|---|---|---|
| Allen (2020) [0] | 2020 | 14% |
| Baker (2021) [1] | 145 | 37% |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior,
                     table.replace("145", "2020"), table, modes=[("transform_only", "table")])
    assert list(q.get_response("Tabulate those findings", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("statement", [
    "Baker (2021) [1] reported no change and other researchers reported 89%.",
    "Baker (2021) reported no change [1], yet independent investigators reported 89%.",
    "Baker (2021) reported no change and earlier studies reported 89% [1].",
    "[1] Baker (2021) found a decline, a separate study estimated 89%.",
    "Baker (2021) saw no improvement, with a registry showing 89% [1].",
])
def test_qualitative_result_cannot_acquire_another_studys_only_number(statement):
    first = "Allen (2020) reported 14% [0]. "
    good = first + "Baker (2021) [1] reported no change."
    table = """| Study | Outcome |
|---|---|
| Baker (2021) [1] | No change |
| Allen (2020) [0] | 14% |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], first + statement, good,
                     table.replace("No change", "89%"), table, modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == good
    assert not any(c["facts"] for c in saved["citations"]["studies"]["Baker (2021)"]["claims"])
    assert list(q.get_response("Put those results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("result", [
    "reported 37%", "reported a replication rate of 37%", "reported that 37% improved",
    "recruited participants and found 37%", "found no change and reported 37% retention",
    "observed no benefit and recorded a rate of 37%", "analyzed the data and then observed 37%",
    "tested 120 participants and observed 37% improvement",
])
def test_first_measurement_has_a_local_predicate_in_prose_and_table_cells(result):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    chunks = {"0", "1"}
    table = """| Study | Outcome |
|---|---|
| Baker (2021) [1] | %s |
| Allen (2020) [0] | 14%% |"""
    prior = f"Allen (2020) reported 14% [0]. Baker (2021) {result} [1]."
    saved = check_answer(prior, studies, chunks, initial=True)
    assert saved and check_answer(table % result, saved, chunks)
    assert check_answer(table % result, studies, chunks, initial=True)
    foreign = "reported no change and a different team " + result
    assert not check_answer(table % foreign, studies, chunks, initial=True)
    assert not check_answer(table % foreign, saved, chunks)


@pytest.mark.parametrize("separator", [". ", "; ", ";", "! ", "? "])
def test_a_second_sentence_cannot_supply_an_unattributed_measurement_in_a_cell(separator):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    table = f"""| Study | Result |
|---|---|
| Allen (2020) [0] | 14% |
| Baker (2021) [1] | 37.5%{separator}89% in another study |"""
    assert not check_answer(table, studies, {"0", "1"}, initial=True)


@pytest.mark.parametrize("statement,number,unit,role", [
    ("reported a successful replication in 37% of cases", "37", "%", ""),
    ("estimated a correlation of 0.37", "0.37", "", "correlation"),
    ("collected data from 120 participants", "120", "", "sample"),
    ("obtained a pooled prevalence estimate of 45%", "45", "%", "pooled prevalence estimate"),
    ("described an unexpected disparity (g = 0.45)", "0.45", "", ""),
    ("conducted preregistered interviews with 172 students", "172", "", ""),
    ("described recruitment and retention among 172 women", "172", "", ""),
    ("estimated the effect using 37 trials", "37", "", "studies"),
    ("reported that the participants' scores increased 37%", "37", "%", ""),
    ("observed treatment success approaching 37%", "37", "%", "treatment"),
    ("reported a response rate exceeding 37%", "37", "%", "rate"),
    ("beobachtete einen Rückgang um 45%", "45", "%", ""),
    ("analizó información de 172 sujetos", "172", "", ""),
    ("a identifié une amélioration chez 45% des patients", "45", "%", ""),
    ("observou efeitos em 45% dos casos", "45", "%", ""),
])
@pytest.mark.parametrize("form", ["[1] Baker (2021) {}", "Baker (2021) [1] {}", "Baker (2021) {} [1]"])
def test_single_cited_result_survives_unfamiliar_wording_and_edits(statement, number, unit, role, form):
    value = number + unit + {"sample": " participants", "studies": " trials"}.get(role, "")
    prior = "Allen (2020) found 14% [0]. " + form.format(statement) + "."
    table = f"""| Study | Result |
|---|---|
| Baker (2021) [1] | {value} |
| Allen (2020) [0] | 14% |"""
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, table,
                     modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == prior
    claim, = saved["citations"]["studies"]["Baker (2021)"]["claims"]
    assert claim == {"refs": ["1"], "facts": [[number, unit, role]]}
    from just_os.study_comparison import check_answer
    snapshot = saved["citations"]
    assert not check_answer(table.replace(value, number + " ms"), snapshot["studies"], snapshot["chunks"])
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_possessive_citations_and_multi_measurement_results_keep_the_original_rows():
    question = "Compare Open Science Collaboration's (2015), Camerer et al.’s (2018) and Klein et al.'s (2018) findings."
    assert match(question, CATALOG) == ([OSC, CAM, GUIDE], "authors")
    for first in ("replicated 100 psychology studies and found a 36% replication rate",
                  "attempted 100 replications and found 36% succeeded"):
        prior = (f"Open Science Collaboration (2015) [0] {first}.\n"
                 "**Camerer et al. (2018)** [1]\n- Number of studies: 21\n- Replication rate: 62%\n"
                 "Klein et al. (2018) [2] is ambiguous.")
        table = "Table 1 compares the three studies:\n\n" + GOOD
        q = conversation(question, CATALOG, prior, table.replace("62%", "36%"), table,
                         modes=[("transform_only", "table")])
        assert q.chat_manager.messages[-1]["content"] == prior
        assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
        assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("phrase", [
    "stratified by age group and reported 37%",
    "conducted a survey with volunteers and found 37%",
    "screened abstracts, applied strict criteria, and found 37%",
    "compared X and Y and found 37%",
    "evaluated cognitive and behavioral measures in 120 children",
    "evaluated preregistration and registered reports in 100 studies",
    "analyzed data with clinical records from 120 patients",
    "tested 100 studies (overall estimate 36%)",
    "tested Group E and found 37%",
    "a analysé 120 participants en France et a trouvé 28%",
    "evaluó 120 participantes en España y encontró 28%",
    "reported a 14% rate (subgroup data not reported)",
    "reported that, after controlling for age, scores improved by 37%",
    "evaluated open science and data sharing across 37% of labs",
    "reported that, in the preregistered sample, 37% improved",
    "reported a meta-analytic replication rate exceeding 37%",
    "recorded a steady drop in heart rate during 37 seconds",
    "reported a 37% gain, though subgroup effect sizes were not reported",
    "described findings, which showed 37%",
    "reported outcomes for patients who showed a 37% improvement",
])
def test_modifiers_do_not_create_another_source(phrase):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = f"Allen (2020) found 14% [0]. Baker (2021) [1] {phrase}."
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {phrase} |"
    saved = check_answer(prior, studies, {"0", "1"}, initial=True)
    assert saved and check_answer(table, saved, {"0", "1"})
    for wrong in ["According to an unrelated registry, 89%", "A practical guide (an earlier project found 86%)"]:
        assert not check_answer(table.replace(phrase, wrong), studies, {"0", "1"}, initial=True)


@pytest.mark.parametrize("opener,join", [
    ("In 2020", "although"), ("By 2022", "yet"), ("March 2019", "however"),
    ("Im Jahr 2019", "während"), ("En 2019", "tandis que"), ("Among 2020 students", "mientras que"),
    ("Em 2022", "enquanto"), ("In 2021", "terwijl"),
])
def test_background_dates_and_comparison_connectors_preserve_attribution(opener, join):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = f"{opener}, Allen (2020) [0] found 14%, {join} Baker (2021) [1] found 37%."
    table = "| Study | Rate |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | 37% |"
    saved = check_answer(prior, studies, {"0", "1"}, initial=True)
    assert saved and check_answer(table, saved, {"0", "1"})
    assert not check_answer(table.replace("37%", "14%"), saved, {"0", "1"})


@pytest.mark.parametrize("subject", ["Martinez", "martinez", "kelly", "Jones et al.", "Chang and colleagues",
                                     "the replication consortium", "a national audit", "an outside panel",
                                     "Delgado and Wu", "Replication Project 2"])
@pytest.mark.parametrize("finding", ["no change", "a 37% improvement"])
@pytest.mark.parametrize("foreign_first", [False, True])
def test_new_reporting_subject_cannot_supply_a_table_value(subject, finding, foreign_first):
    first = "Allen (2020) reported 14% [0]."
    if foreign_first:
        wrong = f"{first} {subject} reported 89%, but Baker (2021) reported {finding} [1]."
    else:
        wrong = f"{first} Baker (2021) [1] reported {finding} and {subject} observed 89%."
    good = f"- {first}\n- Baker (2021) reported {finding} [1]."
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {finding} |"
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], wrong, good,
                     table.replace(finding, "89%"), table, modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == good
    retry = q.response_generator.client_manager.calls[1]["messages"][-1]["content"]
    assert "- Allen (2020) | River Delta | [cite:0]" in retry
    assert "- Baker (2021) | Forest Canopy | [cite:1]" in retry
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("token", ["[cite:{}]", "[cite: {}]"])
@pytest.mark.parametrize("finding, other", [("14%", "37%"), ("$d = 0.20$", "$d = 0.45$"), ("-12.5%", "12.5%"),
                                            (r"$14\%$", r"$37\%$"), ("$r = .20$ (36%)", "$r = .45$ (62%)")])
def test_explicit_citation_tokens_keep_results_with_their_study(token, finding, other):
    def cited(text):
        return text.replace("[0]", token.format(0)).replace("[1]", token.format(1))

    good = f"- Allen (2020) reported {finding} [0].\n- Baker (2021) reported {other} [1]."
    swapped = good.replace("[0]", "[x]").replace("[1]", "[0]").replace("[x]", "[1]")
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | {finding} |\n| Baker (2021) [1] | {other} |"
    wrong = table.replace(finding, "?").replace(other, finding).replace("?", other)
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], cited(swapped), cited(good),
                     cited(wrong), cited(table), modes=[("transform_only", "table")])
    client = q.response_generator.client_manager
    # History keeps plain source numbers, with an invisible joiner between a formula and its source.
    assert q.chat_manager.messages[-1]["content"].replace("\u2060", "") == good
    assert len(client.calls) == 2
    result = list(q.get_response("Put the results in a table", "chat"))[-1]
    assert result["outcome"] == "answered" and len(client.calls) == 4
    rows = BeautifulSoup(result["message"], "html.parser").select("tbody tr")
    assert [bool(row.select("a")) for row in rows] == [True, True]
    assert "cite" not in BeautifulSoup(result["message"], "html.parser").get_text()
    assert q.chat_manager.messages[-1]["content"].replace("\u2060", "") == table


@pytest.mark.parametrize("line", [
    "{name} reported {value} [cite:{own}] (table [{other}]).",
    "{name} reported {value} [cite:{own}] (table \\[{other}\\]).",
    "{name} reported $x[{other}]$ = {value} [cite:{own}].",
    "{name} used `x[{other}]` and found {value} [cite:{own}].",
    "[{name} [cite:{own}]](https://doi.org/10.1000/{own}) found {value}.",
    "[{name} [preprint]](https://example.org/{own}) found {value} [cite:{own}].",
    "{name} found {value} ([Table [a]](https://example.org/2024/{other})) [cite:{own}].",
    "[{name}][s{own}] found {value} [cite:{own}].",
    "{name} found {value} [cite:{own}], see https://example.org/10.1000/{other}.",
])
@pytest.mark.parametrize("transposed", [False, True])
def test_brackets_and_links_are_not_sources_of_a_comparison(line, transposed):
    def prose(first, second):
        text = "- " + line.format(name="Allen (2020)", value=first, own=0, other=1)
        text += "\n- " + line.format(name="Baker (2021)", value=second, own=1, other=0)
        return text + ("\n\n[s0]: https://example.org/10\n[s1]: https://example.org/11" if "][s" in line else "")

    def table(first, second, source="[cite:0]"):
        rows = [["Study", f"Allen (2020) {source}", "Baker (2021) [cite:1]"], ["Result", first, second]]
        rows = rows if transposed else list(zip(*rows))
        lines = ["| " + " | ".join(row) + " |" for row in rows]
        return "\n".join([lines[0], "|" + "---|" * len(rows[0]), *lines[1:]])

    for wrong in (table("62%", "36%"), table("36%", "62%", "(note [0])"), table("36%", "62%", "`a[0]`")):
        q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prose("36%", "62%"),
                         wrong, table("36%", "62%"), modes=[("transform_only", "table")])
        client = q.response_generator.client_manager
        assert len(client.calls) == 1
        result = list(q.get_response("Put the results in a table", "chat"))[-1]
        assert result["outcome"] == "answered" and len(client.calls) == 3
        assert len(result["metadata"]["references"]) == 2


@pytest.mark.parametrize("note", ["(table [1])", "&#124; 100 studies", r"\| 100 studies", r"(table \[1\])", "`x[1]`", "$x[1]$"])
def test_a_literal_number_stays_with_its_result_in_a_table(note):
    prose = f"- Allen (2020) reported 36% {note} [cite:0].\n- Baker (2021) reported 62% [cite:1]."
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [cite:0] | 36% {note} |\n| Baker (2021) [cite:1] | 62% |"
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prose, table, modes=[("transform_only", "table")])
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert len(q.response_generator.client_manager.calls) == 2


def same_title(key, author, year, work="", title="Estimating Replication"):
    return Paper(key, title, doi=work, work_doi=work, year=year, authors=[author] if author else [])


def lookup_of(*papers):
    return ReferenceLookup(list(papers), {}, {}, None, None, None)


def passages_of(*papers):
    nodes = []
    for p in papers:
        nodes.append(node(p.title))
        nodes[-1].metadata = dict(title=p.title, creators=", ".join(p.authors), pub_year=p.year, doi=p.doi, work_doi=p.work_doi)
    return nodes


PUB, COPY = same_title("pub", "smith", "2020", "10.1037/pub"), same_title("copy", "smith", "2020")
PREPRINT = same_title("preprint", "smith", "2020", "10.1037/pub", title="An Older Title")
SMITH_BAKER = "Compare Smith 2020 and Baker 2021"


@pytest.mark.parametrize("order", list(itertools.permutations(range(4))))
@pytest.mark.parametrize("lookup", [True, False])
def test_versions_and_copies_of_a_work_are_one_study_in_any_order(order, lookup):
    records = [[PUB, COPY, PREPRINT, BAKER][i] for i in order]
    papers = lookup_of(*records).papers if lookup else None
    for found in ([COPY, BAKER], [PREPRINT, BAKER]) if lookup else (records,):
        smith = study_sources(SMITH_BAKER, SMITH_BAKER, papers, passages_of(*found))["Smith (2020)"]
        assert not smith["ambiguous"]
        assert smith["ids"] == [str(i) for i, p in enumerate(found) if p is not BAKER]
    if lookup:
        assert comparison_groups(SMITH_BAKER, papers)["Smith (2020)"][0].doi == "10.1037/pub"
        both = f'Compare "{PREPRINT.title}" (2020) and "{PUB.title}" (2020)'
        assert len(comparison_groups(both, papers)) < 2  # one work is not a comparison with itself


@pytest.mark.parametrize("records, clarification", [
    ([same_title("old", "smith", "2019", "10.1037/pub"), PUB], PUB.title),
    ([PREPRINT, PUB], PUB.title),
    ([PREPRINT, PUB], "10.1037/pub"),
    ([PUB, PREPRINT], PREPRINT.title),
    ([same_title("pub", "smith", "", "10.1037/pub"), COPY], PUB.title),
    ([same_title("pub", "smith", "", "10.1037/pub"), COPY], "10.1037/pub"),
])
@pytest.mark.parametrize("reverse", [False, True])
def test_any_version_clarifies_an_ambiguous_study(records, clarification, reverse):
    other = same_title("other", "smith", "2020", "10.1037/other", title="Quite Another Subject")
    lookup = lookup_of(*(reversed(records) if reverse else records), other, BAKER)
    studies = study_sources(SMITH_BAKER, SMITH_BAKER, lookup.papers, passages_of(*lookup.papers))
    assert studies["Smith (2020)"]["ambiguous"]
    smith, = lookup.clarify(f'I mean "{clarification}"', studies)["Smith (2020)"]
    assert smith.work_doi == "10.1037/pub"


@pytest.mark.parametrize("order", list(itertools.permutations(range(4))))
def test_year_decides_between_works_with_the_same_author_and_title(order):
    records = [PUB, COPY, same_title("later", "smith", "2021", "10.1037/later"), BAKER]
    papers = lookup_of(*(records[i] for i in order)).papers
    for question in (SMITH_BAKER, f'Compare "{PUB.title}" (2020) and Baker 2021'):
        studies = study_sources(question, question, papers, passages_of(COPY, BAKER))
        baker, (smith,) = studies.pop("Baker (2021)"), studies.values()
        assert (smith["ids"], smith["ambiguous"], baker["ids"]) == (["0"], False, ["1"])
    assert comparison_groups(f'Compare Smith 2020 and "{PUB.title}" (2020)', papers) == {}


def test_a_group_author_does_not_share_a_title_with_a_person():
    group = Paper("osc", PUB.title, doi="10.1126/osc", year="2015", orgs=["Open Science Collaboration"])
    assert [p.work_doi for p in lookup_of(group, COPY).papers] == ["", ""]


@pytest.mark.parametrize("identified", [("x", "y"), ("x",), ("y",), ()])
@pytest.mark.parametrize("reverse", [False, True])
def test_a_shared_title_does_not_join_works_by_different_authors(identified, reverse):
    smith, jones = (same_title(k, name, year, f"10.1037/{k}" if k in identified else "", title="Bayes Factors")
                    for k, name, year in (("x", "smith", "2020"), ("y", "jones", "2021")))
    papers = lookup_of(*([jones, smith, BAKER] if reverse else [smith, jones, BAKER])).papers
    found, _ = match("Compare Smith 2020 and Jones 2021", papers)
    assert {p.key for p in found} == {"x", "y"}
    groups = comparison_groups('Compare Smith 2020 and "Bayes Factors" (2021)', papers)
    assert [[p.key for p in group] for group in groups.values()] == [["x"], ["y"]]
    assert [p.key for p in lookup_of(*papers).match("Jones 2021", "Compare Smith 2020 and Baker 2021")[0]] == ["y"]


@pytest.mark.parametrize("tail", [". ", "; ", ", while ", "[cite:0]. ", " [cite:0]. "])
@pytest.mark.parametrize("target", ["(https://doi.org/10.1234/delta)", "[doi]", "[]"])
def test_text_after_a_link_labelled_with_its_address_is_kept(tail, target):
    url = "https://doi.org/10.1234/delta"
    lead = "Allen (2020) found 36%, see" if "cite" in tail else "Allen (2020) [cite:0] found 36%, see"
    answer = f"{lead} [{url}]{target}{tail}Baker (2021) [cite:1] found 62%."
    if "(" not in target:
        answer += f"\n\n[{target.strip('[]') or url}]: {url}"
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], answer, answer)
    assert len(q.response_generator.client_manager.calls) == 1


@pytest.mark.parametrize("clause", [
    "analysed two independent samples of 50 students each",
    "analysed an independent holdout sample (n = 100)",
    "recruited an independent sample of 120 participants",
    "replicated earlier psychology studies (n = 100) and found 36%",
    "tested 28 effects across independent labs (k = 125) and found 54%",
    "performed a separate analysis showing 37%",
    "replicated 100 earlier studies and found a 37% success rate",
    "reanalysed data from 100 previous studies",
    "analysed 100 independent samples",
    "used data from 100 independent labs",
    "recruited 100 participants and observed a 37% response rate",
    "estimated a mean of 4.2 and a standard deviation of 1.5",
])
def test_counted_objects_do_not_change_the_reporting_subject(clause):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {clause} |"
    for line in (f"Baker (2021) {clause} [1].", f"Baker (2021) [1] {clause}."):
        prior = "According to the original article by Allen (2020) [0], 14% improved. " + line
        saved = check_answer(prior, studies, {"0", "1"}, initial=True)
        assert saved and check_answer(table, saved, {"0", "1"})


def test_secondary_caveat_does_not_discard_a_separately_cited_primary_result():
    prior = ("Allen (2020) did not report a subgroup rate [0]. Allen (2020) reported an overall rate of 14% [0].\n"
             "Baker (2021) subgroup results were not reported [1]. Baker (2021) reported an overall rate of 37% [1].")
    table = "| Study | Rate |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | 37% |"
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, table,
                     modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == prior
    assert list(q.get_response("Tabulate the rates", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_repeating_a_name_cannot_erase_an_unavailable_primary_result():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = ("Allen (2020) reported 14% [0]. Baker (2021) reported no rate [1]. "
             "Baker (2021) reported 89% [1].")
    assert not check_answer(prior, studies, {"0", "1"}, initial=True)


@pytest.mark.parametrize("finding", ["86% (rate not reported)", "86%, rate unavailable", "86% (data missing)",
                                     "Project 2 found 86%", "Many Labs 1 reported 86%", "Martinez: 86%",
                                     "Lee et al.: 86%", "Study 4: 86%", "Many Labs 1: 86%",
                                     "noted that Many Labs 1 found 86%", "Reports that Martinez found 86%",
                                     "is a practical guide noting that the replication consortium observed 86%",
                                     "cites a review in which Wilson found 86%",
                                     "references a trial where the regional consortium observed 86%",
                                     "refers to a project for which another group reported 86%",
                                     "quotes a report showing that Wilson found 86%",
                                     "cites a review which reported 86%", "Martinez: ~86%", "Study A: 86%",
                                     "Lee et al.: about 86%", "Many Labs 1: approximately 86%",
                                     "Martinez: 100 studies, 86%"])
@pytest.mark.parametrize("initial_table", [True, False])
def test_unreported_or_foreign_measurement_never_seeds_a_followup(finding, initial_table):
    table = "| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | Unavailable |"
    wrong = (table.replace("Unavailable", finding) if initial_table else
             f"Allen (2020) found 14% [0]. Baker (2021) [1] {finding}.")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], wrong, table,
                     table.replace("Unavailable", "86%"), table, modes=[("transform_only", "table")])
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == table
    assert saved["citations"]["studies"]["Baker (2021)"]["uncertain"]
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("draft", [
    "No rate for Baker (2021) [1]: 86%.",
    "Unavailable for Baker (2021) [1] (86%).",
    "Rate unavailable in Baker (2021) [1], 86%.",
    "Baker (2021) reported 86% [1]. Baker (2021) reported no rate [1].",
    "Rate not reported", "Unavailable", "A rate wasn’t disclosed", "A rate wasn't reported",
    "The paper didn't provide a rate", "The paper didn't disclose a rate",
    "Baker (2021) [1] reported 86%. Baker (2021) [1]: Rate not provided.",
    "Baker (2021) [1] reported 86%. Baker (2021) [1]: The rate was not disclosed.",
    "Rate not reported in this study", "Unavailable for this study", "N/A", "N/A for Baker (2021) [1]: 86%.",
    "No data for Baker (2021) [1], the study reported 86%.",
    "Data unavailable for Baker (2021) [1], which reported 86%.",
    "Baker (2021) [1] reported 86%. Baker (2021) [1] is a practical guide and data are unavailable.",
    "Baker (2021) [1] reported 86%. Baker (2021) [1]: Data were not reported.",
    "Data not available", "Practical guide; unavailable", "The authors did not report results",
    "The paper did not provide data", "Source is ambiguous", "Status: Unavailable", "However, not reported",
    "Figures not reported", "Currently unavailable", "Information not provided", "DATA unavailable",
    "Data or results unavailable", "No data or results were provided",
    "DATA OR RESULTS UNAVAILABLE", "NO DATA OR RESULTS AVAILABLE", "Results not reported (see p. iv)",
    "Data unavailable (see Appendix P)", "Group P: data unavailable",
    "Baker (2021) tested 100 studies [1]. Baker (2021) reported no rate [1]. Baker (2021) found 86% [1].",
])
def test_a_caveat_in_another_clause_or_column_cannot_be_lost_in_an_edit(draft):
    table = "| Study | Rate | Notes |\n|---|---|---|\n| Allen (2020) [0] | 14% | Reported |\n| Baker (2021) [1] | — | No rate |"
    wrong = (f"Allen (2020) reported 14% [0]. {draft}" if "[1]" in draft
             else table.replace("— | No rate", f"86% | {draft}"))
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], wrong, table,
                     table.replace("— | No rate", "86% | Reported"), table, modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == table
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_missing_rate_does_not_hide_a_reported_count():
    table = ("| Study | Studies | Rate |\n|---|---|---|\n| Allen (2020) [0] | 21 | 14% |\n"
             "| Baker (2021) [1] | 100 | Rate not reported |")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], table,
                     table.replace("Rate not reported", "86%"), table, modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == table
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("metric,note", [("CI", "Confidence interval not provided"), ("SE", "Standard error unavailable")])
def test_missing_precision_conflicts_with_the_named_statistic_only(metric, note):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    table = ("| Study | Result | Notes |\n|---|---|---|\n| Allen (2020) [0] | 14% | Reported |\n"
             f"| Baker (2021) [1] | 36% | {note} |")
    assert check_answer(table, studies, {"0", "1"}, initial=True)
    assert not check_answer(table.replace("36%", f"{metric}: 0.45"), studies, {"0", "1"}, initial=True)
    by_column = table.replace("Result", metric).replace("14%", "0.14").replace("36%", "0.45")
    assert not check_answer(by_column, studies, {"0", "1"}, initial=True)


@pytest.mark.parametrize("phrase", [
    "described an experiment in which the authors found 36%",
    "discusses participants who showed a 36% improvement",
    "reported results which showed 36% success",
    "described an outcome for which they observed 36% improvement",
])
def test_relative_clause_can_report_the_studys_own_result(phrase):
    prior = f"Allen (2020) found 14% [0]. Baker (2021) [1] {phrase}."
    table = ("| Study | Rate | Notes |\n|---|---|---|\n| Allen (2020) [0] | 14% | Reported |\n"
             "| Baker (2021) [1] | 36% | Confidence interval not provided |")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, table,
                     modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == prior
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("finding", [
    "Total: 100 studies", "Replication Rate: 36%", "Replication: 36%", "Overall: 36%", "Result: 36%",
    "The paper reported 36%", "This article reported 36%", "The experiment found 36%", "Their trial recorded 36%",
    "The research team reported 36%",
    "Replication Success: 36%", "Percentage: 36%", "Summary: 36%", "Reported: 36%",
    "Count: 100", "Approx. 36%", "tested 100 studies and successfully replicated 36%",
    "tested 100 studies and subsequently found 36%", "tested 100 studies and only found 36%",
    "This study found 36%", "Analysis of 100 studies found 36%", "100 psychology studies replicated, showing 36% success",
])
def test_table_edits_accept_equivalent_count_and_rate_descriptions(finding):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = ("Allen (2020) found 14% [0]. As reported in the abstract, Baker (2021) [1] tested 100 studies "
             "and found 36% replicated.")
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {finding} |"
    saved = check_answer(prior, studies, {"0", "1"}, initial=True)
    assert saved and check_answer(table, saved, {"0", "1"})
    assert not check_answer(table.replace(finding, "14%"), saved, {"0", "1"})
    assert not check_answer(table.replace(finding, "A different paper reported 36%"), saved, {"0", "1"})


@pytest.mark.parametrize("lead", ["reported", "reported the following", "Key findings", "Overall result"])
def test_prose_introductions_do_not_replace_measurement_roles(lead):
    prior = f"Allen (2020) found 14% [0]. Baker (2021) [1] {lead}: 100 studies and 36% replicated."
    table = ("| Study | Studies | Rate | Effect size |\n|---|---|---|---|\n"
             "| Allen (2020) [0] | — | 14% | Not reported |\n| Baker (2021) [1] | 100 | 36% | Not reported |")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior, table,
                     modes=[("transform_only", "table")])
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("metric,unit,a,b", [
    ("RMSE", "ms", "2.1", "1.8"), ("Sensitivity", "%", "32", "76"), ("Signal delay", "ms", "17", "12"),
])
def test_inline_measurement_can_move_to_a_unit_annotated_column_and_back(metric, unit, a, b):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prose = f"Allen (2020) [0] {metric}: {a} {unit}. Baker (2021) [1] {metric}: {b} {unit}."
    table = f"| Study | {metric} ({unit}) |\n|---|---|\n| Allen (2020) [0] | {a} |\n| Baker (2021) [1] | {b} |"
    for prior, edit in [(prose, table), (table, prose)]:
        saved = check_answer(prior, studies, {"0", "1"}, initial=True)
        assert saved and check_answer(edit, saved, {"0", "1"})
        assert not check_answer(edit.replace(b, a), saved, {"0", "1"})
        assert not check_answer(table.replace(metric, "Another endpoint"), saved, {"0", "1"})
        assert not check_answer(table.replace(metric, "Result"), saved, {"0", "1"})


@pytest.mark.parametrize("metric,value", [
    ("Correlation", "0.37"), ("Effect size", "-0.4"), ("Odds ratio", "1.5"), ("Variance", "0.25"),
    ("Estimate", "0.35"), ("Sensitivity", "76%"), ("Specificity", "0.81"), ("RMSE", "1.8"),
    ("MAE", "0.44"), ("NNT", "12"), ("BF", "3.1"), ("R²", "0.63"), ("p", "0.04"),
])
def test_named_values_keep_their_labels_in_cells_or_headers(metric, value):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    finding = f"{metric}: {value}"
    prior = f"Allen (2020) found 14% [0]. Baker (2021) [1] {finding}."
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {finding} |"
    bare = table.replace(finding, value)
    split = (f"| Study | Result | {metric} |\n|---|---|---|\n"
             f"| Allen (2020) [0] | 14% | — |\n| Baker (2021) [1] | — | {value} |")
    for draft in (prior, table):
        saved = check_answer(draft, studies, {"0", "1"}, initial=True)
        assert saved and check_answer(table, saved, {"0", "1"})
        assert check_answer(split, saved, {"0", "1"})
        # A shared heading would also relabel Allen's unrelated 14%.
        assert not check_answer(bare.replace("Result", metric), saved, {"0", "1"})
        assert not check_answer(bare, saved, {"0", "1"})
        assert not check_answer(table.replace(metric, "Other"), saved, {"0", "1"})
        assert not check_answer(prior.replace(finding, value), saved, {"0", "1"})


@pytest.mark.parametrize("header", ["Key findings", "Main results", "Primary outcome", "Evidence", "Counts and rates"])
def test_overview_column_splits_into_count_and_rate(header):
    prior = (f"| Project | {header} | Source |\n|---|---|---|\n"
             "| Open Science Collaboration (2015) | 100 studies, 36% replicated | [0] |\n"
             "| Camerer et al. (2018) | 21 studies, 62% replicated | [1] |\n"
             "| Klein et al. (2018) | Ambiguous, no rate | [2] |")
    q = conversation(QUESTION, CATALOG, prior, GOOD.replace("Studies", "RMSE"), GOOD,
                     modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == prior
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == GOOD


@pytest.mark.parametrize("description,metric", [
    ("Correlation: 0.37", "Correlation"), ("estimated a correlation of 0.37", "Correlation"),
    ("reported an effect size of 0.37", "Effect size"), ("the odds ratio was 0.37", "Odds ratio"),
    ("the adjusted risk ratio is 0.37", "Adjusted risk ratio"),
])
def test_each_measurement_uses_its_own_role_when_splitting_a_claim(description, metric):
    prior = (f"Allen (2020) [0] {description.replace('0.37', '0.14')} and 14% replicated. "
             f"Baker (2021) [1] {description} and 36% replicated.")
    table = (f"| Study | {metric} | Replication rate |\n|---|---|---|\n"
             "| Allen (2020) [0] | 0.14 | 14% |\n| Baker (2021) [1] | 0.37 | 36% |")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior,
                     table.replace(metric, "Variance"), table, modes=[("transform_only", "table")])
    assert list(q.get_response("Tabulate the results", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


def test_statistical_significance_and_replication_are_distinct_outcomes():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = "Allen (2020) [0] found 14% replicated. Baker (2021) [1] found 36% replicated."
    table = "| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | Statistically Significant: 36% |"
    replicated = check_answer(prior, studies, {"0", "1"}, initial=True)
    significant = check_answer(table, studies, {"0", "1"}, initial=True)
    assert replicated and significant
    assert not check_answer(table, replicated, {"0", "1"})
    assert not check_answer(prior, significant, {"0", "1"})
    assert check_answer(prior.replace("36% replicated", "36% were statistically significant"), significant, {"0", "1"})


@pytest.mark.parametrize("result", [
    "36% of replications had statistically significant results", "36% had statistically significant results",
    "36% reached statistical significance", "36% were statistically significant",
])
def test_significance_percentages_stay_with_their_outcome_in_a_comparison(result):
    prior = (f"Open Science Collaboration (2015) [0] tested 100 studies and {result}.\n"
             "Camerer et al. (2018) [1] tested 21 studies and 13 (62%) were statistically significant.\n"
             "Klein et al. (2018) [2] is ambiguous, unavailable.")
    table = GOOD.replace("Replication rate", "Statistically significant")
    q = conversation(QUESTION, CATALOG, prior, GOOD, table, modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == prior
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("description,metric", [
    ("a statistically significant correlation of", "Correlation"),
    ("a statistically significant effect size of", "Effect size"),
    ("a statistically significant difference of", "Difference"),
    ("a statistically significant d =", "Cohen's d"),
    ("an effect size of", "Effect size"), ("a correlation of", "Correlation"),
])
def test_count_and_significance_modifier_do_not_replace_the_following_statistic(description, metric):
    prior = (f"Allen (2020) [0] replicated 100 studies with {description} 0.14.\n"
             f"Baker (2021) [1] replicated 21 studies with {description} 0.37.")
    table = (f"| Study | Studies | {metric} |\n|---|---|---|\n"
             "| Allen (2020) [0] | 100 | 0.14 |\n| Baker (2021) [1] | 21 | 0.37 |")
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], prior,
                     table.replace(metric, "Variance"), table, modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == prior
    assert list(q.get_response("Tabulate the results", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table


@pytest.mark.parametrize("metric", ["RMSE", "Signal delay (ms)", "Effect size", "Correlation"])
def test_caveat_applies_to_its_own_column(metric):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    table = (f"| Study | Rate | {metric} | Notes |\n|---|---|---|---|\n"
             "| Allen (2020) [0] | 14% | 0.2 | — |\n| Baker (2021) [1] | 36% | Not reported | — |")
    assert check_answer(table, studies, {"0", "1"}, initial=True)
    for verb in ("was not", "wasn't", "wasn’t"):
        note = f"The {metric.split(' (')[0]} {verb} reported"
        notes_only = table.replace(f"{metric} | ", "").replace("|---|---|---|---|", "|---|---|---|")
        notes_only = notes_only.replace("0.2 | ", "").replace("Not reported | —", note)
        assert check_answer(notes_only, studies, {"0", "1"}, initial=True)
        assert not check_answer(table.replace("Not reported | —", f"0.37 | {note}"), studies, {"0", "1"}, initial=True)
        assert check_answer(table.replace("Not reported | —", f"N/A | {note}"), studies, {"0", "1"}, initial=True)


@pytest.mark.parametrize("metric, note", [
    ("Adjusted effect size", "The adjusted effect size was not reported"),
    ("Pooled odds ratio", "The authors did not provide the pooled odds ratio"),
    ("Site-specific correlation", "Not reported: site specific correlation"),
    ("Standardized effect size", "The standardised effect-size wasn’t available"),
    ("Covariate-adjusted variance", "Variance (covariate adjusted) unavailable"),
    ("Baseline RMSE", "The baseline RMSE wasn't disclosed"),
    ("Regional signal delay", "No data for regional signal delay"),
    ("Follow-up sensitivity", "Sensitivity at follow-up was not provided"),
    ("Combined effect size", "No combined effect size was reported"),
    ("Weighted OR", "Weighted odds ratios were not reported"),
    ("Weighted odds ratio", "WEIGHTED OR WAS NOT REPORTED"),
    ("Adjusted effect size", "No adjusted effect sizes were reported"),
    ("Adjusted effect size", "No adjusted effect-size was reported"),
    ("P value", "No p-values are available"),
    ("p", "No p was reported"),
    ("p-value", "The p is unavailable"),
    ("Adjusted p", "No adjusted p was provided"),
    ("Adjusted p", "Adjusted p-values were not reported"),
    ("Baseline OR", "OR at baseline was not provided"),
    ("Sample OR", "OR in the sample was not reported"),
    ("Weighted OR", "OR across studies was not reported"),
    ("Weighted OR", "No weighted OR reported"),
    ("Weighted OR", "No weighted OR available"),
    ("Weighted OR", "NO WEIGHTED OR PROVIDED"),
    ("Follow-up OR", "OR at follow-up was not provided"),
    ("Weighted OR", "Weighted OR results not reported"),
])
def test_missing_qualified_metric_is_separate_from_rate_but_conflicts_with_its_value(metric, note):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    chunks = {"0", "1"}
    table = (f"| Study | Rate | {metric} | Notes |\n|---|---|---|---|\n"
             f"| Allen (2020) [0] | 14% | 0.2 | — |\n| Baker (2021) [1] | 63% | 0.37 | {note} |")
    rate = ("| Study | Rate | Notes |\n|---|---|---|\n"
            f"| Allen (2020) [0] | 14% | — |\n| Baker (2021) [1] | 63% | {note} |")
    saved_rate = check_answer(rate, studies, chunks, initial=True)
    assert saved_rate and check_answer(rate, saved_rate, chunks)
    saved = check_answer(table.replace(note, "Reported"), studies, chunks, initial=True)
    assert saved and not check_answer(rate, saved, chunks)
    assert not check_answer(table, studies, chunks, initial=True)
    assert not check_answer(table, saved, chunks)


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("reported,missing", [
    ("an adjusted effect size of 0.37", "the adjusted effect size"),
    ("a weighted OR of 1.5", "the weighted odds ratio"),
    ("an OR of 1.5", "the OR"),
])
def test_qualified_caveat_in_prose_is_checked_in_either_order_and_on_edits(first, reported, missing):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    chunks = {"0", "1"}
    start = "Allen (2020) [0] found 14%.\n"
    note = f"Baker (2021) [1] did not report {missing}.\n"
    for finding, valid in [("found 63%", True), (f"reported {reported}", False)]:
        claim = f"Baker (2021) [1] {finding}.\n"
        draft = start + (note + claim if first else claim + note)
        saved = check_answer(start + claim, studies, chunks, initial=True)
        assert saved
        assert bool(check_answer(draft, studies, chunks, initial=True)) == valid
        assert bool(check_answer(draft, saved, chunks)) == valid
        table = ("| Study | Result | Notes |\n|---|---|---|\n"
                 f"| Allen (2020) [0] | 14% | — |\n| Baker (2021) [1] | {finding} | Did not report {missing} |")
        assert check_answer(table.replace(f"Did not report {missing}", "—"), saved, chunks)
        assert bool(check_answer(table, saved, chunks)) == valid


@pytest.mark.parametrize("count", ["—", "21"])
@pytest.mark.parametrize("header,missing", [
    ("Rate", "Unavailable"), ("Rate", "Rate not reported"), ("Rate", "—"), ("Result", "—"),
    ("Findings", "—"), ("Replication success", "—"), ("Study results", "—"),
])
def test_table_caveats_apply_to_cited_prose_before_and_after_the_table(count, header, missing):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    table = (f"| Study | Studies | {header} |\n|---|---|---|\n"
             f"| Allen (2020) [0] | 100 | 14% |\n| Baker (2021) [1] | {count} | {missing} |")
    claim = "Baker (2021) [1] found 63%."
    saved = check_answer(table.replace(f"{count} | {missing}", f"{count} | 63%"), studies, {"0", "1"}, initial=True)
    assert saved and not check_answer(table, saved, {"0", "1"})
    for draft in (table + "\n\n" + claim, claim + "\n\n" + table):
        assert not check_answer(draft, studies, {"0", "1"}, initial=True)
        assert check_answer(draft.replace(f"{header} |", "Effect size |").replace("Rate not", "Effect size not"),
                            studies, {"0", "1"}, initial=True)


@pytest.mark.parametrize("finding", ["63%", "Effect size: 0.37"])
def test_combined_caveat_conflicts_with_either_measurement(finding):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    table = ("| Study | Result | Notes |\n|---|---|---|\n"
             f"| Allen (2020) [0] | 14% | — |\n| Baker (2021) [1] | {finding} | — |")
    saved = check_answer(table, studies, {"0", "1"}, initial=True)
    assert saved
    bad = table.replace(f"{finding} | —", f"{finding} | Rate and effect size unavailable")
    assert not check_answer(bad, studies, {"0", "1"}, initial=True)
    assert not check_answer(bad, saved, {"0", "1"})


def test_blank_result_is_allowed_when_the_same_value_has_a_dedicated_column():
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    chunks = {"0", "1"}
    prior = "Allen (2020) [0] found 14%.\nBaker (2021) [1] found 63%."
    saved = check_answer(prior, studies, chunks, initial=True)
    table = ("| Study | Result | Replication rate |\n|---|---|---|\n"
             "| Allen (2020) [0] | — | 14% |\n| Baker (2021) [1] | — | 63% |")
    assert saved and check_answer(table, saved, chunks)
    assert check_answer(table, studies, chunks, initial=True)
    assert not check_answer(table.replace("63%", "—"), saved, chunks)


@pytest.mark.parametrize("initial_table", [False, True])
def test_ambiguous_value_cannot_be_saved_without_its_label(initial_table):
    finding = "Atlas: 0.89"
    prior = f"Allen (2020) found 14% [0]. Baker (2021) [1] {finding}."
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {finding} |"
    q = conversation("Compare Allen 2020 and Baker 2021", [ALLEN, BAKER], table if initial_table else prior,
                     table.replace(finding, "0.89"), table, modes=[("transform_only", "table")])
    assert list(q.get_response("Put the results in a table", "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == table
    assert len(q.response_generator.client_manager.calls) == 3


@pytest.mark.parametrize("finding", [
    "CI: 0.95", "OR: 1.5", "SE: 0.2", "36% (secondary outcome not reported)",
    "The study with 100 participants found 36%", "The analysis with 24 studies reported 36%",
])
def test_statistic_labels_and_sample_counts_are_not_foreign_projects(finding):
    from just_os.study_comparison import check_answer

    studies = {"Allen (2020)": {"ids": ["0"], "ambiguous": False},
               "Baker (2021)": {"ids": ["1"], "ambiguous": False}}
    prior = f"Allen (2020) found 14% [0]. Baker (2021) [1] {finding}."
    table = f"| Study | Result |\n|---|---|\n| Allen (2020) [0] | 14% |\n| Baker (2021) [1] | {finding} |"
    for draft in (prior, table):
        saved = check_answer(draft, studies, {"0", "1"}, initial=True)
        assert saved and check_answer(table, saved, {"0", "1"})
        assert not check_answer(table.replace(finding, "14%"), saved, {"0", "1"})
    assert not check_answer(table.replace(finding, "Martinez with 100 participants found 36%"), studies,
                            {"0", "1"}, initial=True)


@pytest.mark.parametrize("foreign", [
    "Practical guide. Martinez found 86%.", "Practical guide (Many Labs 1 found 86%).",
    "Many Labs 1 found 86%", "Study 4 reported 86%", "Martinez: 86%",
    "In an unrelated trial of 120 participants, 86% improved",
])
def test_initial_table_retry_keeps_the_requested_format_and_correct_row_citations(foreign):
    wrong = GOOD.replace("Ambiguous, no rate in the guide", foreign)
    question = QUESTION + " Use a table with study counts, rates and citations."
    q = conversation(question, CATALOG, wrong, GOOD)
    saved = q.chat_manager.messages[-1]
    assert saved["content"] == GOOD
    assert saved["citations"]["studies"]["Klein et al. (2018)"]["uncertain"]
    retry = q.response_generator.client_manager.calls[1]["messages"][-1]["content"]
    assert "Keep the user's requested format" in retry
    assert "one row per requested label" in retry
    assert "one bullet" not in retry


@pytest.mark.parametrize("first", [
    "- Open Science Collaboration (2015) [0] — 100 studies, 36% replicated.",
    "Open Science Collaboration (2015) [0] attempted 100 replications, and they found 36% succeeded.",
    "Open Science Collaboration (2015) [0] tested 100 studies, but only 36% replicated.",
    "**Open Science Collaboration (2015)** [0]\n- 100 studies\n- Approximately 36% replicated.",
])
def test_coordinated_objects_and_same_study_subjects_keep_their_table_rows(first):
    prior = (first + "\nCamerer et al. (2018) [1] replicated 21 social science experiments in Nature and Science "
             "and found 62%.\nKlein et al. (2018) is ambiguous [2].")
    q = conversation(QUESTION, CATALOG, prior, GOOD.replace("62%", "36%"), GOOD, modes=[("transform_only", "table")])
    assert q.chat_manager.messages[-1]["content"] == prior
    assert list(q.get_response(TABLE, "chat"))[-1]["outcome"] == "answered"
    assert q.chat_manager.messages[-1]["content"] == GOOD


UTOPIAS = [paper("u1", "Scientific Utopia: I. Opening Scientific Communication", "10.1080/u1", "2012", "Brian Nosek"),
           paper("u2", "Scientific Utopia: II. Restructuring Incentives, Promoting Truth", "10.1177/u2", "2012", "Brian Nosek")]


def test_two_papers_of_a_series_keep_their_own_rows():
    one, two = UTOPIAS
    question = f'Compare "{one.title}" and "{two.title}" in a table.'
    good = f"| Paper | Studies |\n|---|---|\n| {one.title} (2012) | 12 studies [0] |\n| {two.title} (2012) | 30 studies [1] |"
    for wrong in (good.replace("[0]", "[9]").replace("[1]", "[0]").replace("[9]", "[1]"), good.replace(" [1]", "")):
        q = conversation(question, UTOPIAS, wrong, good)
        assert q.chat_manager.messages[-1]["content"] == good


def test_an_ambiguous_citation_to_a_series_offers_the_full_titles():
    question = "Compare Nosek 2012 and Baker 2021"
    for papers in (UTOPIAS + [BAKER], [BAKER] + UTOPIAS[::-1]):
        studies = study_sources(question, question, papers, passages_of(*papers))
        assert studies["Nosek (2012)"]["ambiguous"]
        assert sorted(studies["Nosek (2012)"]["projects"]) == [p.title for p in UTOPIAS]
        assert all(p.title in comparison_retry(studies) for p in UTOPIAS)


DELPHI = [paper("p1", "Preregistering Qualitative Research: A Delphi Study", "10.1234/p1", "2020", "Haven"),
          paper("p2", "Preregistering qualitative research", "10.1234/p2", "2019", "Haven")]


@pytest.mark.parametrize("papers", [UTOPIAS, DELPHI, DELPHI[::-1]])
def test_prose_about_titles_with_full_stops_or_inside_each_other(papers):
    from just_os.study_comparison import check_answer

    question = f'Compare "{papers[0].title}" and "{papers[1].title}"'
    studies = study_sources(question, question, papers, passages_of(*papers))
    one, two = studies
    table = f"| Paper | Studies |\n|---|---|\n| {one} | 12 studies [cite:0] |\n| {two} | 30 studies [cite:1] |"
    for good in (f"{one} reported 12 studies [cite:0].\n{two} reported 30 studies [cite:1].",
                 f"**{one}** reported 12 studies [cite:0], whereas **{two}** reported 30 studies [cite:1].", table):
        saved = check_answer(good, studies, {"0", "1"}, initial=True)
        assert saved and "mark" not in saved[one]
        assert check_answer(table, saved, {"0", "1"})
        for bad in (good.replace("12", "30", 1), good.replace(" [cite:1]", "")):
            assert not check_answer(bad, saved, {"0", "1"})
        swapped = good.replace("cite:0", "cite:9").replace("cite:1", "cite:0").replace("cite:9", "cite:1")
        assert not check_answer(swapped, studies, {"0", "1"}, initial=True)
    assert check_answer(f"{one} discusses openness [cite:0].\n{two} discusses incentives [cite:1].", studies, {"0", "1"}, initial=True)


def test_clarifying_one_study_keeps_every_record_of_the_others():
    full = paper("full", ALLEN.title, ALLEN.doi, "2020", "Jane Allen")
    other = paper("other", "Hidden Valley: Another study", "10.1234/valley", "2021", "Alex Baker")
    lookup = lookup_of(ALLEN, full, BAKER, other)
    question = "Compare Allen 2020 and Baker 2021"
    studies = study_sources(question, question, lookup.papers, passages_of(ALLEN, full, BAKER, other))
    clarified = lookup.clarify("I meant Forest Canopy.", studies)
    assert set(clarified["Allen (2020)"][0].records) == {"a", "full"} and clarified["Baker (2021)"] == [BAKER]


def test_one_author_can_be_named_with_and_without_et_al():
    from just_os.study_comparison import check_answer

    studies = {"Smith (2005)": {"ids": ["0"], "ambiguous": False}, "Smith et al. (2014)": {"ids": ["1"], "ambiguous": False}}
    for name in ("Smith", "Smith et al."):
        prose = f"{name} (2005) found 50% [cite:0].\n{name} (2014) found 85% [cite:1]."
        table = f"| Study | Rate |\n|---|---|\n| {name} (2005) | 50% [cite:0] |\n| {name} (2014) | 85% [cite:1] |"
        for answer in (prose, table):
            assert check_answer(answer, studies, {"0", "1"}, initial=True)
            assert not check_answer(answer.replace("(2014)", "(2011)"), studies, {"0", "1"}, initial=True)


def test_signs_for_names_do_not_clash_with_the_text_or_reach_saved_facts():
    from just_os.study_comparison import check_answer, selected_studies

    question = f'Compare "{DELPHI[0].title}" and "{DELPHI[1].title}"'
    studies = study_sources(question, question, DELPHI, passages_of(*DELPHI))
    one, two = studies
    header = f"| Paper | {DELPHI[0].title} score |\n|---|---|\n"
    saved = check_answer(f"{header}| {one} | 12 [cite:0] |\n| {two} | 30 [cite:1] |", studies, {"0", "1"}, initial=True)
    assert saved and not any("\uf100" <= c <= "\uf8ff" for c in json.dumps(saved, ensure_ascii=False))
    low = {"Low (2005)": {"ids": ["0"], "ambiguous": False}, "Below Average (2014)": {"ids": ["1"], "ambiguous": False}}
    table = "| Study | Low confidence rate |\n|---|---|\n| Low (2005) | 50% [cite:0] |\n| Below Average (2014) | 85% [cite:1] |"
    assert check_answer(table, check_answer(table, low, {"0", "1"}, initial=True), {"0", "1"})
    answer = f"{one} reported 12 studies \uf100 [cite:0].\n{two} reported 30 studies [cite:1]."
    assert check_answer(answer, studies, {"0", "1"}, initial=True)
    assert list(selected_studies(f"Show only {DELPHI[0].title}", studies)) == [one]
    assert list(selected_studies(f"Show only {DELPHI[1].title}.", studies)) == [two]
