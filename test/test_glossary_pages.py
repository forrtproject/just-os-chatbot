"""Named glossary navigation through the website and papers + website routes."""

import logging
import time

import faiss
import numpy as np
import pytest
from llama_index.core.schema import TextNode

from just_os import glossary, questions
from just_os.evidence import asks_for_definition, research_concepts
from just_os.forrt_content import ForrtContent
from just_os.qualle import glossary_entries
from scripts.build_glossary import documents, page_urls
from test_forrt_pages import forrt_in_papers_qualle
from test_qualle import completion

INDEX = "https://forrt.org/glossary/"
EN = INDEX + "english/publication_bias_file_drawer_problem/"
ZH = INDEX + "chinese/%E5%8F%91%E8%A1%A8%E5%81%8F%E5%80%9A_%E6%96%87%E4%BB%B6%E6%8A%BD%E5%B1%89%E9%97%AE%E9%A2%98/"
OTHER = INDEX + "english/citation_bias/"
TERM = "Publication bias (File Drawer Problem)"
DIRECT = "Where is the FORRT Glossary entry for publication bias?"
MIXED = "What does research say about publication bias in psychology, and where is the FORRT Glossary entry for publication bias?"


def chat(tmp_path, route):
    q = forrt_in_papers_qualle(tmp_path, route)
    pages = q.forrt_pages
    pages.retrieve = lambda question, **kw: [{"rec": {"url": INDEX, "title": "Glossary"}, "score": 1}]
    pages.http.pages[INDEX] = "<main><p>Browse all entries here.</p></main>"
    # Use the builder's metadata and actual FAISS search, with the observed two distractors ahead of English.
    data = [{"chinese": [{"title": f"发表偏倚（文件抽屉问题 [{TERM}]", "en_title": TERM, "definition": "中文"}]},
            {"english": [{"title": title, "en_title": title, "definition": title} for title in ("Citation bias", TERM)]}]
    content = pages.content = object.__new__(ForrtContent)
    content.nodes, content.pages, content.floor = [], {}, 0.5
    for _, body, meta, own in documents(data, page_urls([EN, ZH, OTHER])):
        assert own
        content.nodes.append(TextNode(text=body, metadata=meta))
        content.pages[meta["link_to_resource"]] = {"title": meta["title"], "markdown": body}
    content.faiss = faiss.IndexFlatL2(2)
    content.faiss.add(np.array([[1, 0], [0.96, 0.28], [0.8, 0.6]], dtype="float32"))
    q.document_retriever.glossary_terms = glossary_entries(dict(enumerate(content.nodes)))
    return q


@pytest.mark.parametrize("route,question", [("forrt", DIRECT), ("both", MIXED)])
def test_requested_entry_reaches_writer_and_sources(tmp_path, route, question):
    q = chat(tmp_path, route)
    pages = q.forrt_pages
    semantic = [p["url"] for p in pages.content.search([1, 0])]
    assert EN in pages.content.pages and semantic == [ZH, OTHER]
    client = pages.client_manager if route == "forrt" else q.response_generator.client_manager
    prompts = []

    def write(**kwargs):
        prompt = kwargs["messages"][-1]["content"]
        prompts.append(prompt)
        research = "The paper reports selective publication [0]. " if "Title: Paper" in prompt else ""
        url = EN if EN in prompt else INDEX
        return completion(content=f"{research}See [the entry]({url}) [1].")

    client.create_chat_completion = write
    turn = {}
    final = list(q.get_response(question, "chat", evidence=turn))[-1]
    selected = (turn["forrt"]["trace"]["selected"] if route == "forrt" else
                [n.metadata["link_to_resource"] for n in turn["page_sources"]])
    logging.info("%s: stored=%s semantic=%s selected=%s writer_has_entry=%s",
                 route, EN in pages.content.pages, semantic, selected, EN in prompts[0])
    assert selected[0] == EN and EN in prompts[0]
    assert ZH not in prompts[0] and OTHER not in prompts[0]
    assert EN in final["message"] and EN in final["metadata"]["sources"]
    if route == "both":
        assert "selective publication" in final["message"] and "Paper" in final["metadata"]["sources"]


@pytest.mark.parametrize("question,expected", [
    ("Where is the Chinese page for publication bias in the FORRT glossary?", ZH),
    ("Where is the Chinese definition of publication bias in the FORRT glossary?", ZH),
    ("Does the FORRT glossary have a Chinese page for publication bias?", ZH),
    ("In Chinese: where is the FORRT glossary entry for publication bias?", ZH),
    ("What does research say about Chinese translation studies, and where is the glossary entry for publication bias?", EN),
    ("What does research say about the English version? Where is the Chinese glossary entry for publication bias?", ZH),
    ("Does FORRT's glossary address publication bias?", EN),
    ("What is the FORRT glossary's explanation of citation bias?", OTHER),
    ("How would you describe publication bias according to the FORRT glossary?", EN),
    ("Could you look up publication bias in the FORRT glossary?", EN),
    ("Does the glossary explain citation bias?", OTHER),
    ("How is publication bias defined in the FORRT glossary?", EN),
    ("Find the FORRT glossary entry for citation bias and send me the link.", OTHER),
    ("Could you check whether the FORRT glossary lists publication bias?", EN),
    ("I'm trying to find publication bias in the glossary.", EN),
    ("Find citation bias in the glossary.", OTHER),
    ("Please locate citation bias in the glossary for me.", OTHER),
    ("Glossary - publication bias", EN),
    ("Glossary — publication bias", EN),
    ("Glossary – citation bias", OTHER),
    ("Where is the Chinese FORRT Glossary entry for publication bias?", ZH),
    ("Where is the FORRT Glossary entry for publication bias in Chinese?", ZH),
    ("Where is the FORRT Glossary entry for publication bias (in Chinese)?", ZH),
    ("Where is the FORRT Glossary entry for publication bias in Chinese, 请?", ZH),
    ("What is citation bias? Where is the glossary entry for publication bias in Chinese，请给我？", ZH),
    ("Where is the glossary entry for publication bias in English, 请用?", EN),
    ("What is citation bias, and where is the FORRT glossary entry in Chinese for publication bias?", ZH),
    ("What is citation bias, and where is the publication bias entry in the FORRT glossary?", EN),
    ("Where in the glossary of open science terms is the entry for publication bias?", EN),
    ("What is citation bias? 请问在哪里可以找到FORRT术语表中的发表偏倚条目？", ZH),
    ("请问在哪里可以找到FORRT术语表中的发表偏倚条目？", ZH),
    ("Where is the FORRT glossary entry for citation bias?", OTHER),
    ("What happens in Chinese studies, and where is the FORRT Glossary entry for publication bias?", EN),
    ("Which papers are written in Chinese, and where is the FORRT Glossary entry for publication bias?", EN),
    ("Which papers are written in German, and where is the Chinese FORRT Glossary entry for publication bias?", ZH),
    ("What is citation bias, and where is the FORRT Glossary entry for publication bias?", EN),
])
def test_concept_before_language_on_both_paths(tmp_path, question, expected):
    pages = chat(tmp_path, "both").forrt_pages
    direct = pages._prepare_pages(question)[2]
    mixed = pages.extra_sources(question, None)
    assert [p["url"] for p in direct] == [expected]
    assert [p["url"] for p in mixed] == [expected]
    assert expected in mixed[0]["text"]
    assert "fallback" not in mixed[0]["title"]


