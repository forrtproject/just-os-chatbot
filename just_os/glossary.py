"""Parse a single website lookup separately from free-text definition retrieval."""

import re
import unicodedata
from functools import cache


# Name the glossary in each language. The marker also helps on short queries
# where a foreign title accounts for most of the text.
GLOSSARY = re.compile(
    r"(?P<english>(?<![^\W\u4e00-\u9fff])glossary(?![^\W\u4e00-\u9fff]))|(?P<german>\bglossar(?:eintrag|seite)?\b)|(?P<chinese>术语表|詞彙表)|"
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
EDITION_JOINER = r"\b(?:or|and|oder|und|ve|veya|или|أو)\b|或者|还是|或|和"
EDITION_SEPARATOR = re.compile(
    rf"\s*(?:[,，،/、]\s*)?(?:{EDITION_JOINER})?\s*(?:(?:in|auf|на)\s*)?",
    re.I,
)
COURTESY = r"please|instead|bitte|lütfen|моля|من فضلك|olarak|请给我|请用|请"


# A German lookup can end with an infinitive after the title or the edition.
GERMAN_ACTIONS = frozenset("""
    zeigen geben schicken senden verlinken finden heraussuchen nennen aufrufen bereitstellen teilen
""".split())

EDITION_NOUN = re.compile(
    r"(?:[- ]language)?(?:\s+(?:version|edition|translation|fassung|ausgabe|übersetzung|sürüm|версия)\b|版本?)", re.I
)
ENTRY_NOUN = re.compile(r"(?:[- ]language)?\s+(?:url|link|permalink|entry|page|eintrag|seite)\b", re.I)

# With no edition noun, require a short request referring back to the entry.
# A separate predicate or object ("teach", "answer", "studies") changes scope.
BARE_REQUEST_WORDS = GERMAN_ACTIONS | frozenset("""
    a an the it that this one its link to for entry page version edition instead please just
    i we me us you d am m can could may would will like need want prefer have get use send give show
    provide share find include looking receive
    der die das den eine einen es ihn sie mir uns du ihr ich wir bitte lieber stattdessen
    hatte gern gerne brauche brauchen mochte mochten bevorzuge wurde wurden kannst konnt konntest
    konnten gib zeig schick sende eintrag seite fassung
""".split())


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


def split_edition(text, *, standalone=False):
    """Remove edition modifiers. A language in a subject like 'Chinese studies' is not a modifier."""
    pattern, names = edition_pattern()
    editions = set()
    spans = []
    previous = None
    for match in pattern.finditer(text):
        left, right = text[: match.start()], text[match.end() :]
        prep = re.search(r"(?:\b(?:in|from|auf|на|باللغة)\s+(?:the\s+)?|的|请?用|请给我|请提供)$", left, re.I)
        postpositive = re.search(r"(?:النسخة|(?:ال)?مسرد)(?:\s+FORRT)?\s+$", left, re.I)
        version = EDITION_NOUN.match(right)
        modifier = re.match(
            r"(?:[- ]language)?[ -]+(?:FORRT[ -]+)?(?:glossary|glossar\w*|entry|page|url|link|permalink|definition|explanation|eintrag|seite|erklärung|sözlü\w+|речник\w*)\b|\s*(?:FORRT\s*)?(?:术语表|词条|条目)",
            right,
            re.I,
        )
        end = re.fullmatch(rf"{PUNCTUATION}(?:(?P<courtesy>{COURTESY}){PUNCTUATION})?", right, re.I)
        label = (match["cjk"] or match["label"]).lower().replace("\u0307", "")
        if label not in names:
            continue
        before_target = prep and re.match(r"\s+(?:for|on|about|für|zu|from|in|den|der|das)\b", right, re.I)
        # A colon can close a leading edition instruction ("In German: ...").
        coordinated = previous and EDITION_SEPARATOR.fullmatch(text[previous[0] : match.start()])
        prefix = re.match(r"\s*[:：]", right) and (prep or not left.strip() or coordinated)
        final_action = (prep or coordinated) and normalize(right) in GERMAN_ACTIONS
        if coordinated and (end or modifier or version or before_target or prefix or final_action):
            editions.add(previous[1])
            editions.add(names[label])
        previous = match.end(), names[label]
        # For a separate sentence, edition_request checks the entire remaining
        # sentence instead. This also captures "I prefer German" without "in".
        if not (
            standalone
            or version
            or postpositive
            or modifier
            or before_target
            or prefix
            or final_action
            or (end and (prep or not left.strip() or match[0].startswith("ب") or end["courtesy"] or left.endswith(("(", "（"))))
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


def refers_to_entry(left, right, link):
    """An edition may belong to another object, before or after the language phrase."""
    # An explicit possessor, e.g. "the paper's" or "does the paper have a ...".
    if re.search(r"(?:['’]s|\b(?:the|this|my|your|our)\s+(?:\w+\s+){1,4}(?:has|have)(?: an?| the)?)\s+$", left, re.I):
        return False
    # "Version of X" identifies the object. "Version for X" can give a
    # purpose, while "link for X" identifies a link target.
    qualifier = r"of|von|des|der|eines|einer"
    if link:
        qualifier += r"|zum|zur|für|to|for"
    complement = re.match(rf"\s+(?:{qualifier})\s+(.+)", right, re.I)
    return not complement or bool(re.match(
        r"(?:(?:the|this|den|dem|diesem|dieses)\s+)?(?:entry|page|term|eintrag\w*|seite|begriff\w*)\b",
        complement[1], re.I,
    ))


def edition_request(text):
    """Resolve explicit edition phrases independently of surrounding verbs and courtesies."""
    for language in edition_pattern()[0].finditer(text):
        right = text[language.end():]
        link = ENTRY_NOUN.match(right)
        noun = link or EDITION_NOUN.match(right)
        if noun:
            if not refers_to_entry(text[:language.start()], right[noun.end():], link):
                return set()
            # Only modifiers and coordinated alternatives count. A language
            # elsewhere in this sentence might describe a class or a study.
            return split_edition(text)[1]

    # Bare names need a stronger check on the surrounding sentence.
    rest, editions = split_edition(text, standalone=True)
    if not editions:
        return set()
    if len(editions) > 1:
        rest = re.sub(rf"\b(?:either|entweder|in|auf|на)\b|{EDITION_JOINER}", "", rest, flags=re.I)
    return editions if BARE_REQUEST_WORDS.issuperset(normalize(rest).split()) else set()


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
            editions = edition_request(parts[j])
            if editions:
                clause += " in " + " or ".join(sorted(editions))
    return " ".join(clause.split())


# Check the grammatical position of the *whole* indexed name. For example,
# "Does the glossary <verb> X?" reserves one word for a verb, so a new verb
# works without admitting "Does the glossary <verb> regional X?".
GLOSSARY_SUBJECT = re.compile(
    r"\b(?:(?:does|do|did|can|could|would|will|should|might|whether|if)(?: the)?|wo im)(?: forrt(?: s)?)?$"
)
GERMAN_SUBJECT = re.compile(
    r"(?:^|\b(?:wie|was|wo) )(?!ist\b|sind\b)\w+ (?:das|dieses)(?: forrt)?$"
)
# A term preceding the collection needs both a subject/object boundary and
# an explicit connection to the collection, e.g. "How is X described in ...".
REQUEST = re.compile(
    r"\b(?:(?:(?:can|could|would|will|should|may) (?:you|i|we) (?:please )?|^(?:please|bitte|ich) |(?:\w+ing|like|want|need) to )"
    r"(?:mind \w+ing|\w+(?: up| me)?)|(?:wie|was|wo) \w+|is|are|was|does|wird|ist|ich|du|man|me|mir|bitte|find|access)(?: the)?$"
)
MEMBERSHIP = re.compile(
    r"(?:(?:mean )?according to|(?:(?:entry|definition|\w+ed|(?:einen )?eintrag) )?"
    r"(?:in|im|from|في|в|在))(?: the| der| من)?(?: forrt(?: s)?)?"
)
# A preposition on its own can also qualify an unknown name ("tools for X").
# Only accept one attached to a lookup cue or directly after the marker.
ENTRY = re.compile(
    r"(?:^(?:for|on|about|to|zu|zum|zur|fur|uber)|"
    r"\b(?:entry|definition|explanation|page|url|meaning|link|permalink|looking|searching|read|say|point me|"
    r"eintrag|seite|erklarung|begriff) (?:for|on|about|of|to|zu|zum|zur|fur|uber|von)|"
    r"^(?:page|entry) \w+ to|\b(?:entry|page|term|link|covering|eintrag))"
    r"(?: the)?$|\b(?:مدخل|تعريف|عن|за|запис|icin)$|[的中里于有]$"
)
ENDING = re.compile(
    r"^(?:\b(?:please|bitte|ist|lutfen|моля|من فضلك|maddesi|nerede)\b|的?\s*(?:条目|词条|链接|在哪里|在哪|是什么|吗))"
    r"|^(?:and|und) \w+ (?:me |mir )?(?:the |its |den |die )?(?:link|url|permalink)$"
)


def name_pattern(names):
    """Longest complete title at each position, including unspaced Chinese titles."""
    boundary = r"[^\W\u4e00-\u9fff]"
    alternatives = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    return re.compile(rf"(?<!{boundary})(?:{alternatives})(?!{boundary})" if names else r"(?!)")


def follows_marker(before, left, right, separated):
    """A noun following the collection can be a property rather than a requested entry."""
    if not left:
        return bool(right or separated or GERMAN_SUBJECT.search(before))
    if left in ("be", "remain", "become"):
        return False
    if left in ("is", "are"):
        return bool(re.search(r"\bwhere in\b", before))
    return bool(GLOSSARY_SUBJECT.search(before) and re.fullmatch(r"\w+(?: the)?", left))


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
    separated = re.match(r"\s*[:：–—-]", after)
    before, after = normalize(before), normalize(after)
    if after in ("for me", "fur mich"):
        after = ""
    candidates = set()
    for part, first in ((after, False), (before, True)):
        for match in pattern.finditer(part):
            left, right = part[: match.start()].strip(), part[match.end() :].strip()
            named = match[0] in quoted or ENTRY.search(left)
            # An explicit target cannot start halfway through a longer name.
            if re.search(r"\b(?:entry|definition|page|eintrag) (?:for|of|on|about|fur|zu) (?!the$).+", left):
                continue
            if first:
                # Preceding words can describe the collection. Require evidence of
                # membership and never use a prefix to fill a missing named target.
                if re.search(r"\b(?:for|of|on|about|zu|zum|zur|fur|uber|عن|за)\b|中的|关于", after):
                    continue
                if left and not named and not REQUEST.search(left):
                    continue
                if not (MEMBERSHIP.fullmatch(right) or (not right and re.match(r"(?:entry|definition)\b", after))):
                    continue
            else:
                if right and not ENDING.search(right) and not (marker["german"] and right in GERMAN_ACTIONS):
                    continue
                if left == "的" and right == "是什么":
                    continue
                if not named and not follows_marker(before, left, right, separated):
                    continue
            # FORRT is also a term. A publisher alongside the marker is not a target.
            if match[0] == "forrt" and not right and (first or not left):
                continue
            candidates.add(match[0])
    return next(iter(candidates)) if len(candidates) == 1 else None
