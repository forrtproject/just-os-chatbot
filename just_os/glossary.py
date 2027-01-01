"""Parse a single website lookup separately from free-text definition retrieval."""

import re
import unicodedata
from functools import cache


# Name the glossary in each language. The marker also helps on short queries
# where a foreign title accounts for most of the text.
GLOSSARY = re.compile(
    r"(?P<english>\bglossary\b)|(?P<german>\bglossar(?:eintrag)?\b)|(?P<chinese>术语表|詞彙表)|"
    r"(?P<turkish>\bsözlü[kğ]\w*\b)|(?P<arabic>\b(?:ال)?مسرد\b)|(?P<bulgarian>\bречник(?:а|ът)?\b)",
    re.I,
)


def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", text))


# Language names, not term translations. Include common adjectival and script
# variants for the six editions. Lingua also supplies unsupported names in English.
LANGUAGES = {
    "english": "Englisch 英语 英文 英語 İngilizce الإنجليزية английски",
    "german": "Deutsch 德语 德文 德語 Almanca الألمانية немски",
    "chinese": "Chinesisch 中文 汉语 漢語 华语 Çince الصينية китайски",
    "turkish": "Türkisch 土耳其语 土耳其文 土耳其語 Türkçe التركية турски",
    "arabic": "Arabisch 阿拉伯语 阿拉伯文 阿拉伯語 Arapça العربية арабски",
    "bulgarian": "Bulgarisch 保加利亚语 保加利亚文 保加利亞語 Bulgarca البلغارية български",
}
COURTESY = r"please|instead|bitte|lütfen|моля|من فضلك|请给我|请用|请"


@cache
def edition_pattern():
    from lingua import Language

    names = {lang.name.lower(): lang.name.lower() for lang in Language.all()}
    for edition, labels in LANGUAGES.items():
        for label in labels.split():
            names[label.lower().replace("\u0307", "")] = edition
            if label.endswith("isch") or label == "Deutsch":
                for ending in ("e", "en", "er", "es", "em"):
                    names[label.lower() + ending] = edition
    # Keep word boundaries on alphabetic scripts, but allow unspaced Chinese.
    boundary = r"[^\W\u4e00-\u9fff]"
    labels = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    return re.compile(rf"(?<!{boundary})(?:باللغة\s+|ب)?(?P<label>{labels})(?!{boundary})", re.I), names


def split_edition(text):
    """Remove edition modifiers. A language in a subject like 'Chinese studies' is not a modifier."""
    pattern, names = edition_pattern()
    editions = set()
    spans = []
    previous = None
    for match in pattern.finditer(text):
        left, right = text[: match.start()], text[match.end() :]
        prep = re.search(r"(?:\b(?:in|from|auf|на|باللغة)\s+(?:the\s+)?|的|请用|请给我)$", left, re.I)
        version = re.match(
            r"(?:[- ]language)?(?:\s+(?:version|edition|translation|fassung|sürüm|версия)\b|版)", right, re.I
        )
        modifier = re.match(
            r"(?:[- ]language)?[ -]+(?:FORRT[ -]+)?(?:glossary|glossar\w*|entry|eintrag|sözlü\w+|речник\w*)\b|术语表|词条|条目",
            right,
            re.I,
        )
        end = re.fullmatch(rf"[\s,،.)）!?؟。！？]*(?:(?:{COURTESY})[\s.!?]*)?", right, re.I)
        label = match["label"].lower().replace("\u0307", "")
        if label not in names:
            continue
        if previous and re.fullmatch(
            r"\s*(?:or|and|oder|und|或|和|ve|или|أو)\s*", text[previous[0] : match.start()], re.I
        ):
            editions.add(previous[1])
            editions.add(names[label])
        previous = match.end(), names[label]
        if not (
            version
            or modifier
            or (prep and re.match(r"\s+(?:for|on|about|für|zu)\b", right, re.I))
            or (end and (prep or not left.strip() or match[0].startswith("ب") or right.strip()))
        ):
            continue
        editions.add(names[label])
        # In "X in the German glossary", the preposition belongs to X.
        start = prep.start() if prep and not modifier else match.start()
        stop = len(text) if end else match.end() + (version.end() if version else 0)
        spans.append((start, stop))
    for start, stop in reversed(spans):
        text = text[:start] + " " + text[stop:]
    return text.strip(), editions