@pytest.mark.parametrize("instruction,expected", [
    ("Please send the Chinese version.", ZH),
    ("I prefer Chinese, thanks.", ZH),
    ("I need the Chinese version of the glossary entry.", ZH),
    ("I need the Chinese glossary entry.", ZH),
    ("Can you give me the Chinese term?", EN),
    ("What is the Chinese term for publication bias?", EN),
    ("Can you give me the Chinese glossary term?", ZH),
    ("I need the Chinese version of the term.", ZH),
    ("Please send the Chinese FORRT glossary page.", ZH),
    ("Can I have the Chinese glossary link?", ZH),
    ("The Chinese glossary entry would help.", ZH),
    ("I need the Chinese version of the glossary entry, please.", ZH),
    ("Can I get the Chinese link to the glossary page instead?", ZH),
    ("Please send the Chinese version of the glossary entry, thanks.", ZH),
    ("The Chinese translation of the entry would help my students.", ZH),
    ("Which is the Chinese edition?", ZH),
    ("Could we please have the Chinese version?", ZH),
    ("What is the Chinese version of the publication bias glossary entry?", ZH),
    ("How is it listed in the Chinese version?", ZH),
    ("What is the Chinese translation of the questionnaire?", EN),
    ("What is the Chinese version of the publication bias entry?", ZH),
    ("Please send the Chinese version of the publication bias.", ZH),
    ("The Chinese link to the publication bias page would help.", ZH),
    ("The Chinese translation of the survey would help.", EN),
    ("I need the Chinese version of the publication bias indicators entry.", EN),
    ("I need the Chinese version of the citation bias entry.", EN),
    ("Could I get the Chinese link to the glossary page?", ZH),
    ("I prefer the Chinese edition because I teach in German.", ZH),
    ("The entry's Chinese version, please.", ZH),
    ("Does this entry have a Chinese version?", ZH),
    ("Does it have a Chinese version?", ZH),
    ("We need the Chinese version.", ZH),
    ("Is the Chinese version available?", ZH),
    ("Can you give me the Chinese version of it please?", ZH),
    ("I used the Chinese version in class.", EN),
    ("Can you tell me whether the questionnaire has a Chinese version?", EN),
    ("I need the Chinese version of it.", ZH),
    ("Give me the Chinese link to this.", ZH),
    ("I need the Chinese version of publication bias.", ZH),
    ("I need the Chinese version of publication bias indicators.", EN),
    ("What does research say about Chinese translation in psychology?", EN),
    ("What did the paper find about the Chinese version?", EN),
    ("The paper compared the English version and the Chinese version.", EN),
    ("The paper compared the English version and the entry in Chinese.", EN),
    ("The paper compared the version in German and the entry in Chinese.", EN),
    ("The study discussed the German paper and the glossary page in Chinese.", EN),
    ("What did the paper find about the German version and the entry in Chinese?", EN),
    ("Your Chinese answer and the entry in German.", EN),
    ("The author's English version and the entry in Chinese.", EN),
    ("The paper compared the English version and I need the glossary entry in Chinese.", ZH),
    ("Please send the Chinese version of the survey and the German one.", EN),
    ("I need the Chinese version of the survey as well as the German one.", EN),
    ("Do you have the Chinese version of the questionnaire or the German version?", EN),
    ("Please send the Chinese version of the survey and the German translation of it.", EN),
    ("Do you have the Chinese version and the German version of the survey?", EN),
    ("Please send the Chinese link and the German link to the questionnaire.", EN),
    ("Please send the German version of the survey and the Chinese version of the glossary entry.", ZH),
    ("Please send the Chinese version of the glossary entry and the German version of the survey.", ZH),
    ("Please send the German version of the survey and I need the Chinese entry.", ZH),
    ("Please send the Chinese version of the survey and the English glossary entry.", EN),
    ("I need the questionnaire in German and the Chinese translation of it.", EN),
    ("I need the Chinese translation of it and the questionnaire in German.", EN),
    ("The paper discussed the German version but I want the Chinese glossary entry.", ZH),
    ("Please send the Chinese version and answer in German.", ZH),
    ("Please send the Chinese version but answer in German.", ZH),
    ("Please write your reply in German, but send the Chinese version.", ZH),
    ("Bitte die chinesische Version aber antworte auf Deutsch.", ZH),
    ("Please send the Chinese version, and answer in German.", ZH),
    ("Please send the Chinese version and translate your reply into German.", ZH),
    ("I want the Chinese version and please write the answer in German.", ZH),
    ("I prefer the Chinese version, because the paper is in German.", ZH),
    ("Please send the Chinese version, but the paper discussed the French version.", ZH),
    ("I prefer the Chinese version, because the paper discussed the French version.", ZH),
    ("Please send the Chinese entry, because the paper discussed the French version.", ZH),
    ("Ich möchte die chinesische Version, aber das Papier diskutierte die französische Version.", ZH),
    ("Ich möchte die chinesische Version, weil die Studie auf Französisch ist.", ZH),
    ("I want the Chinese version and I teach in German.", ZH),
    ("The paper discussed the French version, and could you send the Chinese glossary entry?", ZH),
    ("The paper discussed the French version, and would you send the Chinese glossary entry?", ZH),
    ("The paper discussed the French version and send me the Chinese glossary entry.", ZH),
    ("The paper is in French, could you send the Chinese version?", ZH),
    ("The paper is in French, can you send the Chinese version?", ZH),
    ("I already have the English version; where is the Chinese version?", ZH),
    ("I already have the English version; is the Chinese version available?", ZH),
    ("I already have the English version, is the Chinese version available?", ZH),
    ("I already have the English version; find the Chinese version.", ZH),
    ("The paper was translated and is the Chinese version.", EN),
    ("The paper, published in 2020, is the Chinese version.", EN),
    ("The authors of Study I read English, but prefer the Chinese version.", EN),
    ("The authors cited the paper I read, but prefer the Chinese version.", EN),
    ("Ich habe die englische Version schon, weil ich die chinesische Version schon habe.", EN),
    ("Ich habe das Papier gelesen, das ich in der chinesischen Version habe.", EN),
    ("Ich habe die Studie gelesen, die wir in der chinesischen Version verwendet haben.", EN),
    ("I need the Chinese version and the survey in German too.", EN),
    ("I need the Chinese version and the survey in German for my study.", EN),
    ("I need the Chinese version and the survey in German from 2020.", EN),
    ("I need the Chinese version, and the survey in German worked well.", ZH),
    ("I need the Chinese version, and I teach students who need the German questionnaire.", ZH),
    ("I need the Chinese version, I already have the English paper, and I also need the German one.", INDEX),
    ("I need the Chinese version, I already have the English paper, and I also need the German survey.", EN),
    ("I already have the English version; please send the Chinese version, can you help me, and please send the German version.", INDEX),
    ("I already have the English version; please send the Chinese version, can you help me, but prefer the German version.", INDEX),
    ("I already have the English version; please send the Chinese version, can you help me, and please reply in German.", ZH),
    ("I already have the English version; please send the Chinese version, I am reading a paper, and can you answer in German?", ZH),
    ("I already have the English version, find me the Chinese version.", ZH),
    ("The paper is in French, tell me where the Chinese version is.", ZH),
    ("Ich habe die englische Version schon, also brauche ich die chinesische Version.", ZH),
    ("Die englische Version habe ich schon, aber möchte die chinesische Version.", ZH),
    ("Die englische Version brauche ich nicht, sondern bevorzuge die chinesische Version.", ZH),
    ("Actually I don't need the English version, but prefer the Chinese version.", ZH),
    ("I already have the English version\nCan you send the Chinese version?", ZH),
    ("I already have the English version\nCould you send the Chinese version?", ZH),
    ("I already have the English version\nPlease send the Chinese version.", ZH),
    ("I already have the English version; please send the Chinese version, and can you answer in German?", ZH),
    ("I already have the English version; please send the Chinese version and give me the German answer.", ZH),
    ("I need the Chinese version and I also need the German one.", INDEX),
    ("I also need the Chinese one.", ZH),
    ("I still need the Chinese one.", ZH),
    ("I now have the Chinese one.", EN),
    ("I personally own the Chinese version.", EN),
    ("I currently want the Chinese one, and can you keep this brief?", ZH),
    ("We urgently need the Chinese one. Please answer in German.", ZH),
    ("We already own the Chinese one, and can you keep this brief?", EN),
    ("I need the Chinese version and I now need the German survey.", EN),
    ("I now want the Chinese questionnaire.", EN),
    ("I would like to have the Chinese version.", ZH),
    ("I am looking for the Chinese version if you have it.", ZH),
    ("I wonder if you have the Chinese version?", ZH),
    ("I wonder whether you have the Chinese glossary entry?", ZH),
    ("I wonder if my students have the Chinese version.", EN),
    ("We are asking for the Chinese glossary entry if you have it.", ZH),
    ("I'm after the Chinese version that my students use.", ZH),
    ("I am requesting the Chinese glossary entry because my students already have the German one.", ZH),
    ("I'd use the Chinese version.", ZH),
    ("We’ll use the Chinese one.", ZH),
    ("I teach students who need the Chinese one.", EN),
    ("I doubt people want the Chinese one.", EN),
    ("I cannot possibly want the Chinese one.", EN),
    ("I already have the German version and may send the Chinese glossary entry.", EN),
    ("I already have the German version and would send the Chinese glossary entry.", EN),
    ("I already have the German version and can send the Chinese glossary entry.", EN),
    ("I already have the German version and would like the Chinese version.", ZH),
    ("I already have the German version and would appreciate the Chinese version.", ZH),
    ("I already have the German version, would the Chinese version work?", ZH),
    ("I already have the German version, may I have the Chinese glossary entry?", ZH),
    ("Ich habe die englische Version, finde ich den chinesischen Glossareintrag?", ZH),
    ("I also have the Chinese one.", EN),
    ("Also, I have the Chinese one.", EN),
    ("I also use the Chinese one.", EN),
    ("I already have the English version and I also have the Chinese one.", EN),
    ("I need the Chinese version and I also have the German one.", ZH),
    ("I need the Chinese version and I also use the German one.", ZH),
    ("I already have the English version; please send the Chinese version, and can you answer briefly?", ZH),
    ("I already have the English version; please send the Chinese one, and can you explain briefly?", ZH),
    ("I already have the English version; I am reading a paper, and please send the Chinese version.", ZH),
    ("I already have the English version; please keep your reply short, and please send the Chinese version.", ZH),
    ("The paper is in English and is about the Chinese version.", EN),
    ("I already read the paper, which is the Chinese version.", EN),
    ("The authors read English, but prefer the Chinese version.", EN),
    ("The authors read French, but prefer the German version, and I already have the English paper, and I need the Chinese version.", ZH),
    ("I already have the English paper, I teach a French class, please send the Chinese version, not the German one, and please reply in Spanish.", ZH),
    ("The students read the English paper and need the Chinese version.", EN),
    ("I read the English paper but prefer the Chinese version.", ZH),
    ("Ich habe die englische Version schon, wo ist die chinesische Version?", ZH),
    ("The French study was helpful, and I need the Chinese version.", ZH),
    ("I need the Chinese version, and the French study was helpful.", ZH),
    ("I need the Chinese version, and a paper is in French.", ZH),
    ("I need the Chinese version, and the survey in French was helpful.", ZH),
    ("Please send the Chinese version; the German class meets tomorrow.", ZH),
    ("I prefer the Chinese version, but the German textbook is outdated.", ZH),
    ("Ich brauche die chinesische Version, und die deutsche Studie war hilfreich.", ZH),
    ("A paper is in French, and I need the Chinese version.", ZH),
    ("The survey in French was helpful, and I need the Chinese version.", ZH),
    ("I want the Chinese version and I teach a German class.", ZH),
    ("Please send the Chinese version; I need it for a German seminar.", ZH),
    ("I prefer the Chinese version, because I am reading a German textbook.", ZH),
    ("Please send the Chinese version and tell me the German term.", ZH),
    ("The paper is in French; send me the Chinese version.", ZH),
    ("The paper discussed the French version, so please send the Chinese glossary entry.", ZH),
    ("The paper discussed the French version, so I want the Chinese glossary entry.", ZH),
    ("I need the Chinese version and I also need the German version of the paper.", EN),
    ("I need the German version of the paper and I also need the Chinese version.", EN),
    ("I need the German version of the paper and I also need the Chinese one.", EN),
    ("Please send the German questionnaire and the Chinese one.", EN),
    ("Please send the Chinese one and the German questionnaire.", EN),
    ("I need the Chinese version and I also need the German questionnaire.", EN),
    ("I need the Chinese version and I also need the survey in German.", EN),
    ("I need the Chinese version and the German rating scale.", EN),
    ("I need the German rating scale and the Chinese version.", EN),
    ("I need the Chinese version and the German questionnaire please.", EN),
    ("I need the Chinese glossary entry and the German rating scale.", ZH),
    ("Ich brauche die chinesische Version und ich brauche auch den deutschen Fragebogen.", EN),
    ("I need the Chinese glossary entry and I also need the survey in German.", ZH),
    ("I need the Chinese version and I also teach a German class.", ZH),
    ("Please send the German questionnaire and the Chinese glossary entry.", ZH),
    ("Please send the Chinese version and give me the German answer.", ZH),
    ("I need the Chinese glossary entry and I also need the German version of the paper.", ZH),
    ("I need the German version of the paper and I also need the Chinese glossary entry.", ZH),
    ("I want the Chinese glossary entry but the paper discussed the German version.", ZH),
    ("The study compared the German version with the Chinese glossary entry.", EN),
    ("The study compared the Chinese glossary entry with the German version.", EN),
    ("Does that paper have a Chinese version?", EN),
    ("Does this paper discuss the Chinese version?", EN),
    ("Could you provide a Chinese translation when you reply?", EN),
    ("Please send your Chinese translation.", EN),
    ("I don't want the Chinese version.", EN),
    ("Please don't send the Chinese glossary page.", EN),
    ("I do not need the Chinese glossary entry.", EN),
    ("I already have the Chinese glossary link.", EN),
    ("I've already read the Chinese glossary entry.", EN),
    ("We have the Chinese glossary entry already.", EN),
    ("I already have the Chinese glossary entry for publication bias.", EN),
    ("The Chinese glossary page isn't needed.", EN),
    ("I used the Chinese glossary page in my course.", EN),
    ("The Chinese glossary page was helpful.", EN),
    ("The Chinese glossary entry isn't useful to me.", EN),
    ("No Chinese glossary link, please.", EN),
    ("I bookmarked the glossary page yesterday.", EN),
    ("Could you send the Chinese glossary link if available?", ZH),
    ("Please send the Chinese version, not the English one.", ZH),
    ("Please send the Chinese version not the English one.", ZH),
    ("Please send the Chinese version — not the English one.", ZH),
    ("Please send the Chinese version but not the English one.", ZH),
    ("Not the English version — the Chinese one.", ZH),
    ("I don't need the Chinese or German version.", EN),
    ("I need the Chinese glossary entry, not the English glossary page.", ZH),
    ("Not the English edition, but the Chinese version.", ZH),
    ("I already have the English one, please send the Chinese glossary link.", ZH),
    ("I already have the English one and please send the Chinese version.", ZH),
    ("I have the English glossary page, and please share the Chinese glossary link.", ZH),
    ("I already have the English version and I need the Chinese one.", ZH),
    ("I have the English version — I need the Chinese one.", ZH),
    ("I have the English version and please answer in Chinese.", EN),
    ("I have the English version and please send the Chinese or German edition.", INDEX),
    ("I already have the English and Chinese versions.", EN),
    ("I already have the English version, the Chinese version too.", EN),
    ("I do not need the English version, the Chinese version either.", EN),
    ("I do not need the Chinese version, the German version, or the Turkish version.", EN),
    ("I already have it. Please send the Chinese version.", ZH),
    ("I already read it. In Chinese please.", ZH),
    ("Please send the glossary entry in Chinese.", ZH),
    ("Can you send the glossary term in Chinese?", ZH),
    ("Give me the FORRT glossary page in Chinese.", ZH),
    ("Where is the glossary entry in Chinese?", ZH),
    ("Where is the FORRT glossary page in Chinese?", ZH),
    ("Is there a glossary entry in Chinese?", ZH),
    ("Do you have the glossary entry in Chinese?", ZH),
    ("The glossary entry in Chinese would help.", ZH),
    ("Could I see the entry in Chinese?", ZH),
    ("Where is the version in Chinese?", ZH),
    ("Where is the glossary entry in Chinese or English?", INDEX),
    ("Do you have the version in Chinese of the survey?", EN),
    ("Is there a link in Chinese to the questionnaire?", EN),
    ("Do you have the version in Chinese or English of the survey?", EN),
    ("Is there a link in Chinese or German to the questionnaire?", EN),
    ("The entry in Chinese or German was helpful.", EN),
    ("Please send the glossary entry in Chinese or the glossary entry in German.", INDEX),
    ("Please send the Chinese glossary entry; I also need the German version.", INDEX),
    ("I prefer the Chinese glossary entry because I already have the German version.", ZH),
    ("Please send the Chinese glossary entry and the German version of the survey.", ZH),
    ("Please send the German version of the survey and the Chinese glossary entry.", ZH),
    ("I need the Chinese glossary entry as well as the English one.", INDEX),
    ("Please send both the English and Chinese editions of the glossary entry.", INDEX),
    ("Please send both the Chinese and English versions of the questionnaire.", EN),
    ("I prefer the Chinese glossary entry and I already have the German version.", ZH),
    ("I have the English version and I'd like the Chinese one.", ZH),
    ("I have the English version - I need the Chinese one.", ZH),
    ("Please send the glossary entry in English or German.", INDEX),
    ("I need it in Chinese.", ZH),
    ("If possible, please point me to the Chinese edition.", ZH),
    ("The Chinese version would be great.", ZH),
    ("Could you provide its Chinese URL?", ZH),
    ("I teach English but prefer the Chinese edition.", ZH),
    ("I teach in English but need the Chinese version.", ZH),
    ("Ich unterrichte auf Englisch, aber brauche die chinesische Version.", ZH),
    ("A Chinese version for my seminar would help.", ZH),
    ("I'm after a Chinese translation of this entry.", ZH),
    ("Could I get the Chinese version of the questionnaire?", EN),
    ("Where is the survey’s Chinese version?", EN),
    ("Does the questionnaire have a Chinese translation?", EN),
    ("Please provide a Chinese link to the survey.", EN),
    ("Would a Chinese or German URL be possible?", INDEX),
    ("I prefer Chinese.", ZH),
    ("Could I have the Chinese one?", ZH),
    ("Please send me the Chinese version of your reply.", EN),
    ("I teach Chinese.", EN),
    ("I want Chinese studies.", EN),
    ("Could you give me the Chinese edition instead?", ZH),
    ("I'd prefer the entry in Chinese.", ZH),
    ("I want a link to the Chinese version.", ZH),
    ("Can I have it in Chinese or English?", INDEX),
    ("Please send the Chinese or German version.", INDEX),
    ("Please send either the German or English version.", INDEX),
    ("Please translate your answer into Chinese.", EN),
    ("I want the Chinese version of your answer.", EN),
    ("Could you respond in Chinese?", EN),
    ("I teach in Chinese.", EN),
    ("I need papers in Chinese.", EN),
    ("Are there replication studies in Chinese?", EN),
    ("What do Chinese studies say?", EN),
])
def test_adjacent_edition_requests_are_scoped_to_the_entry(tmp_path, instruction, expected):
    pages = chat(tmp_path, "both").forrt_pages
    for question in (f"{instruction} {DIRECT}", f"{DIRECT} {instruction}"):
        assert pages._prepare_pages(question)[2][0]["url"] == expected
        assert pages.extra_sources(question, None)[0]["url"] == expected


