"""Parse a single website lookup separately from free-text definition retrieval."""

import re
import unicodedata
from functools import cache


# Name the glossary in each language. The marker also helps on short queries
# where a foreign title accounts for most of the text.
GLOSSARY = re.compile(
    r"(?P<english>(?<![^\W\u4e00-\u9fff])glossary(?![^\W\u4e00-\u9fff]))|(?P<german>\bglossar(?:eintrag)?\b)|(?P<chinese>术语表|詞彙表)|"
    r"(?P<turkish>\bsözlü[kğ]\w*\b)|(?P<arabic>\b(?:ال)?مسرد\b)|(?P<bulgarian>\bречник(?:а|ът)?\b)",
    re.I,
)


def normalize(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", text))


GLOSSARY_LANGUAGES = {
    "en": "english",
    "de": "german",
    "tr": "turkish",
    "zh": "chinese",
    "ar": "arabic",
    "bg": "bulgarian",
}
PUNCTUATION = r"[\s,，،.)）!?؟。！？]*"
EDITION_SEPARATOR = re.compile(
    r"\s*(?:[,，،/、]\s*)?(?:\b(?:or|and|oder|und|ve|veya|или|أو)\b|或者|还是|或|和)?\s*(?:(?:in|auf|на)\s*)?",
    re.I,
)
COURTESY = r"please|instead|bitte|lütfen|моля|من فضلك|olarak|请给我|请用|请"


@cache
def edition_pattern():
    """Localised names for available and missing editions, plus adjectival forms."""
    from babel import Locale
    from lingua import Language

    names = {"汉语": "chinese", "漢語": "chinese", "华语": "chinese"}
    languages = {code: Locale.parse(code).languages for code in GLOSSARY_LANGUAGES}
    for lang in Language.all():
        edition = lang.name.lower()
        names[edition] = edition
        for code, labels in languages.items():
            label = labels.get(lang.iso_code_639_1.name.lower())
            if not label:
                continue
            label = label.lower().replace("\u0307", "")
            names[label] = edition
            if code == "de" and label.endswith("sch"):
                for suffix in ("e", "en", "er", "es", "em"):
                    names[label + suffix] = edition
            if code == "bg" and label.endswith("ски"):
                for suffix in ("ия", "ият", "а", "ата", "о", "ото"):
                    names[label[:-1] + suffix] = edition
            if code == "ar" and label.endswith("ية"):
                names[label[:-1]] = edition
            if code == "zh" and label.endswith("语"):
                names[label[:-1] + "文"] = names[label[:-1] + "語"] = edition
    # Keep word boundaries on alphabetic scripts, but allow unspaced Chinese.
    boundary = r"[^\W\u4e00-\u9fff]"
    labels = sorted(names, key=len, reverse=True)
    chinese = "|".join(re.escape(label) for label in labels if re.search(r"[\u4e00-\u9fff]", label))
    words = "|".join(re.escape(label) for label in labels if not re.search(r"[\u4e00-\u9fff]", label))
    return re.compile(rf"(?P<cjk>{chinese})|(?<!{boundary})(?:باللغة\s+|ب)?(?P<label>{words})(?!{boundary})", re.I), names


def split_edition(text):
    """Remove edition modifiers. A language in a subject like 'Chinese studies' is not a modifier."""
    pattern, names = edition_pattern()
    editions = set()
    spans = []
    previous = None
    for match in pattern.finditer(text):
        left, right = text[: match.start()], text[match.end() :]
        prep = re.search(r"(?:\b(?:in|from|auf|на|باللغة)\s+(?:the\s+)?|的|请?用|请给我|请提供)$", left, re.I)
        postpositive = re.search(r"(?:النسخة|(?:ال)?مسرد)(?:\s+FORRT)?\s+$", left, re.I)
        version = re.match(
            r"(?:[- ]language)?(?:\s+(?:version|edition|translation|fassung|sürüm|версия)\b|版本?)", right, re.I
        )
        modifier = re.match(
            r"(?:[- ]language)?[ -]+(?:FORRT[ -]+)?(?:glossary|glossar\w*|entry|eintrag|sözlü\w+|речник\w*)\b|\s*(?:FORRT\s*)?(?:术语表|词条|条目)",
            right,
            re.I,
        )
        end = re.fullmatch(rf"{PUNCTUATION}(?:(?:{COURTESY}){PUNCTUATION})?", right, re.I)
        label = (match["cjk"] or match["label"]).lower().replace("\u0307", "")
        if label not in names:
            continue
        if previous and EDITION_SEPARATOR.fullmatch(text[previous[0] : match.start()]):
            editions.add(previous[1])
            editions.add(names[label])
        previous = match.end(), names[label]
        if not (
            version
            or postpositive
            or modifier
            or (prep and re.match(r"\s+(?:for|on|about|für|zu|from|in|den|der|das)\b", right, re.I))
            or (end and (prep or not left.strip() or match[0].startswith("ب") or right.strip()))
        ):
            continue
        editions.add(names[label])
        # In "X in the German glossary", the preposition belongs to X.
        start = prep.start() if prep and not modifier else match.start()
        if postpositive and "النسخة" in postpositive[0]:
            start = postpositive.start()
        stop = len(text) if end else match.end() + (version.end() if version else 0)
        spans.append((start, stop))
    for start, stop in reversed(spans):
        text = text[:start] + " " + text[stop:]
    return text.strip(), editions


def split_questions(query):
    """Separate research and navigation, keeping commas and semicolons inside titles."""
    return re.split(
        r"[?!؟。！？]|(?<!\b\w\w)\.(?:\s|$)|(?:\b(?:and|und|и|ve)\s+|[,;，；\n]\s*)"
        r"(?=(?:where|what|which|how|can|does|is|show|give|find|tell|also|wo|was|wie|къде|nerede)\b)",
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
            if len(editions) > 1:
                # A separate research question may itself mention several languages.
                rest = edition_pattern()[0].sub("", rest)
                rest = re.sub(r"^\s*(?:in|auf|на)\b", "", rest, flags=re.I)
                if EDITION_SEPARATOR.fullmatch(rest):
                    rest = ""
            if editions and not normalize(rest):
                clause += " in " + " or ".join(sorted(editions))
    return " ".join(clause.split())


# A preposition can introduce a term ("entry for X") or qualify a longer
# unknown name ("tools for X"). Require a lookup cue before the preposition.
LEFT = re.compile(
    r"(?:^(?:for|on|about|to)|\b(?:entry|definition|page|url|meaning|link|permalink|looking|searching|read|say|point me)"
    r" (?:for|on|about|of|to)|\b(?:is|are|does|find|access|defines?|includes?|cover(?:s|ing)?|entry|page|term|link))"
    r"(?: the)?$|\b(?:zu|zum|zur|fur|uber|ist|finde|ich|eintrag|definition von|مدخل|تعريف|عن|за|запис|icin)$|[的中里于有]",
)
RIGHT = re.compile(
    r"^(?:\b(?:please|bitte|ist|lutfen|моля|من فضلك|maddesi|nerede)\b|的?\s*(?:条目|词条|链接|在哪里|在哪|是什么|吗))",
)
MEMBERSHIP = re.compile(
    r"(?:mean according to|(?:(?:entry|definition|(?:einen )?eintrag) )?"
    r"(?:in|im|from|في|в|在))(?: the| der| من)?(?: forrt)?"
)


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
    after = re.sub(r"^\s+of\b.*?(?=\b(?:entry|definition|page|is|are)\b|$)", "", after, flags=re.I)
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
                if re.search(r"\b(?:for|of|on|about|zu|zum|zur|fur|uber|عن|за)\b|中的|关于", after):
                    continue
                if not (MEMBERSHIP.fullmatch(right) or (not right and re.match(r"(?:entry|definition)\b", after))):
                    continue
            elif left in ("is", "are") and not re.search(r"\bwhere in\b", before):
                # "whether the glossary is X" asks about the collection.
                continue
            elif left == "的" and right == "是什么":
                continue
            elif right and not RIGHT.search(right):
                continue
            elif not left and not right and match[0] not in quoted:
                # "Is the glossary open access?" describes the collection. A
                # quoted term or a lookup separator indicates a named request.
                if not re.match(r"\s*[:：–—-]", text[marker.end():]):
                    continue
            # FORRT is also a term. A publisher alongside the marker is not a target.
            if match[0] == "forrt" and not right and (first or not left):
                continue
            candidates.add(match[0])
    return next(iter(candidates)) if len(candidates) == 1 else None