def split_questions(query):
    """Separate research and navigation, keeping commas and semicolons inside titles."""
    return re.split(
        r"[?!؟。！？]|(?<!\b\w\w)\.(?:\s|$)|(?:\band\s+|[,;，；\n]\s*)(?=(?:where|what|which|how|can|does|is|show|give|find)\b)",
        query,
        flags=re.I,
    )


def glossary_clause(query):
    parts = split_questions(query)
    matches = [i for i, part in enumerate(parts) if GLOSSARY.search(part)]
    if not matches:
        return ""
    i = matches[-1]
    clause = parts[i]
    # An adjacent sentence can specify only the edition, in either order.
    for j in (i - 1, i + 1):
        if 0 <= j < len(parts):
            rest, editions = split_edition(parts[j])
            if len(editions) == 1 and not normalize(rest):
                clause += " in " + next(iter(editions))
    return " ".join(clause.split())


def explicit_edition(query):
    _, editions = split_edition(query)
    return next(iter(editions)) if len(editions) == 1 else None


# Check only the boundaries of an indexed span, not a whitelist of whole
# questions. A neighbouring content word may be part of an unknown longer name.
LEFT = re.compile(
    r"\b(?:for|on|about|of|to|the|is|are|does|find|defines?|includes?|cover(?:s|ing)?|"
    r"entry|page|term|link|zu|zum|zur|fur|uber|ist|finde|ich|eintrag|مدخل|تعريف|عن|за|запис|icin)$|[的中里于有]",
)
RIGHT = re.compile(
    r"^(?:\b(?:please|bitte|lutfen|моля|من فضلك|maddesi|nerede)\b|的?(?:条目|词条|在哪里|在哪|是什么|吗))",
)
MEMBERSHIP = re.compile(r"^(?:in|im|entry|definition|mean|eintrag|einen|في|в)\b|^在")


def name_pattern(names):
    """Longest complete title at each position, including unspaced Chinese titles."""
    boundary = r"[^\W\u4e00-\u9fff]"
    alternatives = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    return re.compile(rf"(?<!{boundary})(?:{alternatives})(?!{boundary})" if names else r"(?!)")


def requested_name(clause, pattern):
    """Find one unambiguous indexed name anywhere in the navigation clause."""
    text, editions = split_edition(clause)
    marker = GLOSSARY.search(text)
    if not marker or len(editions) > 1 or GLOSSARY.search(text, marker.end()):
        return None
    before, after = text[: marker.start()], text[marker.end() :]
    # The subject of "glossary of ..." names the collection, not an entry.
    after = re.sub(r"^\s+of\b.*?(?=\b(?:entry|definition|page|is|are|for|on|about)\b|$)", "", after, flags=re.I)
    # Quotation marks provide a name boundary even after unfamiliar verbs.
    quoted = {normalize(t) for t in re.findall(r'["“„«「](.+?)["”»“」]', text)}
    before, after = normalize(before), normalize(after)
    candidates = set()
    for part, first in ((after, False), (before, True)):
        for match in pattern.finditer(part):
            left, right = part[: match.start()].strip(), part[match.end() :].strip()
            if left and match[0] not in quoted and not LEFT.search(left):
                continue
            # An explicit target cannot start halfway through a longer name.
            if re.search(r"\b(?:entry|definition|page|eintrag) (?:for|of|on|about|fur|zu) (?!the$).+", left):
                continue
            if first:
                # Preceding words can describe the collection. Require evidence of
                # membership and never use a prefix to fill a missing named target.
                if re.search(r"\b(?:for|on|about|zu|zum|zur|fur|uber|عن|за)\b|中的|关于", after):
                    continue
                if not (MEMBERSHIP.search(right) or (not right and re.match(r"(?:entry|definition)\b", after))):
                    continue
            elif right and not RIGHT.search(right):
                continue
            # FORRT is also a term. A publisher alongside the marker is not a target.
            if match[0] == "forrt" and not right and (first or not left):
                continue
            candidates.add(match[0])
    return next(iter(candidates)) if len(candidates) == 1 else None