@pytest.mark.parametrize("noun", ["one", "version"])
@pytest.mark.parametrize("predicate,expected", [
    ("We very much need", ZH),
    ("I also still need", ZH),
    ("I still often use", EN),
    ("I at this point really want", ZH),
    ("I for that reason need", ZH),
    ("I, if possible, need", ZH),
    ("I, when teaching, prefer", ZH),
    ("We'd use", ZH),
    ("I at present use", EN),
    ("I at this point already have", EN),
    ("I teach students who need", EN),
    ("I teach a class whose students need", EN),
    ("I run a lab where students need", EN),
    ("I see colleagues prefer", EN),
    ("I hear students want", EN),
    ("We heard they prefer", EN),
    ("I doubt people want", EN),
    ("I cannot possibly want", EN),
    ("I already have the German version and may send", EN),
])
def test_followup_distinguishes_the_speakers_preference_from_a_report(tmp_path, predicate, noun, expected):
    pages = chat(tmp_path, "both").forrt_pages
    typed = f"{predicate} the Chinese {noun}."
    assert pages._prepare_pages(DIRECT, language_text=typed)[2][0]["url"] == expected
    assert pages.extra_sources(DIRECT, None, language_text=typed)[0]["url"] == expected


@pytest.mark.parametrize("noun", ["one", "version", "glossary entry"])
@pytest.mark.parametrize("instruction,expected", [
    ("I wonder if you have the Chinese {}?", ZH),
    ("Can you check whether you have the Chinese {}?", ZH),
    ("Could you tell me whether my students have the Chinese {}?", EN),
    ("Do you know if the authors have the Chinese {}?", EN),
    ("I need the Chinese {} if available.", ZH),
    ("Please send the Chinese {} if you can find it.", ZH),
])
def test_indirect_requests_keep_the_same_edition(tmp_path, noun, instruction, expected):
    pages = chat(tmp_path, "both").forrt_pages
    typed = instruction.format(noun)
    for query, turn in [(DIRECT, typed), (f"{DIRECT} {typed}", None)]:
        assert pages._prepare_pages(query, language_text=turn)[2][0]["url"] == expected
        assert pages.extra_sources(query, None, language_text=turn)[0]["url"] == expected


@pytest.mark.parametrize("typed", [
    "I teach the Chinese one.",
    "Can you send the Chinese one-page summary?",
    "I wonder if you have the Chinese one of the questionnaire?",
    "I need the Chinese one if available and the German version of the paper.",
])
def test_pronoun_does_not_turn_another_object_into_a_glossary_edition(tmp_path, typed):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(DIRECT, language_text=typed)[2][0]["url"] == EN
    assert pages.extra_sources(DIRECT, None, language_text=typed)[0]["url"] == EN


@pytest.mark.parametrize("noun", ["one", "version"])
@pytest.mark.parametrize("wording,expected", [
    ("Just the Chinese {}, please.", ZH),
    ("Also send the Chinese {}.", ZH),
    ("Provide the Chinese {}.", ZH),
    ("Can I also have the Chinese {}?", ZH),
    ("I already have the English version. Can I also have the Chinese {}?", ZH),
    ("Is there a Chinese {}?", ZH),
    ("Do you happen to have the Chinese {}?", ZH),
    ("I wonder whether the Chinese {} is available.", ZH),
    ("I as an instructor need the Chinese {}.", ZH),
    ("I for my own part need the Chinese {} and reply in French.", ZH),
    ("We are at long last looking for the Chinese {}.", ZH),
    ("I am trying to track down the Chinese {}.", ZH),
    ("I need the English {} and also the Chinese {}.", INDEX),
    ("I need just the Chinese {}.", ZH),
    ("I wonder if there is a Chinese {}?", ZH),
    ("Do you know if there is a Chinese {}?", ZH),
    ("I think the Chinese {} would be great.", ZH),
    ("I'd like you to send me the Chinese {}.", ZH),
    ("Do you mind sharing the Chinese {}?", ZH),
    ("I could really use the Chinese {}.", ZH),
    ("Please send me and my students the Chinese {}.", ZH),
    ("Please send me, if possible, the Chinese {}.", ZH),
    ("Please keep it brief; my students read the Chinese {}.", EN),
    ("Could you keep it short, my students use the Chinese {}.", EN),
    ("Please write a short note — the Chinese {} was mentioned in our workshop.", EN),
    ("I think the Chinese {} is outdated.", EN),
    ("I use only the Chinese {}.", EN),
    ("I these days rely on the Chinese {}.", EN),
    ("Keep the answer short. I by now downloaded the Chinese {}.", EN),
    ("I teach entry-level students who need the Chinese {}.", EN),
    ("I gather students need the Chinese {}.", EN),
    ("As you know, I teach the Chinese {}.", EN),
    ("Thank you, I cited the Chinese {}.", EN),
    ("You already sent the Chinese {}.", EN),
    ("My supervisor insists on the Chinese {}.", EN),
    ("Could you tell me whether my students use the Chinese {}?", EN),
])
def test_an_edition_changes_only_on_evidence_of_a_request(tmp_path, wording, noun, expected):
    pages = chat(tmp_path, "both").forrt_pages
    typed = wording.replace("{}", noun)
    for query, turn in [(DIRECT, typed), (f"{DIRECT} {typed}", None), (f"{typed} {DIRECT}", None)]:
        assert pages._prepare_pages(query, language_text=turn)[2][0]["url"] == expected
        assert pages.extra_sources(query, None, language_text=turn)[0]["url"] == expected


@pytest.mark.parametrize("typed,expected", [
    ("Do you have it in Chinese?", ZH),
    ("Is it available in Chinese?", ZH),
    ("I need both the English and Chinese versions.", INDEX),
    ("I need either the Chinese or English version.", INDEX),
    ("Weißt du, ob es eine chinesische Version gibt?", ZH),
    ("Could you pull up the Chinese entry for me?", ZH),
    ("Please ignore the Chinese version.", EN),
    ("Ich möchte kurz wissen, warum meine Studierenden die chinesische Version nutzen.", EN),
    ("I'm interested in the Chinese one.", ZH),
    ("You use it in Chinese.", EN),
    ("I find it in Chinese.", EN),
    ("I bookmarked the Chinese glossary entry.", EN),
])
def test_bare_and_explicit_editions_need_the_same_evidence(tmp_path, typed, expected):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(DIRECT, language_text=typed)[2][0]["url"] == expected
    assert pages.extra_sources(DIRECT, None, language_text=typed)[0]["url"] == expected


@pytest.mark.parametrize("typed", [
    "Can you help me get the Chinese version?",
    "How can I access the Chinese version?",
    "Does the Chinese version exist?",
    "Have you got the Chinese version?",
    "I wonder if there's also a Chinese version?",
    "I think that the Chinese version would help.",
    "Any chance you have the Chinese version?",
    "I hope there is a Chinese version.",
    "Can I ask you for the Chinese version?",
    "Could I trouble you for the Chinese version?",
    "I'd rather read the Chinese version.",
    "I'd be interested in the Chinese version.",
    "I would appreciate it if you sent the Chinese version.",
    "I've been looking for the Chinese version.",
    "I'm trying to access the Chinese version.",
    "I wanted the Chinese version, not the English one.",
    "Sorry, I meant the Chinese version.",
    "No, the Chinese version.",
    "I want my students to read the Chinese version.",
    "Please send me and my students just the Chinese version.",
    "If possible, the Chinese version please.",
    "Great, and the Chinese version?",
    "And where is the Chinese version?",
    "Maybe you could send the Chinese version.",
    "Change it to the Chinese version.",
    "Can I see it in Chinese?",
    "I need it in Chinese for my class.",
    "Ich bräuchte die chinesische Version.",
    "Ich wollte die chinesische Version.",
    "Mir wäre die chinesische Version lieber.",
    "Wie komme ich zur chinesischen Version?",
    "Weißt du, ob es auch eine chinesische Version gibt?",
    "Give me the Chinese one rather than the English one.",
    "Give me the Chinese version instead of the English version.",
    "Wechsle bitte zur chinesischen Version.",
    "Öffne bitte die chinesische Version.",
    "Darf ich die chinesische Version sehen?",
    "Hätten Sie auch die chinesische Version?",
    "Weißt du, ob die chinesische Version auch verfügbar ist?",
    "Do you know if the Chinese version is also online?",
    "Unless I missed it, is there a Chinese version?",
    "Let's see it in Chinese.",
    "Switch to Chinese.",
    "Give me the Mandarin version.",
    "The Chinese version for my class, please.",
    "I need the Chinese entry for my class.",
    "Ich brauche den chinesischen Glossarlink für meine Folien.",
    "Ist die chinesische Version verfügbar?",
    "Sind chinesische Versionen verfügbar?",
    "Sorry, I meant to ask for the Chinese entry.",
    "I wanted to read the Chinese version.",
    "Wechsle bitte auf Chinesisch.",
    "Could you provide the Chinese version of this definition?",
    "Can I see the Chinese definition?",
    "Wechsel auf Chinesisch.",
    "I'd like the Chinese version of this entry for my slides.",
    "I need the Chinese entry for the class.",
    "Geht das auch auf Chinesisch?",
    "Hast du das auf Chinesisch?",
    "Wo ist der chinesische Glossareintrag zu finden?",
    "Magst du mir die chinesische Ausgabe schicken?",
    "Ich möchte, dass du mir die chinesische Version schickst.",
    "Mind sharing the Chinese version?",
    "Bitte die chinesische Übersetzung dieses Eintrags anzeigen.",
    "Gibt es diesen Eintrag auch auf Chinesisch?",
    "Ist diese Seite auf Chinesisch verfügbar?",
    "Hätten Sie diesen Eintrag auch auf Chinesisch?",
    "Kann ich das auf Chinesisch sehen?",
    "Liegt das auch auf Chinesisch vor?",
    "Nochmal auf Chinesisch, bitte.",
    "I'd rather read this in Chinese.",
    "Would it be possible to view this in Chinese?",
    "Same entry in Chinese, thanks.",
    "Bitte zur chinesischen Fassung wechseln.",
    "Bitte auf Chinesisch öffnen.",
    "I prefer reading this in Chinese.",
    "Would you mind showing this in Chinese?",
    "Können wir das auf Chinesisch ansehen?",
    "Ich lese das lieber auf Chinesisch.",
    "Ist das auf Chinesisch zu finden?",
    "Würdest du bitte auf Chinesisch wechseln?",
    "Gerne auf Chinesisch.",
    "Und jetzt auf Chinesisch?",
    "Gibt es das hier auch auf Chinesisch?",
    "Dasselbe auf Chinesisch.",
    "Stell das mal auf Chinesisch um.",
    "Lässt sich das auf Chinesisch anzeigen?",
    "Which URL is the Chinese version?",
    "Switch that over to Chinese.",
    "Display this in Chinese.",
    "Sorry, meant to request the Chinese edition.",
])
def test_natural_edition_requests(tmp_path, typed):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(DIRECT, language_text=typed)[2][0]["url"] == ZH
    assert pages.extra_sources(DIRECT, None, language_text=typed)[0]["url"] == ZH


@pytest.mark.parametrize("typed", [
    "Unfortunately, the Chinese version is outdated.",
    "Recently, the Chinese version was updated.",
    "Honestly, the Chinese version confuses my students.",
    "Only the Chinese version was updated.",
    "Both the English and Chinese versions were updated.",
    "The Chinese version contains a typo.",
    "The link to the Chinese version is broken.",
    "Your link goes to the Chinese version.",
    "I like the Chinese version.",
    "I can already access the Chinese version.",
    "I will send you the Chinese version.",
    "I would recommend the Chinese version to my students.",
    "I no longer need the Chinese version.",
    "Please do not use the Chinese version.",
    "Please omit the Chinese version.",
    "Do you mind skipping the Chinese version?",
    "No Chinese version please.",
    "You gave me the Chinese version.",
    "Why did you send the Chinese version?",
    "Could you tell me why the Chinese version is different?",
    "Please keep it brief; the Chinese version differs from English.",
    "Is this the same as the Chinese version?",
    "Someone sent me the Chinese version.",
    "If you used the Chinese version, what changed?",
    "If you compared the Chinese version, what differs?",
    "Wollten die Autoren die chinesische Version?",
    "Meinten die Autoren die chinesische Version?",
    "Brauchen Studierende die chinesische Version?",
    "Reviewers asked for the Chinese version.",
    "Students need the Chinese version.",
    "Do students prefer the Chinese version?",
    "Who translated the Chinese version?",
    "Thank you for the Chinese version.",
    "Warum schickst du mir die chinesische Version?",
    "Bitte ignoriere die chinesische Version.",
    "Ignoriere bitte die chinesische Version.",
    "Überspringe bitte die chinesische Version.",
    "Meine Studierenden brauchen die chinesische Version.",
    "In the Chinese version, they call it something else.",
    "Both the Chinese version and the English version were updated.",
    "Both the Chinese version and the Spanish one were reviewed.",
    "Got it, and the Chinese version also mentions funnel plots.",
    "Actually, the Chinese version also has a typo.",
    "The Chinese version, however, is outdated.",
    "The Chinese version (from 2022) is outdated.",
    "The Chinese version for my class was confusing.",
    "Is the Chinese version up to date?",
    "Chinese for my class is hard.",
    "Für meine Folien brauche ich auch den chinesischen Begriff.",
    "I teach it in Chinese for my class.",
    "The Chinese version (from 2022) cites Rosenthal.",
    "The Chinese version for my class confuses students.",
    "Ist die chinesische Version aktuell?",
    "I wanted to say the Chinese version is outdated.",
    "I wanted to thank you for the Chinese version.",
    "I need the Chinese link for our survey.",
    "I wanted to add that the Chinese version has a typo.",
    "I want to add that the Chinese version has a typo.",
    "I meant to point out that the Chinese version is outdated.",
    "I wanted to comment on the Chinese version.",
    "Mind skipping the Chinese version?",
    "Ich wollte nur sagen, dass die chinesische Version veraltet ist.",
    "Ich wollte mich für die chinesische Version bedanken.",
    "Die chinesische Version kann man aufrufen.",
    "Die chinesische Version ist schwer zu finden.",
    "Diese chinesische Version ist veraltet.",
    "A student in my seminar asked whether a Chinese edition exists.",
    "Meine Kollegin fragte, ob die chinesische Ausgabe verfügbar ist.",
    "Give me the English one rather than the Chinese one.",
    "Would you mind leaving out the Chinese version?",
])
def test_natural_statements_about_an_edition(tmp_path, typed):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(DIRECT, language_text=typed)[2][0]["url"] == EN
    assert pages.extra_sources(DIRECT, None, language_text=typed)[0]["url"] == EN


@pytest.mark.parametrize("typed", [
    "Give me the English and Chinese ones.",
    "Please send me and my students both the English and Chinese versions.",
    "Ich brauche sowohl die englische als auch die chinesische Version.",
])
def test_two_requested_editions_return_the_index(tmp_path, typed):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(DIRECT, language_text=typed)[2][0]["url"] == INDEX
    assert pages.extra_sources(DIRECT, None, language_text=typed)[0]["url"] == INDEX


def test_missing_edition_and_missing_concept_are_distinct(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    fallback = pages.extra_sources("Where is the Chinese FORRT Glossary entry for citation bias?", None)
    assert fallback[0]["url"] == OTHER and "fallback" in fallback[0]["title"]
    missing = pages._prepare_pages("Where is the FORRT Glossary entry for publication bias in Spanish?")[2]
    assert missing[0]["url"] == EN and "no indexed Spanish entry" in missing[0]["title"]
    absent = "What is citation bias, and where is the FORRT glossary entry for quasar sparkle?"
    assert [p["url"] for p in pages._prepare_pages(absent)[2]] == [INDEX]
    assert [p["url"] for p in pages.extra_sources(absent, None)] == [INDEX]


@pytest.mark.parametrize("separate", [False, True])
@pytest.mark.parametrize("question", [MIXED[:-1] + " in Chinese?", MIXED + " I need it in Chinese."])
def test_mixed_keeps_paper_and_only_the_requested_edition(tmp_path, separate, question):
    q = chat(tmp_path, "both")
    q.config["EVIDENCE_ROUTING"] = separate
    pages = q.forrt_pages
    pages.retrieve = lambda *a, **kw: []  # no live page candidate
    english = pages.content.nodes[-1]
    paper = TextNode(text="Research.", metadata={"title": "Paper", "link_to_resource": "https://x"})
    q.document_retriever.retrieve_and_rerank = lambda *a: ([english, paper], [])
    q.answer_cache = object()  # a semantic cache hit could return another edition
    record = {}
    final = list(q.get_response(question, "chat", evidence=record))[-1]
    assert final["outcome"] == "both"
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == ["https://x", ZH]


def test_ambiguous_short_title_and_language_index_are_not_entry_hits(tmp_path):
    content = chat(tmp_path, "forrt").forrt_pages.content
    for title, path in (("Model (statistical)", "model_statistical/"),
                        ("Model (computational)", "model_computational/"), ("Unlinked", "")):
        url = INDEX + "english/" + path
        content.pages[url] = {"title": title, "markdown": title}
        content.nodes.append(TextNode(text=title, metadata={"material_type": "FORRT Glossary", "title": title,
                                                           "language": "english", "link_to_resource": url}))
    assert content.glossary_entry("Where is the glossary entry for model?", "english") is None
    assert content.glossary_entry("Where is the glossary entry for unlinked?", "english") is None
    match = content.glossary_entry("Where is the glossary entry for Model (statistical)?", "english")
    assert match["url"].endswith("/model_statistical/")


def test_missing_term_reserves_index_even_when_live_selection_misses(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    index = {"url": INDEX, "title": "Glossary"}
    pages.records.append(index)
    pages.config["FORRT_IN_PAPERS_MAX_PAGES"] = 1
    pages.retrieve = lambda *a, **kw: [{"rec": pages.records[0], "score": 1}]
    question = "Where is the FORRT Glossary entry for quasar sparkle?"
    assert pages._prepare_pages(question)[2][0]["url"] == INDEX
    assert [p["url"] for p in pages.extra_sources(question, None)] == [INDEX]


@pytest.mark.parametrize("typed,expected", [
    ("And what about publication bias?", ZH),
    ("Why did you mention English?", ZH),
    ("Please send the English version.", EN),
    ("And in English?", EN),
    ("What about in English?", EN),
    ("Und auf Englisch?", EN),
    ("Or in English?", EN),
    ("Thanks! In English please.", EN),
    ("I need the English version of publication bias.", EN),
    ("Please send the English version of the glossary entry.", EN),
    ("Please send the English version of the questionnaire.", ZH),
    ("What is the English term?", ZH),
    ("Please send the English glossary term.", EN),
    ("I don't need the English glossary link.", ZH),
    ("I don't need the English glossary entry for publication bias.", ZH),
    ("I already have the English glossary page.", ZH),
    ("I need the English version, not the Chinese version.", EN),
    ("I have the Chinese page and please send the English one.", EN),
    ("The FORRT glossary entry in English, please.", EN),
    ("Ich brauche den Glossareintrag auf Englisch.", EN),
    ("Den FORRT-Glossareintrag auf Englisch bitte.", EN),
    ("Where is the glossary entry in English?", EN),
    ("Wo ist der Glossareintrag auf Englisch?", EN),
    ("Wo finde ich den Glossareintrag auf Englisch?", EN),
    ("Gibt es den Glossareintrag auf Englisch?", EN),
    ("Ich suche den Glossareintrag auf Englisch.", EN),
    ("I prefer the English glossary entry because I teach in German.", EN),
    ("Please send the English glossary entry; I also teach in German.", EN),
    ("I prefer the glossary entry in English because I teach in German.", EN),
    ("I need the English or German glossary entry.", INDEX),
    ("Do you have the version in English or German of the survey?", ZH),
    ("Is there a link in English or German to the questionnaire?", ZH),
    ("The entry in English or German was helpful.", ZH),
    ("The paper compared the Chinese version and the entry in English.", ZH),
    ("The study discussed the German paper and the glossary page in English.", ZH),
    ("Please send the Chinese version of the survey and the English one.", ZH),
    ("Please send the English link and the German link to the questionnaire.", ZH),
    ("I need the English and German versions of the survey.", ZH),
    ("The paper discussed the French version but I want the English glossary entry.", EN),
    ("The paper is in German; could you send me the English version?", EN),
    ("Please send the English version and answer in German.", EN),
    ("I need the English version and I also need the German version of the paper.", ZH),
    ("I need the German version of the paper and I also need the English one.", ZH),
    ("I need the English glossary entry and I also need the German version of the paper.", EN),
    ("I need the German version of the paper and I also need the English glossary entry.", EN),
    ("The study compared the French version with the English glossary entry.", ZH),
    ("The study compared the English glossary entry with the French version.", ZH),
    ("Please send the English glossary entry; I also need the German version.", INDEX),
    ("Please send the English glossary entry and I also need the German version.", INDEX),
    ("Please send the English glossary entry or the glossary entry in German.", INDEX),
    ("I need the glossary entry in English or the glossary entry in German.", INDEX),
    ("Please send the English glossary entry, or perhaps the German version.", INDEX),
    ("I need the English glossary entry as well as the German one.", INDEX),
    ("I need the German glossary entry as well as the English one.", INDEX),
    ("Please send both the German and English editions of the glossary entry.", INDEX),
    ("Please send the English glossary entry and the German version of the survey.", EN),
    ("Please send the German version of the survey and the English glossary entry.", EN),
    ("I prefer the English glossary entry because I already have the German version.", EN),
    ("Ich brauche den englischen Glossareintrag und ich möchte die deutsche Version.", INDEX),
    ("Please send the glossary entry in English or German.", INDEX),
    ("Actually, I need the glossary entry for publication bias in English or German.", INDEX),
    ("The English glossary page is not needed.", ZH),
    ("Ich brauche den englischen Glossareintrag nicht.", ZH),
    ("Please give me your answer in English.", ZH),
    ("I teach in English.", ZH),
    ("I need the English version, I already have the French paper, and I also need the German survey.", ZH),
    ("I need the English version, and the survey in German worked well.", EN),
    ("I teach students who need the English one.", ZH),
    ("I'd use the English version.", EN),
    ("Ich habe die chinesische Version, finde ich die englische Version?", EN),
    ("What about German or Chinese studies?", ZH),
    ("In English instead?", EN),
])
def test_followup_prefers_current_edition_then_rephrased_edition(tmp_path, typed, expected):
    pages = chat(tmp_path, "both").forrt_pages
    query = "Where is the Chinese FORRT Glossary entry for publication bias?"
    assert pages._prepare_pages(query, language_text=typed)[2][0]["url"] == expected
    assert pages.extra_sources(query, None, language_text=typed)[0]["url"] == expected


def add_entry(content, title, concept, language, slug):
    url = f"{INDEX}{language}/{slug}/"
    content.pages[url] = {"title": title, "markdown": title}
    content.nodes.append(TextNode(text=title, metadata={"title": title, "en_title": concept, "language": language,
                                                       "material_type": "FORRT Glossary", "link_to_resource": url}))
    return url


def test_collection_does_not_steal_terms_from_other_clauses(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    for title in ("Open Science", "Preregistration", "Registered Report"):
        add_entry(pages.content, title, title, "english", title.lower().replace(" ", "_"))
    for query in (questions.by_id()["new46"]["question"], "Where is the FORRT glossary of open science?",
                  "Where is the glossary entry for quasar sparkle, and what does research say about citation bias?"):
        assert [p["url"] for p in pages.extra_sources(query, None)] == [INDEX]


def test_exact_translation_beats_another_concepts_short_name(tmp_path):
    content = chat(tmp_path, "both").forrt_pages.content
    add_entry(content, "Modell (statistisch)", "Alpha", "german", "alpha")
    exact = add_entry(content, "Modell", "Zeta", "german", "zeta")
    assert content.glossary_entry("Wo ist der FORRT-Glossar-Eintrag zu Modell?", "german")["url"] == exact


def test_edition_request_keeps_commas_in_the_repeated_title(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    title = "Non-Intervention, Reproducible, and Open Systematic Reviews (NIRO-SR)"
    add_entry(pages.content, title, title, "english", "niro")
    german = add_entry(pages.content, title, title, "german", "niro")
    query = f"Where is the glossary entry for {title}? The German version of the {title} entry would help."
    assert pages._prepare_pages(query)[2][0]["url"] == german
    assert pages.extra_sources(query, None)[0]["url"] == german


@pytest.mark.parametrize("question,expected", [
    ("Does FORRT have a glossary of open science terms\nAlso, what is the difference between a preregistration and a registered report?", INDEX),
    ("Does FORRT have a glossary? Where is the publication bias glossary entry?", EN),
    ("Where is the FORRT glossary of open science terms? Where is the publication bias glossary entry?", EN),
    ("Where is the glossary entry for citation bias? Where is the glossary entry for an unknown term?", INDEX),
    ("Where is the glossary entry for publication bias? Where is the Chinese glossary page on quasar sparkle?", INDEX),
    ("Where is the glossary entry for publication bias? Where is the Chinese glossary entry for citation bias?", OTHER),
    ("Where is the glossary entry for publication bias? Where is the Chinese glossary entry for citation bias or publication bias?", INDEX),
    ("Where is the glossary entry for publication bias? Where is the Chinese glossary entry for citation bias indicators?", INDEX),
    ("Where is the glossary entry for publication bias? I already know the glossary. Please send the Chinese version.", ZH),
    ("Where is the glossary entry for publication bias? Where is the citation bias or publication bias glossary entry?", INDEX),
    ("Where is the glossary entry for publication bias? Where is the quasar sparkle glossary entry?", INDEX),
    ("Where is the glossary entry for publication bias? I have a question about the glossary entry for citation bias.", OTHER),
    ("Where is the glossary entry for publication bias? I don't need the English glossary link. Please send the Chinese one.", ZH),
    ("I can't find the FORRT glossary entry for publication bias. Can you link it?", EN),
    ("I haven't found the Chinese glossary page for publication bias.", ZH),
    ("I couldn't locate the entry for publication bias in the glossary.", EN),
    ("Where is the glossary entry for citation bias? I can't find the glossary entry for publication bias.", EN),
    ("Where is the glossary entry for citation bias? I can't find the glossary entry for quasar sparkle.", INDEX),
    ("Where is the FORRT open science glossary entry for publication bias?", EN),
    ("Where is the FORRT open science glossary entry for quasar sparkle?", INDEX),
    ("Where is the FORRT glossary entry for publication\nbias in Chinese?", ZH),
])
def test_collection_names_and_line_breaks_on_both_routes(tmp_path, question, expected):
    pages = chat(tmp_path, "both").forrt_pages
    for title in ("Open Science", "Preregistration", "Registered Report"):
        add_entry(pages.content, title, title, "english", title.lower().replace(" ", "_"))
    assert pages._prepare_pages(question)[2][0]["url"] == expected
    assert pages.extra_sources(question, None)[0]["url"] == expected


def test_very_short_followup_uses_language_of_expanded_request(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    german = add_entry(pages.content, "Publikationsbias", TERM, "german", "publikationsbias")
    query = "Wo ist der FORRT-Glossar-Eintrag zu Publikationsbias?"
    typed = "Und Publikationsbias?"
    assert pages._prepare_pages(query, language_text=typed)[2][0]["url"] == german
    assert pages.extra_sources(query, None, language_text=typed)[0]["url"] == german


@pytest.mark.parametrize("question,expected", [
    ("Can you link the FORRT glossary term for publication bias?", "english"),
    ("Can you link the FORRT glossary term publication bias?", "english"),
    ("Can you link the Chinese glossary term for publication bias?", "chinese"),
    ("Can you link the glossary term for publication bias indicators?", "index"),
    ("Can you link the glossary term for citation bias or publication bias?", "index"),
    ("Wo finde ich den FORRT-Glossarbegriff zu Publikationsbias?", "german"),
    ("Wo finde ich den FORRT-Glossarbegriff Publikationsbias?", "german"),
    ("Wo finde ich den FORRT-Glossar-Begriff Publikationsbias?", "german"),
    ("Wo finde ich den englischen Glossarbegriff zu Publikationsbias?", "english"),
    ("Wo finde ich den Glossarbegriff zu Publikationsbias bei Studien?", "index"),
    ("Wo finde ich die Glossarbegriffe zu Open Science und Publikationsbias?", "index"),
    ("Wo finde ich den FORRT Open Science Glossar-Eintrag zu Publikationsbias?", "german"),
    ("Wo finde ich den FORRT Open Science Glossar-Eintrag zu Quasarfunkeln?", "index"),
    ("Wo finde ich den Eintrag zu Publikationsbias im FORRT-Glossar?", "german"),
    ("请问在哪里可以找到开放科学术语表中的发表偏倚条目？", "chinese"),
    ("Does FORRT have an open science glossary?", "index"),
    ("Where is the FORRT open science glossary?", "index"),
    ("Does FORRT have an open science glossary in German?", "index"),
    ("Wo finde ich das FORRT Open Science Glossar?", "index"),
    ("请问在哪里可以找到开放科学术语表？", "index"),
    ("Where in the FORRT glossary of open science terms is publication bias?", "english"),
    ("Where is the publication bias glossary entry?", "english"),
    ("Where can I find publication bias in the FORRT glossary?", "english"),
    ("Does FORRT have an entry for publication bias in the glossary?", "english"),
])
def test_glossary_subject_does_not_override_the_requested_term(tmp_path, question, expected):
    pages = chat(tmp_path, "both").forrt_pages
    add_entry(pages.content, "Open Science", "Open Science", "english", "open_science")
    add_entry(pages.content, "开放科学", "Open Science", "chinese", "open_science")
    german = add_entry(pages.content, "Publikationsbias", TERM, "german", "publikationsbias")
    url = {"german": german, "chinese": ZH, "english": EN, "index": INDEX}[expected]
    assert pages._prepare_pages(question)[2][0]["url"] == url
    assert pages.extra_sources(question, None)[0]["url"] == url


@pytest.mark.parametrize("term", ["canonical correlation", "finding null results"])
def test_line_wrap_before_partial_question_word_keeps_the_term(tmp_path, term):
    pages = chat(tmp_path, "both").forrt_pages
    url = add_entry(pages.content, term, term, "english", term.replace(" ", "_"))
    question = f"Where is the FORRT glossary entry for\n{term}?"
    assert pages._prepare_pages(question)[2][0]["url"] == url
    assert pages.extra_sources(question, None)[0]["url"] == url


@pytest.mark.parametrize("question,language", [
    ("FORRT术语表中的预注册条目在哪里？请提供德语版本。", "german"),
    ("请问德语FORRT术语表中的预注册条目在哪里？", "german"),
    ("请问英语 FORRT 术语表中的预注册条目在哪里？", "english"),
    ("أين مدخل التسجيل المسبق في مسرد FORRT الألماني؟", "german"),
    ("Kannst du mir den FORRT Glossary Eintrag zu Präregistrierung auf Englisch zeigen?", "english"),
    ("Kannst du mir den FORRT Glossary Eintrag zu Präregistrierung zeigen?", "german"),
    ("Wo ist der FORRT-Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version vom Glossar-Eintrag.", "english"),
    ("Wo ist der FORRT-Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version des Glossareintrags.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version der Einträge.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version der Glossareinträge.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Übersetzung der Glossarbegriffe.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Fassung von den Glossarseiten.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version der Eintragsliste.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche den englischen Glossareintrag.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche den englischen Glossareintrag nicht.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Bitte nicht die englische Glossarseite.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Wir benötigen keine englische Glossarseite.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich habe den englischen Glossareintrag schon.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich habe die deutsche Version und bitte um die englische Ausgabe.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche den Glossareintrag auf Englisch.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich habe es. Bitte die englische Version.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich habe die deutsche Version, die englische Version auch.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Die englische Glossarseite kenne ich bereits.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich habe die englische Version gestern gelesen.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich hätte gern den Eintrag auf Englisch.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich hatte den englischen Glossareintrag.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Bitte die englische Version, nicht die deutsche.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Bitte die englische Version nicht die deutsche.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Die englische Version aber nicht die deutsche.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Nicht die deutsche Fassung, sondern die englische Version.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Bitte schick mir die englische Fassung nicht.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Wie ist der englische Begriff?", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche den englischen Glossarbegriff.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Bitte schick mir die englische Glossar-Seite.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Den englischen FORRT-Glossareintrag bitte.", "english"),
    ("FORRT术语表中的预注册条目在哪里？我需要德语术语表条目。", "german"),
    ("Wo ist der FORRT-Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version der Glossarseite, bitte.", "english"),
    ("Wo ist der FORRT-Glossar-Eintrag zu Präregistrierung? Wie ist die englische Übersetzung der Präregistrierung?", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Hat der Fragebogen eine englische Version?", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Gibt es eine englische Version vom Fragebogen?", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version für die Studie.", "german"),
    ("Ich suche die englische Version. Wo ist der Glossar-Eintrag zu Präregistrierung?", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Die englische Fassung wäre hilfreich.", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich brauche die englische Version des Fragebogens.", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Ich suche die englische Übersetzung der Antwort.", "german"),
    ("Ich möchte die englische Ausgabe. Wo ist der Glossar-Eintrag zu Präregistrierung?", "english"),
    ("Wo finde ich den FORRT-Glossareintrag zu Präregistrierung? Ich brauche die englische Version.", "english"),
    ("Könntest du mir die englische Fassung schicken? Wo ist der Glossar-Eintrag zu Präregistrierung?", "english"),
    ("Kannst du mir den FORRT-Glossareintrag zu Präregistrierung auf Englisch zeigen?", "english"),
    ("Könntest du mir bitte den Glossar-Eintrag für Präregistrierung auf Englisch verlinken?", "english"),
    ("Kannst du mir auf Englisch den Glossareintrag zu Präregistrierung schicken?", "english"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Bitte antworte auf Englisch.", "german"),
    ("Ich unterrichte auf Englisch. Wo ist der Glossar-Eintrag zu Präregistrierung?", "german"),
    ("Wo ist der Glossar-Eintrag zu Präregistrierung? Gibt es dazu englische Studien?", "german"),
    ("Wo ist die englische Seite zu Präregistrierung im FORRT-Glossar?", "english"),
    ("Findet man Präregistrierung im FORRT-Glossar?", "german"),
    ("Wie definiert das FORRT-Glossar Präregistrierung?", "german"),
    ("Schlag bitte Präregistrierung im FORRT-Glossar nach.", "german"),
    ("Wie wird Präregistrierung im FORRT-Glossar definiert?", "german"),
    ("Wo ist der Glossar-Eintrag für Präregistrierung auf Englisch?", "english"),
    ("Wo ist der FORRT Glossary Eintrag für Präregistrierung?", "german"),
    ("Wo finde ich auf Englisch den FORRT-Glossareintrag für Präregistrierung?", "english"),
    ("Wo ist der spanische FORRT-Glossareintrag für Präregistrierung?", "spanish"),
    ("أين مدخل التسجيل المسبق في النسخة الإنجليزية من مسرد FORRT؟", "english"),
    ("أين مدخل التسجيل المسبق في المسرد الألماني لـ FORRT؟", "german"),
    ("Къде е записът за Предварителна регистрация в английския речник на FORRT?", "english"),
    ("FORRT术语表中的“预注册”条目在哪里？请提供德语版。", "german"),
    ("Where is the entry for preregistration in German from the FORRT glossary?", "german"),
    ("Where is the German glossary entry for preregistration? What do studies in Arabic or Chinese say?", "german"),
    ("FORRT术语表中的预注册英文版在哪里？", "english"),
    ("请问FORRT术语表里有“预注册”吗？", "chinese"),
    ("Where is the FORRT glossary definition of preregistration? In French please.", "french"),
    ("Link to Preregistration in the German glossary, please.", "german"),
    ("Gibt es zu „Präregistrierung“ einen Eintrag im FORRT-Glossar?", "german"),
    ("What does research say about open data? أين مدخل التسجيل المسبق في مسرد FORRT؟", "arabic"),
    ("Where can I find the glossary entry for Ön-kayıt? In Bulgarian, please.", "bulgarian"),
    ("FORRT sözlüğünde Ön-kayıt maddesi nerede? İngilizce lütfen.", "english"),
    ("Къде е записът за Preregistration в речника на FORRT? На турски, моля.", "turkish"),
    ("What does the glossary say about Präregistrierung in Chinese?", "chinese"),
    ("Can you send the glossary entry on Präregistrierung from the English edition?", "english"),
])
def test_foreign_title_and_explicit_edition_are_independent(tmp_path, question, language):
    pages = chat(tmp_path, "both").forrt_pages
    titles = {"english": "Preregistration", "german": "Präregistrierung", "chinese": "预注册",
              "arabic": "التَّسجيل المسبق", "turkish": "Ön-kayıt", "bulgarian": "Предварителна регистрация"}
    urls = {lang: add_entry(pages.content, title, "Preregistration", lang, "registration")
            for lang, title in titles.items()}
    for selected in (pages._prepare_pages(question)[2], pages.extra_sources(question, None)):
        assert [p["url"] for p in selected] == [urls.get(language, urls["english"])]
        assert ("fallback" in selected[0]["title"]) == (language not in urls)


@pytest.mark.parametrize("target", [
    "publication bias indicators", "regional citation bias", "theory of citation bias", "citation bias and publication bias",
    "publication bias in children", "publication bias in German or Chinese", "model", "APC",
])
def test_unmatched_longer_names_and_ambiguous_requests_abstain(tmp_path, target):
    pages = chat(tmp_path, "both").forrt_pages
    for i, title in enumerate(["Model (computational)", "Model (statistical)", "Article Processing Charge (APC)",
                               "Another Plausible Concept (APC)"]):
        add_entry(pages.content, title, title, "english", str(i))
    question = f"Where is the glossary entry for {target}?"
    assert [p["url"] for p in pages._prepare_pages(question)[2]] == [INDEX]
    assert [p["url"] for p in pages.extra_sources(question, None)] == [INDEX]


def test_having_another_edition_keeps_the_implicit_question_language(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    german = add_entry(pages.content, "Publikationsbias", TERM, "german", "publikationsbias")
    question = "Wo ist der FORRT-Glossareintrag zu publication bias?"
    for typed in ("Also, I have the Chinese one.", "I also have the Chinese one."):
        assert pages._prepare_pages(question, language_text=typed)[2][0]["url"] == german
        assert pages.extra_sources(question, None, language_text=typed)[0]["url"] == german


def test_abbreviation_and_full_title_beat_a_shorter_neighbour(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    for title in ["Open Science", "Open Science Framework (OSF)", "FORRT"]:
        add_entry(pages.content, title, title, "english", title.split()[-1].strip("()"))
    for term in ("OSF", "Open Science Framework", "Open Science Framework (OSF)"):
        assert pages.extra_sources(f"Is {term} in the German glossary?", None)[0]["url"].endswith("/OSF/")
    assert pages.extra_sources("Where is the FORRT glossary entry?", None)[0]["url"] == INDEX
    assert pages.extra_sources("Where is the glossary entry for FORRT?", None)[0]["url"].endswith("/FORRT/")


@pytest.mark.parametrize("separate", [False, True])
def test_mixed_miss_does_not_reintroduce_a_partial_match_from_the_library(tmp_path, separate):
    q = chat(tmp_path, "both")
    q.config["EVIDENCE_ROUTING"] = separate
    paper = TextNode(text="Research.", metadata={"title": "Paper", "link_to_resource": "https://x"})
    neighbour = q.forrt_pages.content.nodes[1]
    q.document_retriever.retrieve_and_rerank = lambda *a: ([neighbour, paper], [])
    record = {}
    query = "What does research say about psychology? Where is the glossary entry for citation bias indicators?"
    list(q.get_response(query, "chat", evidence=record))
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == ["https://x", INDEX]


def test_collection_question_keeps_library_evidence_for_other_terms(tmp_path):
    q = chat(tmp_path, "both")
    entry = q.forrt_pages.content.nodes[1]
    q.document_retriever.retrieve_and_rerank = lambda *a: ([entry], [])
    record = {}
    query = "Does FORRT have a glossary of open science terms? What is citation bias?"
    list(q.get_response(query, "chat", evidence=record))
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == [OTHER, INDEX]


@pytest.mark.parametrize("separate", [False, True])
def test_direct_entry_keeps_independently_requested_definition(tmp_path, separate):
    q = chat(tmp_path, "both")
    q.config["EVIDENCE_ROUTING"] = separate
    _, citation, publication = q.forrt_pages.content.nodes
    paper = TextNode(text="Research.", metadata={"title": "Paper", "link_to_resource": "https://x"})
    # With evidence routing, the exact definition is available even if vector search missed it.
    hits = [publication, paper] if separate else [citation, publication, paper]
    q.document_retriever.retrieve_and_rerank = lambda *a: (hits, [])
    record = {}
    query = f"What is citation bias? What does research say about {TERM}? Where is the Chinese glossary entry for publication bias?"
    list(q.get_response(query, "chat", evidence=record))
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == [OTHER, "https://x", ZH]


@pytest.mark.parametrize("question", ["Glossary 中的发表偏倚条目在哪里？", "FORRT Glossary 中的发表偏倚条目在哪里？"])
def test_english_marker_at_start_of_chinese_question(tmp_path, question):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(question)[2][0]["url"] == ZH
    assert pages.extra_sources(question, None)[0]["url"] == ZH


def test_audit_samples_only_available_titles():
    from eval.glossary_lookup import cases

    editions = {"english": EN, "german": INDEX + "german/bias/", "turkish": INDEX + "turkish/bias/"}
    titles = {(TERM, lang): TERM for lang in editions}
    checks = list(cases(titles, {TERM: editions}))
    assert checks and all("术语表" not in q for _, q, _, _ in checks)


@pytest.mark.parametrize("query", [
    "Kannst du mir den Glossareintrag zu publication bias auf Deutsch oder Englisch schicken?",
    "Wo finde ich regionale publication bias im FORRT-Glossar?",
    "Kann ich automatisierte publication bias im FORRT-Glossar finden?",
    "Schlag bitte regionale citation bias im FORRT-Glossar nach.",
    "Kannst du bitte klinische citation bias im FORRT-Glossar suchen?",
    "Find, please, regional publication bias in the FORRT glossary.",
    "Could you explain measuring publication bias in the FORRT glossary?",
    "Please check mitigating citation bias in the FORRT glossary.",
    "I want to understand testing publication bias in the FORRT glossary.",
    "Does the FORRT glossary have a German or Chinese page for publication bias?",
    "Where is the German or Chinese definition of publication bias in the FORRT glossary?",
    "In German or Chinese: where is the FORRT glossary entry for publication bias?",
    "Ist die Theorie zu publication bias im FORRT-Glossar aufgeführt?",
    "Steht im Glossar etwas über Tests für citation bias?",
    "Enthält das Glossar ein Kapitel über publication bias?",
    "Could you look up regional publication bias in the FORRT glossary?",
    "Does the glossary discuss automated citation bias?",
    "Is the measurement of citation bias described in the glossary?",
    "Where is the glossary page for publication bias and related methods?",
    "Does the FORRT glossary have a checklist for citation bias?",
    "Where is the statistical test for publication bias in the FORRT glossary?",
    "Does the FORRT glossary include tools for publication bias?",
    "Where is the FORRT glossary link for tools on publication bias?",
    "Is the theory of the publication bias in the FORRT glossary?",
    "Is publication bias in children in the FORRT glossary?",
    "Where is the theory of citation bias entry in the FORRT glossary?",
    "Does the FORRT glossary include cultural patterns of publication bias?",
    "Where is the glossary entry in German or in Chinese for publication bias?",
    "Where is the glossary entry for publication bias? In German or Chinese.",
    "Does FORRT have a glossary; also tell me about publication bias.",
])
def test_unsupported_modifiers_and_multiple_editions_do_not_select_a_page(tmp_path, query):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(query)[2][0]["url"] == INDEX
    assert pages.extra_sources(query, None)[0]["url"] == INDEX


@pytest.mark.parametrize("query,expected", [
    ("I need a permalink to the FORRT Glossary definition of Preregistration. In Chinese, please.", "chinese"),
    ("How can I access the Preregistration definition in the FORRT glossary?", "english"),
    ("What is the entry for Preregistration in the FORRT glossary?", "english"),
    ("What is the page for Preregistration in the FORRT glossary?", "english"),
    ("Was ist der FORRT-Glossareintrag für Präregistrierung?", "german"),
    ("什么是FORRT术语表中的预注册条目？", "chinese"),
    ("ما هو مدخل التسجيل المسبق في مسرد FORRT؟", "arabic"),
    ("What is the FORRT glossary entry for Preregistration?", "english"),
    ("What is the FORRT glossary page for Preregistration?", "english"),
    ("What is the FORRT glossary term for Preregistration?", "english"),
    ("Was ist der FORRT-Glossarbegriff zu Präregistrierung?", "german"),
    ("What is Preregistration in the FORRT glossary? I need the Chinese version of Preregistration.", "chinese"),
    ("What is Preregistration in the FORRT glossary? I need the Chinese glossary entry.", "chinese"),
    ("Was ist die FORRT-Glossarseite zu Präregistrierung?", "german"),
    ("Was ist die FORRT-Glossar-Seite zu Präregistrierung?", "german"),
    ("什么是FORRT术语表中预注册的链接？", "chinese"),
    ("Kannst du mir sagen, wo die FORRT-Glossar-Definition von Präregistrierung ist?", "german"),
    ("ما هو رابط تعريف التسجيل المسبق في مسرد FORRT؟", "arabic"),
    ("Can you give me the FORRT glossary definition of Preregistration in German?", "german"),
    ("What is the URL for the Preregistration definition in the FORRT glossary?", "english"),
])
def test_explicit_navigation_keeps_the_website_route_with_evidence_routing(tmp_path, query, expected):
    q = chat(tmp_path, "forrt")
    q.config["EVIDENCE_ROUTING"] = True
    q.forrt_pages.client_manager.create_chat_completion = lambda **kw: completion(content="See the entry [1].")
    content = q.forrt_pages.content
    urls = {lang: add_entry(content, title, "Preregistration", lang, "registration")
            for lang, title in [("english", "Preregistration"), ("german", "Präregistrierung"), ("chinese", "预注册"), ("arabic", "التسجيل المسبق")]}
    q.document_retriever.glossary_terms = glossary_entries(dict(enumerate(content.nodes)))
    record = {}
    list(q.get_response(query, "chat", evidence=record))
    assert record["route"] == "forrt"
    assert record["forrt"]["trace"]["selected"] == [urls[expected]]


@pytest.mark.parametrize("query", [
    "What is open access in the FORRT glossary?",
    "What is data entry in the FORRT glossary?",
    "What is open access in the FORRT glossary? We tested the Chinese version in a replication study.",
    "What is a title page in the FORRT glossary?",
    "Was bedeutet der Eintrag im FORRT-Glossar?",
    "Was ist eine Seite im FORRT-Glossar?",
])
def test_generic_definitions_are_not_navigation(query):
    assert asks_for_definition(query)


@pytest.mark.parametrize("target,expected", [("citation bias", OTHER), ("quasar sparkle", INDEX)])
@pytest.mark.parametrize("separate", [False, True])
def test_mixed_short_name_keeps_an_independent_definition(tmp_path, target, expected, separate):
    q = chat(tmp_path, "both")
    q.config["EVIDENCE_ROUTING"] = separate
    publication = q.forrt_pages.content.nodes[-1]
    paper = TextNode(text="Research.", metadata={"title": "Paper", "link_to_resource": "https://x"})
    q.document_retriever.retrieve_and_rerank = lambda *a: ([publication, paper], [])
    record = {}
    query = f"What is publication bias, and where is the FORRT glossary entry for {target}?"
    list(q.get_response(query, "chat", evidence=record))
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == [EN, "https://x", expected]


@pytest.mark.parametrize("query,expected", [
    ("Can the FORRT glossary be open access?", INDEX),
    ("Will the FORRT glossary remain open access?", INDEX),
    ("Can you tell me if the FORRT glossary is open access?", INDEX),
    ("FORRT术语表的DOI是什么？", INDEX),
    ("How is contribution to the FORRT glossary credited?", INDEX),
    ("Is the FORRT glossary open access?", INDEX),
    ("What is the FORRT glossary DOI?", INDEX),
    ("Where is the glossary of methods for open science?", INDEX),
    ("Where is the open science glossary definition of quasar sparkle?", INDEX),
    ("Where is the open science glossary definition of publication bias?", EN),
    ("请问FORRT英语术语表中的发表偏倚条目在哪里？", EN),
    ("请问FORRT术语表中的publication bias中文版在哪里？", ZH),
])
def test_collection_or_adjacent_language_label_on_both_routes(tmp_path, query, expected):
    pages = chat(tmp_path, "both").forrt_pages
    for title in ("Open access", "Open science", "Contribution", "DOI (digital object identifier)"):
        add_entry(pages.content, title, title, "english", title.lower().replace(" ", "_"))
    assert pages._prepare_pages(query)[2][0]["url"] == expected
    assert pages.extra_sources(query, None)[0]["url"] == expected


@pytest.mark.parametrize("rewrite", [DIRECT, "Where is the Chinese glossary entry for publication bias?"])
@pytest.mark.parametrize("typed", [
    "In German or Chinese?", "In German, or Chinese?", "German/Chinese?", "德语还是中文？", "德语或者中文？", "Almanca veya Çince?",
])
def test_ambiguous_followup_does_not_inherit_an_edition(tmp_path, rewrite, typed):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages.extra_sources(f"{rewrite} {typed}", None)[0]["url"] == INDEX
    assert pages._prepare_pages(rewrite, language_text=typed)[2][0]["url"] == INDEX
    assert pages.extra_sources(rewrite, None, language_text=typed)[0]["url"] == INDEX


def test_research_mentions_share_alias_and_collision_rules(tmp_path):
    content = chat(tmp_path, "both").forrt_pages.content
    for i, title in enumerate(("Open Science Framework (OSF)", "Model (statistical)", "Model (computational)")):
        add_entry(content, title, title, "english", str(i))
    aliases, _ = content.glossary_pages
    assert research_concepts("What is OSF? Where is the glossary entry for citation bias?", aliases) == {
        "open science framework (osf)"}
    assert research_concepts("What is a model? Where is the glossary entry for citation bias?", aliases) == set()


@pytest.mark.parametrize("route", ["forrt", "both"])
@pytest.mark.parametrize("prior,typed,expected", [
    ("Chinese", "In English instead?", EN),
    ("Chinese", "I need the English glossary entry.", EN),
    ("Chinese", "I already have the English glossary link.", ZH),
    ("English", "I do not want the Chinese glossary entry.", EN),
    ("Chinese", "Ich brauche den englischen Glossareintrag nicht.", ZH),
    ("English", "I already have the Chinese glossary page. Please send the English version.", EN),
    ("English", "I already have the English glossary link. Please send the Chinese version.", ZH),
    ("English", "I have the English version and please send the Chinese one.", ZH),
    ("English", "I already have it. Please send the Chinese version.", ZH),
    ("Chinese", "Please send the glossary entry in English.", EN),
    ("Chinese", "Ich brauche den Glossareintrag auf Englisch.", EN),
    ("Chinese", "Wo finde ich den Glossareintrag auf Englisch?", EN),
    ("English", "Where is the glossary entry in Chinese?", ZH),
    ("English", "I prefer the Chinese glossary entry because I teach in German.", ZH),
    ("English", "Please send the Chinese glossary entry; I also teach in German.", ZH),
    ("Chinese", "Do you have the version in English or German of the survey?", ZH),
    ("Chinese", "Is there a link in English or German to the questionnaire?", ZH),
    ("Chinese", "The entry in English or German was helpful.", ZH),
    ("Chinese", "The paper compared the German version and the entry in English.", ZH),
    ("English", "Please send the Chinese version and answer in German.", ZH),
    ("English", "Please send the Chinese link but write your response in German.", ZH),
    ("English", "Please reply in German, but send the Chinese glossary entry.", ZH),
    ("English", "The paper is in French, could you send the Chinese version?", ZH),
    ("English", "I already have the English version, can you send the Chinese version?", ZH),
    ("English", "The French paper was useful, so please send the Chinese version.", ZH),
    ("English", "Please send the Chinese version; I'm teaching a class in German.", ZH),
    ("English", "Please send the Chinese version, and can you explain the German term?", ZH),
    ("Chinese", "I need the English version and I also need the German version of the paper.", ZH),
    ("Chinese", "I need the English version and I also need the German questionnaire.", ZH),
    ("Chinese", "I need the English version and I also need the survey in German.", ZH),
    ("Chinese", "I need the English version and the survey scale in German.", ZH),
    ("Chinese", "I need the English version and the German replication paper.", ZH),
    ("Chinese", "I need the English glossary entry and I also need the German one.", INDEX),
    ("Chinese", "I also need it in English.", EN),
    ("Chinese", "I also have the English one.", ZH),
    ("Chinese", "I now have the English one.", ZH),
    ("Chinese", "I routinely use the English version.", ZH),
    ("Chinese", "I still need the English one, and can you keep this brief?", EN),
    ("Chinese", "I really want the English version. Please answer in German.", EN),
    ("Chinese", "I need the English version and I also use the German one.", EN),
    ("English", "I already have the English version; can you help me, and please send the Chinese one?", ZH),
    ("Chinese", "The authors read English, but prefer the German version.", ZH),
    ("Chinese", "The students read the English paper and need the German version.", ZH),
    ("Chinese", "The study was old and is comparing the German version.", ZH),
    ("Chinese", "I need the English version, and the German study was helpful.", EN),
    ("Chinese", "I already have the Chinese version; is the English version available?", EN),
    ("Chinese", "Die chinesische Version habe ich schon, aber möchte die englische Version.", EN),
    ("Chinese", "I read the paper, which is about the German version.", ZH),
    ("Chinese", "I need the English glossary entry and I also need the German questionnaire.", EN),
    ("Chinese", "I need the German version of the paper and I also need the English one.", ZH),
    ("Chinese", "I need the English glossary entry and I also need the German version of the paper.", EN),
    ("Chinese", "I need the German version of the paper and I also need the English glossary entry.", EN),
    ("Chinese", "The study discussed the German paper and the glossary page in English.", ZH),
    ("Chinese", "Please send the Chinese version of the survey and the English one.", ZH),
    ("Chinese", "Please send the English link and the German link to the questionnaire.", ZH),
    ("Chinese", "Please send the English glossary entry; I also need the German version.", INDEX),
    ("Chinese", "Please send the English glossary entry or the glossary entry in German.", INDEX),
    ("English", "The Chinese glossary page please.", ZH),
    ("English", "中文，请？", ZH),
    ("English", "中文，请给我！", ZH),
    ("English", "بالصينية من فضلك؟", ZH),
])
def test_history_edition_override_is_authoritative(tmp_path, route, prior, typed, expected):
    q = chat(tmp_path, route)
    q.config["CONTEXT_METHOD"] = "history"
    previous = f"Where is the {prior} FORRT glossary entry for publication bias?"
    q.chat_manager.get_history = lambda _: [{"role": "user", "content": previous}]
    q.forrt_pages.client_manager.create_chat_completion = lambda **kw: completion(content="See the entry [1].")
    turn = {}
    list(q.get_response(typed, "chat", evidence=turn))
    selected = (turn["forrt"]["trace"]["selected"] if route == "forrt" else
                [n.metadata["link_to_resource"] for n in turn["page_sources"]])
    assert selected == [expected]


@pytest.mark.parametrize("separate", [False, True])
def test_mixed_without_content_store_filters_unrequested_library_entries(tmp_path, separate):
    q = chat(tmp_path, "both")
    q.config["EVIDENCE_ROUTING"] = separate
    chinese, citation, _ = q.forrt_pages.content.nodes
    q.forrt_pages.content = None
    paper = TextNode(text="Research.", metadata={"title": "Paper", "link_to_resource": "https://x"})
    q.document_retriever.retrieve_and_rerank = lambda *a: ([chinese, citation, paper], [])
    record = {}
    query = "What is citation bias, and where is the English glossary entry for publication bias?"
    list(q.get_response(query, "chat", evidence=record))
    assert [n.metadata["link_to_resource"] for n in record["nodes"]] == [OTHER, "https://x", INDEX]


@pytest.mark.parametrize("unit", [" for my class", " in the b", " (a", " for a-a", " also", " please"])
def test_long_repetitive_messages_stay_fast(unit):
    glossary.edition_pattern()
    # Processor time, so that other jobs on the machine don't count.
    start = time.process_time()
    glossary.edition_request("The Chinese version" + unit * (2000 // len(unit)) + " cites a paper")
    assert time.process_time() - start < 2


@pytest.mark.parametrize("comment", [
    "The glossary was updated last month.",
    "The Chinese version in the glossary has a typo.",
    "Why does the Chinese glossary page use a different term?",
    "She shared the Chinese glossary link in the Slack channel.",
    "Der chinesische Glossareintrag scheint weniger Quellen zu haben.",
    "Das Glossar enthält Tippfehler.",
    "Where is it in the glossary?",
])
def test_a_comment_about_the_glossary_keeps_the_lookup(tmp_path, comment):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(f"{DIRECT} {comment}")[2][0]["url"] == EN
    assert pages.extra_sources(f"{DIRECT} {comment}", None)[0]["url"] == EN


@pytest.mark.parametrize("question", [
    "Where is the glossary entry for quasar sparkle?",
    "The Chinese glossary entry for quasar sparkle please.",
    "Where is quasar sparkle in the FORRT glossary?",
    "How is quasar sparkle defined in the glossary?",
    "Can I find quasar sparkle in the glossary?",
    "Is there a quasar sparkle entry in the glossary?",
    "The glossary explains quasar sparkle?",
    "Why does the glossary define quasar sparkle?",
    "Why doesn't the glossary include quasar sparkle?",
    "Warum ist quasar sparkle nicht im Glossar?",
    "My advisor needs the quasar sparkle glossary entry.",
    "Define quasar sparkle according to the FORRT glossary.",
    "Where is the Chinese glossary page explaining quasar sparkle?",
    "Gibt es keinen Eintrag zu quasar sparkle im Glossar?",
    "Steht quasar sparkle nicht im Glossar?",
    "Wait, isn't quasar sparkle in the glossary?",
    "I didn't see quasar sparkle in the glossary.",
    "There is no glossary entry for quasar sparkle.",
    "I searched for quasar sparkle in the glossary.",
    "Is quasar sparkle on the glossary page?",
    "Can I find quasar sparkle within the glossary?",
    "Why does the Chinese glossary omit quasar sparkle?",
    "The glossary has an entry for quasar sparkle.",
    "The glossary explains quasar sparkle.",
    "Quasar sparkle is not in the glossary.",
    "Ich kann quasar sparkle im Glossar nicht finden.",
    "Is quasar sparkle in the glossary?",
    "Does the Chinese glossary page cover quasar sparkle?",
    "I wonder how the glossary defines quasar sparkle.",
])
def test_an_absent_term_does_not_inherit_an_earlier_lookup(tmp_path, question):
    pages = chat(tmp_path, "both").forrt_pages
    for turn in (None, question):
        assert pages._prepare_pages(f"{DIRECT} {question}", language_text=turn)[2][0]["url"] == INDEX
        assert pages.extra_sources(f"{DIRECT} {question}", None, language_text=turn)[0]["url"] == INDEX


@pytest.mark.parametrize("question,expected", [
    ("The study is old, but need the glossary entry for publication bias.", EN),
    ("The paper is old, but need the glossary entry for quasar sparkle.", INDEX),
    ("The study is old, but need the Chinese glossary entry for publication bias.", ZH),
    ("The study is old, but need the Chinese or German glossary entry for publication bias.", INDEX),
    ("The authors cited it, but prefer the FORRT glossary.", INDEX),
])
def test_a_request_after_a_remark_about_a_paper(tmp_path, question, expected):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(question)[2][0]["url"] == expected
    assert pages.extra_sources(question, None)[0]["url"] == expected


@pytest.mark.parametrize("question", [
    "Is there a citation bias entry in the glossary?",
    "Look up citation bias in the glossary.",
    "Define citation bias according to the FORRT glossary.",
])
def test_another_term_replaces_an_earlier_lookup(tmp_path, question):
    pages = chat(tmp_path, "both").forrt_pages
    for query, turn in [(question, None), (f"{DIRECT} {question}", None), (f"{DIRECT} {question}", question)]:
        assert pages._prepare_pages(query, language_text=turn)[2][0]["url"] == OTHER
        assert pages.extra_sources(query, None, language_text=turn)[0]["url"] == OTHER


@pytest.mark.parametrize("typed,expected", [
    ("What about citation bias?", OTHER),
    ("Now show me citation bias.", OTHER),
    ("Please pull up the citation bias entry.", OTHER),
    ("Zeig mir bitte den Eintrag zu citation bias.", OTHER),
    ("What about quasar sparkle?", INDEX),
    ("I'd like to read the Chinese entry for quasar sparkle.", INDEX),
    ("Can you look up quasar sparkle for me?", INDEX),
    ("Give me the definition of citation bias next.", OTHER),
    ("Wie wäre es mit quasar sparkle?", INDEX),
    ("What about the Chinese version?", ZH),
    ("What about Chinese?", ZH),
    ("What about the Chinese one?", ZH),
    ("What about German or Chinese studies?", EN),
    ("What about the research?", EN),
    ("What about recent studies?", EN),
    ("Was ist mit neueren Studien?", EN),
    ("What about language?", INDEX),
    ("Where is language in the glossary?", INDEX),
    ("What about grey literature?", INDEX),
    ("What about replication studies?", INDEX),
    ("What about a brief summary?", EN),
    ("What about teaching it in Chinese?", EN),
    ("What does research say about citation bias?", EN),
    ("My paper is on citation bias.", EN),
    ("Can you explain it?", EN),
])
@pytest.mark.parametrize("route", ["forrt", "both"])
def test_history_follow_up_can_name_another_term(tmp_path, route, typed, expected):
    """CONTEXT_METHOD=history joins the turns without rewriting the follow-up."""
    q = chat(tmp_path, route)
    q.config["CONTEXT_METHOD"] = "history"
    q.chat_manager.get_history = lambda _: [{"role": "user", "content": DIRECT}]
    seen = []
    prefer = q.forrt_pages._prefer_glossary_entry
    q.forrt_pages._prefer_glossary_entry = lambda *a, **kw: seen.append(prefer(*a, **kw)) or seen[-1]
    list(q.get_response(typed, "chat"))
    assert seen[0][0]["url"] == expected


def test_definition_of_an_edition_according_to_the_glossary(tmp_path):
    pages = chat(tmp_path, "both").forrt_pages
    question = "Define publication bias in Chinese according to the FORRT glossary."
    assert pages._prepare_pages(question)[2][0]["url"] == ZH
    assert pages.extra_sources(question, None)[0]["url"] == ZH


@pytest.mark.parametrize("previous,typed", [
    ("Where is the Chinese FORRT Glossary entry for publication bias?", "What about citation bias?"),
    (DIRECT, "What about citation bias in Chinese?"),
])
@pytest.mark.parametrize("route", ["forrt", "both"])
def test_history_follow_up_keeps_the_requested_edition(tmp_path, route, previous, typed):
    q = chat(tmp_path, route)
    q.config["CONTEXT_METHOD"] = "history"
    q.chat_manager.get_history = lambda _: [{"role": "user", "content": previous}]
    q.forrt_pages.client_manager.create_chat_completion = lambda **kw: completion(content="See the entry [1].")
    name = "_prepare_pages" if route == "forrt" else "extra_sources"
    original, seen = getattr(q.forrt_pages, name), []
    setattr(q.forrt_pages, name, lambda *a, **kw: seen.append(original(*a, **kw)) or seen[-1])
    turn = {}
    list(q.get_response(typed, "chat", evidence=turn))
    selected = (turn["forrt"]["trace"]["selected"] if route == "forrt" else
                [n.metadata["link_to_resource"] for n in turn["page_sources"]])
    assert selected == [OTHER]
    page = (seen[0][2] if route == "forrt" else seen[0])[0]
    assert "fallback, no indexed Chinese entry" in page["title"]


@pytest.mark.parametrize("question,expected", [
    ("Definiere publication bias auf Chinesisch laut dem FORRT-Glossar.", ZH),
    ("Schau bitte im FORRT-Glossar nach citation bias.", OTHER),
    ("Schlag bitte im FORRT-Glossar nach citation bias nach.", OTHER),
    ("Schlag citation bias im FORRT-Glossar nach.", OTHER),
    ("Bitte schlag im FORRT-Glossar nach publication bias auf Chinesisch nach.", ZH),
    ("Schlag bitte quasar sparkle im FORRT-Glossar nach.", INDEX),
])
def test_german_lookup_wordings(tmp_path, question, expected):
    pages = chat(tmp_path, "both").forrt_pages
    assert pages._prepare_pages(question)[2][0]["url"] == expected
    assert pages.extra_sources(question, None)[0]["url"] == expected


@pytest.mark.parametrize("typed,expected", [
    ("Please change the language to Chinese.", ZH),
    ("Could you switch the language to Chinese?", ZH),
    ("Ändere die Sprache bitte auf Chinesisch.", ZH),
    ("Darf ich das auch auf Chinesisch haben?", ZH),
    ("Ich würde das gern auf Chinesisch nachlesen.", ZH),
    ("Lässt sich das auch auf Chinesisch abrufen?", ZH),
    ("Lass mich bitte die chinesische Ausgabe sehen.", ZH),
    ("Verwende hier bitte die chinesische Version.", ZH),
    ("We set the language to Chinese in our survey.", EN),
    ("My students changed the language to Chinese last year.", EN),
    ("Die Sprache der Studie ist Chinesisch.", EN),
    ("Ändere die Sprache nicht auf Chinesisch.", EN),
    ("Kannst du die Sprache auf Chinesisch ändern?", ZH),
    ("Stellen Sie bitte die Sprache auf Chinesisch um.", ZH),
    ("Überspring hier bitte die chinesische Version.", EN),
    ("Lass hier bitte die chinesische Version weg.", EN),
    ("Aber jetzt bitte: die chinesische Version ist ungenau.", EN),
    ("Änderungen an der chinesischen Version wurden vorgenommen.", EN),
    ("Ändert sich die chinesische Version regelmäßig?", EN),
    ("Gibt es andere auf Chinesisch?", EN),
    ("Is it set in Chinese?", EN),
    ("Is the language of the study Chinese?", EN),
    ("Return rates for the Chinese version were high.", EN),
    ("Die chinesische Version lässt sich online abrufen.", EN),
    ("Hier darf ich das auf Chinesisch lesen.", EN),
    ("I want to change the language to Chinese.", ZH),
    ("Lass mich raten: die chinesische Version ist veraltet.", EN),
    ("Use of the Chinese version is rare.", EN),
    ("Die chinesische Version könnte man ändern.", EN),
])
def test_changing_the_language(tmp_path, typed, expected):
    pages = chat(tmp_path, "both").forrt_pages
    for question, text in ((DIRECT, typed), (f"{DIRECT} {typed}", None)):
        assert pages._prepare_pages(question, language_text=text)[2][0]["url"] == expected
        assert pages.extra_sources(question, None, language_text=text)[0]["url"] == expected
