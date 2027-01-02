"""Parse a single website lookup separately from free-text definition retrieval."""

import re
import unicodedata
from enum import Enum, auto
from functools import cache


# Leave the noun in German compounds for the same checks as hyphenated names.
GERMAN_TERM = r"begriff(?:s|es|e|en)?"
GERMAN_ENTRY = rf"(?:eintr[aä]g(?:s|es|e|en)?|seiten?|{GERMAN_TERM})"
ENTRY_NAME = rf"(?:entry|page|term|{GERMAN_ENTRY})"

# Name the glossary in each language. The marker also helps on short queries
# where a foreign title accounts for most of the text.
GLOSSARY = re.compile(
    r"(?P<english>(?<![^\W\u4e00-\u9fff])glossary(?![^\W\u4e00-\u9fff]))|"
    rf"(?P<german>\bglossar(?={GERMAN_ENTRY}?\b))|(?P<chinese>术语表|詞彙表)|"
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
EDITION_JOINER = r"\b(?:als auch|or|and|oder|und|ve|veya|или|أو)\b|或者|还是|或|和"
EDITION_SEPARATOR = re.compile(
    rf"\s*(?:[,，،/、]\s*)?(?:{EDITION_JOINER})?\s*(?:(?:in|auf|на)\s*)?",
    re.I,
)
COURTESY = r"please|instead|bitte|lütfen|моля|من فضلك|olarak|请给我|请用|请"


# A German lookup can end with an infinitive after the title or the edition.
GERMAN_ACTIONS = frozenset("""
    zeigen geben schicken senden verlinken finden heraussuchen nennen anzeigen öffnen offnen wechseln umstellen umschalten ändern andern aufrufen abrufen nachlesen nachschlagen bereitstellen teilen
""".split())

EDITION_NAME = r"(?:(?:version|edition|translation)s?|(?:version|fassung|übersetzung)(?:en)?|varianten?|ausgaben?|sürüm|версия)"
EDITION_NOUN = re.compile(rf"(?:[- ]language)?(?:\s+{EDITION_NAME}\b|版本?)", re.I)
# In a follow-up, "the German one" can stand for "the German version".
# Require the end of the noun phrase so "one-page summary" stays a separate object.
EDITION_PRONOUN = re.compile(r"\s+ones?(?=\s*(?:$|[,.;:!?])|\s+(?:if|when|unless|that|which|of|for|rather|is|are|exists|would|could|will|can|too|also|as well|instead|please|now|right|next|and|but|or)\b)", re.I)
# "The German term" requests vocabulary. "The German glossary term" and
# "the German version of the term" explicitly refer to the glossary edition.
TERM_NOUN = rf"(?:term|{GERMAN_TERM})"
ENTRY_OBJECT = rf"(?:url|link|permalink|definition|{ENTRY_NAME})"
QUALIFIED_ENTRY = rf"(?:forrt[- ]+)?(?:glossary[- ]+|glossar[- ]?){ENTRY_OBJECT}"
ENTRY_REFERENCE = rf"(?:{QUALIFIED_ENTRY}|{ENTRY_OBJECT})"
ENTRY_NOUN = re.compile(
    rf"(?:[- ]language)?\s+(?!{TERM_NOUN}\b){ENTRY_REFERENCE}\b|"
    r"\s*(?:FORRT\s*)?(?:术语表|詞彙表)?(?:条目|词条|詞條)", re.I
)
NOUN_BEFORE_LANGUAGE = re.compile(
    rf"\b(?:(?P<entry>(?!{TERM_NOUN}\b){ENTRY_REFERENCE})|{EDITION_NAME})\s+(?:in|auf|на)\s+$", re.I
)

# With no edition noun, require a short request referring back to the entry.
# A separate predicate or object ("teach", "answer", "studies") changes scope.
BARE_REQUEST_WORDS = GERMAN_ACTIONS | frozenset("""
    a an the it that this one its link to for entry page version edition instead please just now same thanks thank danke also auch
    i we me us you d ll am m can could may would will like need want prefer have get use send give show
    provide share find include looking receive do does is available possible exist too see read well as gibt
    switch back let s go try make actually wieder wechseln wechsle wechsel swap
    der die das den eine einen es ihn sie mir uns du ihr ich wir bitte lieber stattdessen
    be view rather same load change over geht haben hast hatten diese diesen dieser dieses sie nehmen sehen lesen
    display jetzt hier dasselbe stell stellen um lasst sich eventuell verfugbar vorhanden eher sooner url bitteschon wurdest konnte was mit
    reading showing mind ist lese ware moglich zu bekommen ansehen anschauen
    mal doch noch nochmal einmal liegt vor hatte gern gerne brauche brauchen mochte mochten bevorzuge wurde wurden kann kannst konnen konnt konntest
    konnten darf durfte durfen gib zeig schick sende eintrag seite fassung
""".split())


@cache
def edition_pattern():
    """Localised names for available and missing editions, plus adjectival forms."""
    from babel import Locale
    from lingua import Language

    names = {"mandarin": "chinese", "汉语": "chinese", "漢語": "chinese", "华语": "chinese"}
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
    # "Schlag X im Glossar nach" ends with half of its verb.
    text = re.sub(r"^(\W*(?:bitte\s+)?schlage?\b.*\S)\s+nach(?=\W*$)", r"\1", text, flags=re.I)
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
        before_target = prep and re.match(r"\s+(?:for|on|about|according to|für|zu|from|in|den|der|das|laut)\b", right, re.I)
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


def split_questions(query, *, keep_question_mark=False):
    """Separate research and navigation, keeping commas and semicolons inside titles."""
    # Preserve abbreviations within titles (e.g. German "dt."). Short words
    # such as "it" and "es" can still end a sentence before a new request.
    parts = []
    for sentence in re.split(r"(?<=[?؟？])|[!。！]|(?<!\b(?:dt|dr|mr|vs))\.(?:\s|$)", query, flags=re.I):
        if not keep_question_mark:
            sentence = sentence.rstrip("?؟？")
        # Keep adjacent instructions together so “and give me the German
        # answer” cannot hide a request for a Chinese edition in the same sentence.
        if not GLOSSARY.search(sentence):
            parts.append(sentence)
            continue
        # A shared subject in "I have X and can send Y" describes possession.
        can = r"can\s+(?:you|i|we|the|this|that|it|forrt)" if background(sentence) else "can"
        parts.extend(re.split(
            r"(?:\b(?:and|und|и|ve)\s+|[.,;，；\n]\s*)"
            rf"(?=(?:where|what|which|how|{can}|does|is|show|give|find|tell|also|wo|was|wie|къде|nerede)\b)",
            sentence, flags=re.I,
        ))
    return parts


# An adjacent language mention only changes the lookup if it requests an
# edition of this entry. A paper can have its own translation in the same turn.
DETERMINER = re.compile(r"^(?:the|this|that|a|an|der|die|das|den|dem|des|diese[mnrs]?) ")
SHARED_PREFERENCE = r"(?:need|prefer|want|brauche|bevorzuge|mochte)"
REQUEST_PREDICATE = re.compile(
    r"\b(?:please|bitte|i|we|us|me|you|ich|wir|du|mir|mich)\b|"
    r"^(?:(?:(?:what|which|how|where) )?(?:is|are)|(?:wie|wo|was|welche) (?:ist|sind)|"
    r"does (?:it|this|that) have|gibt es|am besten|what about|send|show|give|share|find|use|would|"
    rf"{SHARED_PREFERENCE})\b|^(?:请|我需要)"
)
# An edition mentioned as background is neither a new lookup nor a switch.
# Check both sides of the noun: German negation and possession can follow it.
THIRD_PARTY = r"^(?:the|this|that) (?:paper|study|article|authors?)\b"
# Modifiers can span several words. Stop at a new first-person clause,
# conjunction, negation or modal.
FIRST_PERSON = re.compile(
    r"^(?:also )?(?:i|we) (?P<lead>(?:(?!(?:i|we|and|but|or|to|(?:if|whether|hope|assume) you have|"
    r"would|could|should|can|cannot|will|may|might|d|ll|ve|not|never|\w+n t)\b)\w+ )*?)"
    r"(?P<verb>need|want|prefer|have|(?<!my )(?<!our )own|use)\b"
)
# A relative clause, a different subject or a reported belief can put
# someone else's preference after "I", even with no explicit "that".
REPORTED_CLAUSE = re.compile(
    r"\b(?:who|whose|which|where|whether|why|how|\w+ (?:if|when)|you|he|she|they|my|our|"
    r"think|believe|doubt|suspect|know|hear|heard|read|understand|wonder|assume|expect|hope|"
    r"see|notice|find|guess|suppose|sure|impression|am|are)\b"
)
# "As a lecturer", "at this point" and "for my own part" carry no subject.
ADVERBIAL = re.compile(
    r"\b(?:as|at|by|during|for|from|in|on|since|with) (?:(?:the|an?|this|that|these|my|our|all|own|long) )*\w+ "
)
# A plural noun right before the verb is its subject ("I gather students need").
PLURAL_SUBJECT = re.compile(r"\w (?:people|\w+(?<!day)(?<!way)(?<!time)(?<!ward)(?<!s)s) $")


def reports_someone_else(lead):
    """Words between 'I' and the verb are modifiers unless they bring in another subject."""
    lead = ADVERBIAL.sub("", lead)
    return bool(REPORTED_CLAUSE.search(lead) or PLURAL_SUBJECT.search(lead))


NON_REQUEST = re.compile(
    r"\b(?:not|no|never|cannot|\w+n t|nicht|kein\w*|nie)\b|"
    rf"{THIRD_PARTY}|"
    r"^(?:also )?(?:i|we) (?:(?:also|already|still|just|previously) )*(?:(?!need\b|wanted\b|asked for\b)\w+ed|read|saw|found|ve(?! been\b)|know)\b|"
    r"^(?:ich|wir) (?:(?:schon|bereits) )?(?:habe|haben|hatte|hatten|kenne|kennen|besitze|besitzen)\b|"
    r"\b(?:habe|haben|kenne|kennen|besitze|besitzen) (?:ich|wir)\b|"
    rf"^(?:the|this|that|der|die|das) .*\b{ENTRY_REFERENCE} (?:was|were|war|ist|is(?! preferred))\b"
)


def mentions_edition(lead):
    """A verb after 'the Chinese entry' belongs to a later clause.

    An unqualified noun ('entry-level students') can still precede the subject's verb.
    """
    return any(
        ENTRY_NOUN.match(lead, label.end()) or EDITION_NOUN.match(lead, label.end())
        or EDITION_PRONOUN.match(lead, label.end()) or NOUN_BEFORE_LANGUAGE.search(lead, 0, label.start())
        for label in edition_pattern()[0].finditer(lead)
    )


def background(part):
    # Preserve accents in predicates (German "hätte" requests, "hatte" reports).
    words = " ".join(re.findall(r"\w+", part.casefold()))
    words = re.sub(r"^no (?=(?:i|we|the|please)\b)", "", words)  # "No, the Chinese version."
    # An unsuccessful search still requests the named page.
    if re.search(r"\b(?:not|\w+n t|cannot) (?:find|locate|access|found|located)\b", words):
        return False
    action = FIRST_PERSON.match(words)
    if action and action["lead"] and mentions_edition(action["lead"]):
        action = None
    if action:
        if reports_someone_else(action["lead"]):
            return True
        if action["verb"] in {"have", "own", "use"}:
            return not re.match(r" (?:a question|been \w+ing)\b", words[action.end():])
    return bool(NON_REQUEST.search(words))


CONTRAST = re.compile(r"\b(?:rather than|instead of|(?:an)?statt)(?=(?: (?:in|auf))?(?: (?:the|an?|die|der|das|den))? )", re.I)


def request_parts(query):
    """Separate competing editions before deciding which one is requested."""
    # "The Chinese one rather than the English one" rejects English, like "not".
    language = edition_pattern()[0]
    query = CONTRAST.sub(lambda m: "not" if language.match(
        query, re.compile(r"(?: (?:in|auf|the|an?|die|der|das|den)\b)* ", re.I).match(query, m.end()).end()
    ) else m[0], query)
    parts = []
    for sentence in split_questions(query, keep_question_mark=True):
        question = sentence.endswith(("?", "؟", "？"))
        sentence = sentence.rstrip("?؟？")
        if not background(sentence) and (GLOSSARY.search(sentence) or not FIRST_PERSON.match(normalize(sentence))):
            parts.append(sentence)
            continue
        # Split a fresh request from background, keeping coordinated language
        # names together ("I already have the English and German versions").
        # A relative clause ("which is ...") still describes the background.
        pieces = re.split(
            r"(\b(?:but|aber|sondern)\b|[;；\n]\s*(?=(?:is|are)\b)|"
            r"(?:[,;–—，；\n]|\s-\s|\b(?:and|und)\b)\s*"
            r"(?:(?:so|also|deshalb)\s+)?"
            r"(?=(?:please|bitte|i|we|ich|wir|(?:do|have) (?:you|we)|(?:can|could|would|may) (?:you|i|we|it|the|this|that)|"
            r"would (?:like|prefer|appreciate|love)|send|show|give|share|könntest|würdest|"
            r"where|what|how|does|(?:is|are) (?:there|the|an?|this|that)|find|tell|wo|was|wie|"
            r"(?:brauchen?|möchten?|bevorzugen?|suchen?|finden?|hätten?) (?:ich|wir))\s+\w|(?:i|we)['’](?:d|ll)\b))",
            sentence, flags=re.I,
        )
        # Keep the conjunction between competing editions, but don't attach
        # unrelated instructions ("answer briefly") to an edition request.
        clauses = [pieces[0]]
        language = edition_pattern()[0]
        for left, join, right in zip(pieces[::2], pieces[1::2], pieces[2::2]):
            # "The paper ... and is the German version" describes the paper.
            if not question and not re.search(r"[;；\n]", join) and re.match(
                r"(?:is|are) (?:the|an?|this|that)\b", normalize(right)
            ):
                clauses[-1] += " " + join + right
            elif normalize(clauses[-1]) == "also" and background(right):
                clauses[-1] = right
            elif background(left) or background(right):
                clauses.append(right)
            elif not (language.search(clauses[-1]) or GLOSSARY.search(clauses[-1])):
                clauses[-1] = right
            elif language.search(right) or GLOSSARY.search(right):
                # An intervening instruction may have consumed the space.
                clauses[-1] += " " + join + right
        offset = len(parts)
        for i, part in enumerate(clauses):
            # "The authors ... but prefer ..." keeps its third-party subject.
            if i and re.match(rf"{SHARED_PREFERENCE}\b", normalize(part)):
                subject = normalize(clauses[i - 1])
                if re.match(THIRD_PARTY, subject) or not re.search(r"\b(?:i|we|ich|wir)\b", subject):
                    continue
            labels = list(edition_pattern()[0].finditer(part))
            start = 0
            for first, second in zip(labels, labels[1:]):
                # Negation before a second edition rejects that edition. With
                # no second language, a trailing "nicht" still rejects the first.
                gap = part[first.end():second.start()]
                rejected = re.search(r"\b(?:not|no|nicht|kein\w*)\b", gap, re.I)
                if rejected:
                    cut = first.end() + rejected.start()
                else:
                    restart = re.search(r"[,;–—]\s*(?=(?:the|die|den|das)\b)", gap, re.I)
                    # Only a bare contrast ("not X, the Y one") implies
                    # a switch. A list after "I have" or "I don't need"
                    # shares the same predicate across all its members.
                    if not restart or not re.match(r"\s*(?:(?:please|bitte)\s+)?(?:not|nicht)\b", part[start:], re.I):
                        continue
                    cut = first.end() + restart.end()
                parts.append(part[start:cut].rstrip(" ,;–—-"))
                start = cut
            parts.append(part[start:])
        # Compare requests on both sides of a parenthetical statement
        # without counting the edition someone already has.
        if len(clauses) > 2 and not GLOSSARY.search(sentence):
            requests = [part.strip(" ,;") for part in parts[offset:]
                        if language.search(part) and not background(part)]
            if len(requests) > 1:
                parts[offset:] = [", ".join(requests)]
    return [part.strip() for part in parts if part.strip()]


def entry_object(text):
    """Separate the object from a following courtesy or predicate ('the entry would help')."""
    # A comma alone is not a boundary. It can be part of an indexed title.
    obj = re.split(r"\s+(?:would|could|will|might|should|wäre|würde)\b", text, maxsplit=1, flags=re.I)[0]
    return normalize(re.sub(rf"\s+(?:{COURTESY}|thanks|thank you|danke)[.!?]*$", "", obj, flags=re.I))


# An edition changes only on evidence that the reader asks for it. Statements
# need no list of their own: whatever matches none of these forms is a description.
ARTICLE = r"(?:an?|any|the|this|that|its|die|der|das|den|dem|diese[mnrs]?|zum|zur|eine?[nr]?)"
# "A link to the", "the entry's" and "it in" belong to the requested object.
OBJECT_LEAD = re.compile(
    rf"(?:^|(?<= ))(?:(?:{ARTICLE} (?:(?!{ARTICLE}\b)\w+ ){{0,6}}?|direct )?(?:{ENTRY_OBJECT}|copy(?= of)|access(?= to)|verweis)(?: s)?"
    rf"(?: (?:to|for|of|in|auf|zu|zum|zur|von|für))? ?|(?:(?:it|es|this|that|das|dies) )?(?:in|auf|на) ?)?(?:{ARTICLE})?$"
)
# "Just the", "both the" and "specifically the" narrow the object, not the request.
FOCUS_WORD = r"(?:both|either|just|only|also|entweder|sowohl|nur|auch|eventuell|vielleicht|perhaps|maybe|\w+ly)"
FOCUS = re.compile(rf"(?:(?:^| ){FOCUS_WORD})+$")
FRAGMENT = r"(?:(?:bitteschön|dasselbe|eher|gerne?|jetzt|einmal|nochmal|same|actually|also|and|auch|bitte|but|either|entweder|hmm|instead|just|kindly|lieber|maybe|no|now|nur|" \
           r"oh|ok|okay|only|or|oder|perhaps|please|rather|sorry|stattdessen|thanks|then|und|yes) ?)"
WANT = r"(?:need|want|prefer|require|like|love|appreciate)"
# The reader as subject: "I ... need", "we'd ... like", "I'm ... looking for".
READER_WANTS = re.compile(
    r"(?:^|\b(?:and|but|so) )(?:(?:i|we) )?(?P<lead>(?:(?!(?:and|but|so)\b)\w+ )*?)(?:"
    r"(?:need|want(?:ed)?|prefer(?: \w+ing)?|require|meant?|asked for)|"
    rf"{WANT} (?:my|our) \w+ to (?:\w+ ){{0,2}}\w+|should (?:get|use)|"
    rf"(?:would|d) (?P<would>(?:\w+ )*?)(?:{WANT}|use|take|have|(?:rather|sooner) \w+|be (?:interested|\w+ (?:for|with|in|to \w+)))|"
    r"could (?P<could>(?:\w+ )*?)(?:use|do with)|"
    r"(?:will|ll) (?P<will>(?:\w+ )*?)(?:use|take|have|need|want)|"
    r"(?:am|m|are|re|was|were|been) (?P<be>(?:\w+ )*?)(?:after|requesting|seeking|interested(?: in)?|(?:looking|asking|searching|hoping) for)|"
    r"(?:wanted|meant) to (?:\w+ )?(?:ask for|request|get|see|read|have|view|open|use|find|access|look at|link(?: to)?|check(?: out)?|cite|share)|"
    rf"(?:{WANT}|(?:(?:am|m|are|re|was|were|been) (?P<hope>(?:\w+ )*?))?(?:hope|hoping|trying)) (?:you )?to (?!(?:say|mention|note|know|thanks?)\b)(?:\w+ ){{0,2}}(?!that$)\w+)$"
)
GERMAN_WANTS = r"(?:brauchen?|bräuchten?|benötigen?|interessieren?|meinten?|wollten?|bevorzugen?|suchen?|möchten?|will|wollen|hätten?|würden?|wären?)"
GERMAN_READER_WANTS = re.compile(
    rf"(?:(?:ich|wir) (?:\w+ )?{GERMAN_WANTS}|(?:{GERMAN_WANTS}|finden?|(?<!dort )(?<!hier )(?<!jetzt )(?:kann|können|könnten?|darf|dürfen|dürften?)) (?:ich|wir)|"
    # A dropped "ich" leaves the verb on its own. "Brauchen die Studierenden ..." has another subject.
    rf"(?:^|\b(?:aber|und|sondern|also) ){GERMAN_WANTS}(?: (?:auch|bitte|eher|gerne?|lieber|noch|nur|stattdessen))*$|hatten? (?:ich |wir )?gerne?|(?:ich|wir) \w+ (?:das |es )?lieber|"
    r"mich interessiert|mir wären?|wie (?:komme|gelange) ich)\b"
)
# "Could you ...", "may I ..." and "do you have" address a request to the bot.
ADDRESSED = re.compile(
    r"^(?:(?:can|could|would|will|may|might|shall) (?:you|i|we)\b|if you (?:can|could|would)\b|"
    r"you (?:could|might) (?:\w+ )?(?:find|give|link|post|send|share|show)\b|should (?:i|we) (?:get|read|use)$|"
    r"(?:kannst|könntest|könnten|können|würdest|würden|magst|mögen) (?:du|sie|ihr)\b|(?:hast|habt|haben|hättest|hättet|hätten) (?:du|sie|ihr)$|"
    r"(?:do|if|whether|chance) (?:you|we) (?:\w+ )*?(?:have|offer|provide|host|include)$|"
    r"do you mind \w+ing\b|do (?:i|we) (?:\w+ )?(?:get|find|access|open|reach|see)(?: to)?$|have you (?:\w+ )?got$)"
)
IMPERATIVE = re.compile(
    rf"^{FRAGMENT}*(?:(?:send|show|give|share|provide|include|get|find|use(?! of)|link|add|open|fetch|switch|try|check|display|look|pull|bring|pass|forward|grab|(?:change|set) (?:it|that|this)|(?:ändere?|verwende?|nutze?)(?! ich)|ruf (?:bitte|hier|jetzt)|lass mich$|load|lade\w*|"
    r"make|nimm|öffne|stell\w*|wechs(?:le|el)|swap|schau\w*|führ\w*|mind \w+ing|schick\w*|zeig\w*|gib|send\w*|nenn\w*|verlink\w*|teil\w*|finde)\b|let s\b|\w+ (?:me|us|mir|uns)\b)|"
    r"\bback to$|\b(?:please|bitte) \w"
)
AVAILABILITY = re.compile(
    rf"^{FRAGMENT}*(?:(?:(?:what|which(?: (?:url|link|page))?|how|where) )?(?:is|are|s)|(?:wo|was|wie|welche) (?:ist|sind)|would|could|can|"
    r"(?:is|are|would|could) (?:there|it|this|that)\b(?!.* (?:as|from|like|than)$).*|wie lautet|geht (?:das|es)|geht|wäre (?:es|das) möglich|wäre das|was ist mit|lässt sich(?: das)?|can (?:it|this|that) be|liegt (?:das|es)|liegt|(?:what|how) about|gibt es\b.*|wie wäre es mit|am besten(?: wäre)?|"
    r"does (?:it|this|that|forrt|the (?:entry|page|glossary))\b.*|(?:how|where) (?:is|are) (?:it|this|that)\b.*)$|"
    r"\b(?:it|that|es) (?:would|d|wäre)\b"
)
# "I think the Chinese version would help" asks. "... would confuse them" doesn't.
WELCOME = re.compile(r"(?:would|could|might) (?:\w+ )?(?:be (?:\w+ )?(?:best|better|fine|good|great|helpful|ideal|nice|perfect|right|useful)|do|help|suit|work)\b|"
                     r"(?:wären?|würden?) (?:\w+ )?(?:besser|gut|hilfreich|ideal|lieber|möglich|nett|nützlich|richtig|schön|super|toll|helfen|passen|reichen)\b")
SUBJECT = re.compile(
    r"(?:\b(?:can|could|would|will|may|might|shall|should|do|does|did|if|whether|chance|have|"
    r"kannst|könntest|könnten|können|würdest|würden|magst|mögen|hättest|hättet|hätten|hast|habt|haben) )?\b(?:i|we|you|they|he|she|du|(?<=en )sie|(?<=[eb]t )ihr)\b"
)
# "I know the authors ... and need" keeps the authors as the subject.
SHARED_REPORT = re.compile(r"\b(?:who|whose|which|where|that|they|he|she|think|believe|know|hear|heard|suspect|doubt)\b")
OTHER_CLAUSE = re.compile(
    r"\b(?:if|whether|that|who|whose|which|what|why|how|where|when|because) (?!(?:you|i|we|it|there|this|to|over|back|into|possible|available|the (?:entry|page))\b)\w"
)


AVAILABLE = re.compile(
    r"(?:(?:is|are|ist|sind) )?(?:\w+ )?(?:available|online|live|possible|there|preferred|verfügbar|vorhanden|zu finden)\b|(?:also )?exists?\b"
)
# With no request before it, "the Chinese version" asks only as a phrase of its
# own. A following verb makes it the subject of a statement ("... is outdated").
PHRASE_END = rf"\s*(?:$|[,.;:!?،؟。，)–—-]|(?:{COURTESY}|thanks?|if|when|unless|wenn|falls|and|or|but|not|und|oder|aber|nicht)\b)"
PURPOSE = r"(?:for|in|from|für|im)"
OWN_PHRASE = re.compile(
    rf"(?!,?\s*(?:however|though|which|who|jedoch|aber)\b){PHRASE_END}|"
    rf"\s*(?:instead|too|also|as well|now|right now|next|stattdessen|auch){PHRASE_END}|\s*is preferred\b|"
    # "For my class" and "(from 2022)" can still lead to a verb.
    rf"(?:\s*\([^)]*\)|(?:\s+{PURPOSE}\s+(?:(?:the|an?|this|that|my|our|die|der|das|den|dem|mein\w*|unser\w*)\s+)?"
    rf"[\w-]+(?:\s+(?!{PURPOSE}\b)[\w-]+)?){{1,3}})(?:{PHRASE_END}|\s+(?:{WELCOME.pattern}))|"
    r"\s*(?:of|about|on|to|von|vom|zu|zum|zur|der|des)\b"
    r"(?!(?:(?!\b(?:if|when|that|because|since|wenn|weil)\b)[^;.!?])*\b(?:is|are|was|were|has|had|ist|sind|war|waren|hat|hatte)\b)|"
    r"\s*[^\x00-\u024f]", re.I
)


def reader_wants(clause):
    wanted = READER_WANTS.search(clause)
    if not wanted or any(reports_someone_else(wanted[k] or "") for k in ("lead", "would", "could", "will", "be", "hope")):
        return False
    return not SHARED_REPORT.search(clause, 0, wanted.start())


def asks_for(left, right=""):
    """Whether the words before an edition ask for it. The last subject governs the object."""
    words = " ".join(re.findall(r"\w+", left.casefold()))
    words = re.sub(r"\bthank you\b", "thanks", words)
    words = re.sub(r"\b(?:the )?language to$", "it to", words)
    words = OBJECT_LEAD.sub("", words).strip()
    if (unfocused := FOCUS.sub("", words)) != words:
        # "auch" can stand inside the object ("diesen Eintrag auch auf ...").
        words = OBJECT_LEAD.sub("", unfocused).strip()
    # "Wechsle bitte zur ..." and "Könnten Sie bitte die ..." keep their verb first.
    verb = re.sub(r"(?<=\w) (?:please|bitte)$", "", words)
    only_verb = verb != words and re.fullmatch(r"(?!und$|aber$|oder$|dann$)\w+", verb) and not re.fullmatch(rf"{FRAGMENT}*", verb)
    words = verb
    if re.search(r"\b(?:not|\w+n t|cannot) (?:\w+ )?(?:find|locate|access|open)$", words):
        return True
    if re.search(r"\b(?:not|never|cannot|\w+n t|nicht|nichts|nie|kein\w*)\b|\b(?:ignor|skip|disregard|forget|omit|exclud|avoid|remov|delet|überspring|vergiss|vermeid|lösch|entfern|lass$)\w*$|\bleav\w* out$", words):
        return False
    if only_verb:
        return True
    # "Explain why the Chinese version differs" asks about it.
    if re.search(r"\b(?:why|how|when|what|which|warum|wie|wann)$", words):
        return False
    # "A student asked whether there is ..." reports someone else's question.
    if re.search(r"\b(?:asked|wondered|fragten?)\b", words) and not re.search(
        r"\b(?:i|we|ich|wir) (?:\w+ )?(?:asked|wondered|fragten?)\b|\bfragten? (?:ich|wir)\b", words
    ):
        return False
    following = " ".join(re.findall(r"\w+", right.casefold()))
    if re.search(r"\b(?:if|whether|where|ob|wo)$", words):
        return bool(AVAILABLE.match(following) or re.fullmatch(r"is|are|ist", following))
    if re.fullmatch(rf"{FRAGMENT}*(?:is|are|ist|sind)", words):
        return bool(AVAILABLE.match(following))
    if re.search(r"\b(?:(?:if|whether) there (?:is|are|s)|(?:ob|falls|wenn) es|any chance(?: of)?|"
                 r"(?:assume|hear|heard|hope|hopefully|surely|told (?:me|us))(?: that)? (?:there (?:is|are|s)|you have))$", words):
        return True
    if re.search(r"\b(?:i|we) (?:think|guess|suppose|believe)(?: that)?$", words):
        return bool(WELCOME.match(following))
    if words == "does":
        return following.startswith("exist")
    words = re.sub(r"(?: all)?(?: \w+)? (?:editions|versions) including$", "", words)
    if re.match(r"(?:请|我需要|我想要)", words):
        return True
    if re.fullmatch(rf"{FRAGMENT}*", words):
        # "In the Chinese version, ..." sets the scene for a statement.
        if re.search(r"\b(?:in (?:the|der)|im)\s*$", left, re.I):
            return not re.search(r"\w", right)
        # "Bitte die ... Version dieses Eintrags anzeigen" ends with its verb.
        *rest, last = following.split() or [""]
        if last in GERMAN_ACTIONS and len(rest) < 4 and not re.search(r"\b(?:darf|dürfen|dürften?|kann|können|könnten?|lassen|lässt|möchten?|werden|wird|würden?|muss|müssen|müssten?|soll\w*|will|wollen|zu)\b", " ".join(rest)):
            return True
        return bool(OWN_PHRASE.match(right) or WELCOME.match(following))
    subjects = list(SUBJECT.finditer(words))
    polite = list(re.finditer(r"\b(?:please|bitte) \w", words))
    if GERMAN_READER_WANTS.search(words):
        # "Ich wollte sagen, dass die ..." and "... bedanken" are comments.
        return not (re.search(r"\bdass$", words) or re.search(r"\b(?:be)?danken\b", following))
    clause = words
    if subjects and not (polite and polite[-1].start() > subjects[-1].start()):
        clause = words[subjects[-1].start():]
        if re.match(r"(?:i|we)\b", clause):
            return reader_wants(clause)
        if re.match(r"you (?:to|for)\b", clause):
            return bool(re.search(
                rf"\b(?:i|we) (?:\w+ ){{0,3}}?(?:{WANT}|ask|bother|trouble) you (?:for|to (?:\w+ ){{0,3}}\w+)$", words
            )) and not OTHER_CLAUSE.search(clause)
        # "I would appreciate it if you sent ..." asks. "If you used ..." doesn't.
        if re.match(r"if you (?:gave|sent|\w+ed)(?: me| us)?$", clause):
            return bool(re.search(r"\b(?:would|d) (?:\w+ )+if you \w+(?: me| us)?$", words))
        return bool(ADDRESSED.match(clause)) and not OTHER_CLAUSE.search(clause, clause.index(" "))
    if polite:
        clause = words[polite[-1].start():]
    body = re.sub(rf"^{FRAGMENT}+(?=\w)", "", clause)
    # "... but prefer" continues the reader's sentence, so it starts with the
    # verb. In "Students need", "Students" is another subject.
    if re.match(r"(?:\w+ly )?(?:need|want|prefer|would|meant to)\b", body) and reader_wants(body):
        return True
    # Skip a leading question word. It doesn't embed another clause.
    return bool(IMPERATIVE.search(clause) or AVAILABILITY.search(body)) and not OTHER_CLAUSE.search(body, 1)


# A new clause after an instruction has its own subject ("Keep it brief; my
# students read ..."). Two words ("me and my students") are still its object.
OTHER_PERSON = r"(?:my|our|his|her|their|mein\w*|unser\w*)\s+\w+\s+"
NEW_CLAUSE = re.compile(
    rf"[;–—]|\s-\s|(?:,|\b(?:and|und))\s*(?={OTHER_PERSON}(?!(?:{FOCUS_WORD}\s+)*{ARTICLE}\b)\w+)|"
    rf"\b(?:because|since|that|dass|weil|why|warum)\s+(?={OTHER_PERSON}\w+)", re.I
)


def request_context(left, right=""):
    """Distinguish asking for an edition from reporting who has or studied it."""
    breaks = list(NEW_CLAUSE.finditer(left))
    if breaks:
        clause = left[breaks[-1].end():]
        if OBJECT_LEAD.sub("", " ".join(re.findall(r"\w+", clause.casefold()))).strip():
            left = clause
        elif not asks_for(clause, right):
            return False
    prefix = normalize(left)
    if re.search(r"\b(?:your|deine\w*)\b", prefix):
        return False
    if re.search(r"\b(?:reply|answer|response|antwort\w*)\b", normalize(right)):
        return False
    if re.search(r"['’]s\s+$", left) and not re.search(r"\b(?:entry|page|term) s$", prefix):
        return False
    # "If possible, the ..." and "Great, now the ..." only lead in to the object.
    lead, comma, rest = left.rpartition(",")
    if comma and len(lead.split()) <= 3 and not re.search(rf"{SUBJECT.pattern}|\b(?:ich|wir|asked|wondered|fragten?)\b", normalize(lead)) and not background(lead):
        left = rest
    elif comma and re.match(r"\s*(?:is|are|do|does|have|can|could|would|may|where|what|please)\b", rest, re.I):
        left = rest  # "Unless I missed it, is there a ..."
    return asks_for(left, right) and not re.search(r"\b(?:research|paper|studies|study|studie|artikel)\b", prefix)


class EditionTarget(Enum):
    ENTRY = auto()
    OTHER = auto()
    IMPLICIT = auto()
    IGNORE = auto()


# "For my class" is a purpose. "For our survey" can be another object.
PURPOSE_CLAUSE = re.compile(
    r"\s+(?:for|für)\s+(?:(?:my|our|mein\w*|unser\w*)\s+"
    r"(?!(?:\w+\s+)?(?:paper|study|article|survey|questionnaire|scale|studie|artikel|umfrage|fragebogen|skala)\b)|"
    r"(?:the|an?|die|das|den|eine?n?)\s+(?:class|collaborator|colleague|course|friend|lecture|presentation|seminar|slides?|students|talk|workshop|"
    r"folien?|kurs|präsentation|studierenden|vorlesung|vortrag)\b)", re.I
)


def edition_target(right, link, clause, aliases):
    """An omitted object or pronoun can refer to a sibling's explicit object."""
    if PURPOSE_CLAUSE.match(right) or re.match(r"\s+zu (?:finden|lesen|sehen)\b", right, re.I):
        return EditionTarget.IMPLICIT
    qualifier = r"of|von|vom|des|der|eines|einer"
    if link:
        qualifier += r"|zu|zum|zur|für|über|to|for|on|about"
    # A purpose is not generally the object ("version for my seminar").
    if re.match(r"\s+(?:for|für)\s+(?:the|die|den|das)\s+", right, re.I):
        qualifier += r"|for|für"
    # "The Chinese page explaining X" names X like "the page on X".
    qualifier += r"|explaining|defining|describing|covering|called|named"
    complement = re.match(rf"\s+(?:{qualifier})\s+(.+)", right, re.I)
    if not complement:
        return EditionTarget.IMPLICIT
    obj = entry_object(PURPOSE_CLAUSE.split(complement[1])[0])
    obj = re.sub(rf" (?:{'|'.join(GERMAN_ACTIONS)})$", "", obj)
    bare = DETERMINER.sub("", obj)
    # "For me" names who asks, not what the entry is about.
    if bare in {"it", "this", "that", "es", "davon", "me", "us", "mich", "uns"}:
        return EditionTarget.IMPLICIT
    if re.fullmatch(ENTRY_REFERENCE, bare):
        return EditionTarget.ENTRY
    if aliases and clause:
        names, pattern = aliases
        concept = names.get(requested_name(clause, pattern))
        # Respect exact titles first. Only strip wrappers around a complete
        # name, never match a substring of a longer, unlisted concept.
        for name in (obj, bare, re.sub(rf" {ENTRY_REFERENCE}$", "", bare)):
            if name in names:
                return EditionTarget.ENTRY if concept and names[name] == concept else EditionTarget.OTHER
    return EditionTarget.OTHER


def language_groups(text):
    """Keep adjacent alternatives together so they share the same noun and object."""
    pattern, names = edition_pattern()
    group = set()
    start = end = 0
    for match in pattern.finditer(text):
        label = (match["cjk"] or match["label"]).lower().replace("\u0307", "")
        if label not in names:
            continue
        between = text[end:match.start()]
        # "X in French and the German translation" starts a new noun phrase.
        # With no determiner, "in French and German" shares the same object.
        if not re.search(r"\b(?:in|auf|на)\s+$", text[:start], re.I):
            between = re.sub(r"\b(?:an?|the|eine?|die|der|das|den)\s+$", "", between, flags=re.I)
        if group and not EDITION_SEPARATOR.fullmatch(between):
            yield start, end, group
            group = set()
        if not group:
            start = match.start()
        group.add(names[label])
        end = match.end()
    if group:
        yield start, end, group


# Split separate requests only between language groups. A comma or "and"
# inside an indexed title alone is not a reason to split the request.
REQUEST_JOIN = re.compile(
    rf"\s*(?:[,;]\s*)?(?:{EDITION_JOINER}|[,;]|\b(?:but|aber|sondern|as well as)\b)"
    r"\s*(?:(?:perhaps|maybe|vielleicht)\s+)?", re.I
)


def edition_phrases(text):
    """Separate coordinated objects, keeping each language group intact."""
    groups = []
    left = 0
    for start, end, languages in language_groups(text):
        if groups:
            join = REQUEST_JOIN.search(text, groups[-1][1], start)
            if join:
                yield left, join.start(), groups
                left, groups = join.end(), []
        groups.append((start, end, languages))
    if groups:
        yield left, len(text), groups


def shared_statement(text, phrases):
    """In "the Chinese version and the English one were updated" the verb follows the last edition."""
    for left, _, groups in phrases:
        if not re.fullmatch(rf"{FRAGMENT}*", FOCUS.sub("", OBJECT_LEAD.sub("", normalize(text[left:groups[0][0]])).strip())):
            return False
    if len(phrases) < 2:
        return False
    tail = text[phrases[-1][2][-1][1]:]
    noun = EDITION_NOUN.match(tail) or ENTRY_NOUN.match(tail) or re.match(r"\s+ones?\b", tail, re.I)
    return bool(noun) and not (OWN_PHRASE.match(tail, noun.end()) or WELCOME.match(normalize(tail[noun.end():])))


def edition_request(text, clause="", aliases=None):
    """Resolve implicit editions after checking the objects of all coordinated requests."""
    if background(text):
        return set()
    editions, implicit = set(), set()
    active, other_object = True, False
    phrases = list(edition_phrases(text))
    if shared_statement(text, phrases):
        return set()
    for left, right, groups in phrases:
        first = groups[0][0]
        before = NOUN_BEFORE_LANGUAGE.search(text, left, first)
        prefix = text[left:before.start() if before else first]
        if left and not active and re.match(rf"{SHARED_PREFERENCE}\b", normalize(prefix)):
            subject = normalize(text[:left])
            if re.match(THIRD_PARTY, subject) or not re.search(r"\b(?:i|we|ich|wir)\b", subject):
                continue
        # A bare "entry in German" inherits "the paper compared ...".
        # Only a new predicate can turn it into a separate request.
        if not left or REQUEST_PREDICATE.search(normalize(prefix)):
            active = request_context(prefix) and not background(text[left:right])
        elif not active:
            continue
        target, languages = phrase_editions(text, left, right, groups, clause, aliases)
        if target == EditionTarget.ENTRY:
            editions.update(languages)
        elif target == EditionTarget.OTHER:
            other_object = True
        elif target == EditionTarget.IMPLICIT:
            implicit.update(languages)
    # "The French version and the German one of the survey" and the
    # reverse share the survey. A qualified glossary entry stands alone.
    if not other_object:
        editions.update(implicit)
    return editions


def phrase_editions(text, left, right, groups, clause, aliases):
    """Classify the object of a request before resolving implicit references."""
    if background(text[left:right]):
        return EditionTarget.IGNORE, set()
    for start, end, languages in groups:
        # "The Chinese entry" and "the entry in Chinese" share the same checks.
        link = ENTRY_NOUN.match(text[end:right])
        noun = link or EDITION_NOUN.match(text[end:right])
        if not noun and (pronoun := EDITION_PRONOUN.match(text[end:right])):
            # Only a definite or indefinite article makes "one" stand for an edition.
            if re.search(rf"\b{ARTICLE}\s+$", text[left:start], re.I):
                noun = pronoun
        before = NOUN_BEFORE_LANGUAGE.search(text, left, start)
        if noun or before:
            if before:
                start, link = before.start(), before["entry"]
            if noun:
                end += noun.end()
            if not request_context(text[left:start], text[end:right]):
                return EditionTarget.IGNORE, set()
            target = edition_target(text[end:right], link, clause, aliases)
            # A separately requested entry names its object even without
            # repeating "glossary". A generic "version" may share a paper.
            entry = re.search(r"\b(?:entry|eintrag)\b", text[start:end], re.I)
            if target == EditionTarget.IMPLICIT and (
                GLOSSARY.search(text, start, end) or (entry and REQUEST_PREDICATE.search(normalize(text[left:start])))
            ):
                target = EditionTarget.ENTRY
            return target, languages

    # Bare names need a stronger check on the surrounding sentence.
    # A following "for my class" says what the edition is for.
    after = groups[-1][1]
    purpose = re.match(r"\s+(?:for|für)\s+(?:my|our|mein\w*|unser\w*)\b", text[after:right], re.I)
    rest, editions = split_edition(text[left:after if purpose else right], standalone=True)
    if not editions:
        return EditionTarget.IGNORE, set()
    # Treat the qualified noun as a unit for postnominal requests such as
    # "the FORRT glossary entry in German". Bare "term" remains vocabulary.
    rest = re.sub(rf"\b{QUALIFIED_ENTRY}\b", "entry", rest, flags=re.I)
    rest = re.sub(rf"\b(?:either|entweder|in|auf|на)\b|{EDITION_JOINER}", " ", rest, flags=re.I)
    rest = re.sub(r"^(?:what about|how about|wie wäre es mit)\b", "", rest.strip(), flags=re.I)
    # "Change the language to" means "change it to". On its own, "language" can be a term.
    rest = re.sub(r"\b(?:the|die)\s+(?:language|sprache)\b|\blanguage(?=\s+to\b)", "it", rest, flags=re.I)
    rest = re.sub(r"\b(?:set|ändere?)(?=\s+(?:bitte\s+)?(?:it|es|das|this|that)\b)", "change", rest, flags=re.I)
    # Check the object, not the adverbs in "I still need the German one".
    words = FIRST_PERSON.sub(r"\g<verb>", normalize(rest))
    if pronoun := EDITION_PRONOUN.match(text[after:right]):
        after += pronoun.end()
    if BARE_REQUEST_WORDS.issuperset(words.split()) and asks_for(text[left:groups[0][0]], text[after:right]):
        return EditionTarget.IMPLICIT, editions
    # A directly requested object ("send the French questionnaire" or
    # "the questionnaire in French") can qualify a sibling. A statement
    # about teaching a class or reading a study cannot.
    start, end, _ = groups[0]
    prefix = text[left:start]
    obj = re.search(r"\b(?:the|an?|this|that|die|der|das|den|eine?)\s+"
                    r"(?:(?P<name>\w+(?:\s+\w+)*)\s+(?:in|auf|на)\s+)?$", prefix, re.I)
    if obj:
        lead = FIRST_PERSON.sub(r"\g<verb>", normalize(prefix[:obj.start()])).split()
        name = entry_object(obj["name"] or text[end:right])
        # A shared request predicate can govern a multi-word object ("and
        # the German rating scale"). A separate clause or a noun with its
        # own predicate ("the French study was helpful") is context.
        if not lead:
            if obj["name"] and not re.match(
                r"^(?:$|(?:too|also|as well|for|with|in|on|to|at|by|from|about|auch|fur|mit)\b)", entry_object(text[end:right])
            ):
                return EditionTarget.IGNORE, set()
            separate = not left or re.search(r"[;；]\s*$", text[:left])
            if separate and " " in name:
                return EditionTarget.IGNORE, set()
            description = normalize(text[left:right])
            if re.search(r"\b(?:is|are|was|were|has|have|had|ist|sind|war|waren|hat|haben)\b", description):
                return EditionTarget.IGNORE, set()
        if "for" in lead or not BARE_REQUEST_WORDS.issuperset(lead):
            return EditionTarget.IGNORE, set()
        if name and not re.match(rf"{TERM_NOUN}\b", name) and request_context(prefix[:obj.start()], f" of {name}"):
            return EditionTarget.OTHER, set()
    return EditionTarget.IGNORE, set()


REFERENCE_WORDS = BARE_REQUEST_WORDS | frozenset("""
    where what which how there any all look up found read saw check wo was wie gibt finde steht not nicht isn t
""".split())


def generic_reference(part):
    """A bare collection or entry reference has no target on either side."""
    text, _ = split_edition(part)
    marker = GLOSSARY.search(text)
    if not marker:
        return False
    before, after = normalize(text[:marker.start()]), normalize(text[marker.end():])
    # "Where is X in the glossary?" names a term, known or not. Only a pronoun
    # or the words of a request leave the earlier lookup in place.
    member = re.match(
        r"(.+?) ?\b(?:in|inside|within|on|of|to|through|via|from|im|auf|aus|uber|according to)"
        r"(?: (?:an?|the|this|that|der|dem|das|die|eine[mr]?))?(?: forrt)?$", before
    )
    if member and not re.search(r"\b(?:it|this|that|es|das|ihn|sie)$", member[1]) and not REFERENCE_WORDS.issuperset(member[1].split()):
        return False
    if before and not re.search(r"(?:^| )(?:the|a|this|that|no|das|den|der|die|k?ein(?:e|en)?)(?: forrt)?$", before):
        return False
    return not after or bool(re.fullmatch(ENTRY_REFERENCE, after))


# Matched after normalize(), which drops the dots in "enthält". What follows
# "has" or "contains" could be a term, unless it is one of these words.
DESCRIBES = re.compile(
    r"^(?:is|are|was|were|looks?|seems?|ist|sind|war|waren|wird|wurde|scheint|wirkt)\b"
    r"(?!.*\b(?:missing|lacking|without|ohne|um|entry|page|definition|eintrag|seite)\b)|"
    r"^(?:has|have|had|contains?|needs?|hat|hatte|enthalt|braucht)\b.*"
    r"\b(?:typos?|mistakes?|errors?|problems?|updates?|\w*fehler|probleme?|aktualisierung)\b"
)


def describes_glossary(part, question=False):
    """A comment such as "The glossary was updated" leaves an earlier lookup in place.

    Anything that could name another term is no comment, so it can't inherit the earlier entry.
    """
    text, editions = split_edition(part)
    marker = GLOSSARY.search(text)
    if not marker:
        return False
    left = normalize(text[:marker.start()])
    right = re.sub(rf"^{ENTRY_OBJECT}\b ?", "", normalize(text[marker.end():]))
    if re.match(r"(?:for|on|about|of|to|zu|zum|zur|fur|uber|von|\w+ing)\b", right):
        return False
    article = r"(?:the|this|that|der|die|das|den|dem|dieser?|dieses)(?: forrt)?"
    # "Why does the Chinese page use a different term?"
    if editions and re.fullmatch(rf"(?:why|warum) \w+ {article}", left):
        return bool(re.search(r"\b(?:differ\w*|shorter|longer|less|fewer|more|outdated|anders|kurzer|langer|veraltet)\b", right))
    if question:
        return False
    # "The glossary was ..." and "The Chinese version in the glossary has ..."
    if re.fullmatch(rf"{article}(?: (?:in|im|from|aus)(?: {article})?)?", left) and DESCRIBES.match(right):
        return True
    return bool(re.fullmatch(rf"(?:he|she|they|someone|(?:my|our|mein\w*|unser\w*) \w+) \w+(?: (?:me|us|them))? {article}", left))


SEARCHED = re.compile(
    r"\b(?:i|we) (?:\w+ )?(?:searched|looked|checked|tried)\b|n t (?:see|spot)\b|"
    r"\b(?:finde|sehe|fand|sah)\b.*\bnicht\b|\bnicht finden\b|\b(?:is|are) not (?:in|on)\b|\bist nicht (?:im|in)\b|(?:\bthere (?:is|are|s) no|^no|\bes gibt kein\w*)\b.* (?:for|on|about|zu|zum|zur|fur)\b"
)


def glossary_clause(query, aliases=None):
    parts = request_parts(query)
    matches = [i for i, part in enumerate(parts) if GLOSSARY.search(part)]
    if not matches:
        return ""
    i = matches[-1]
    # A generic reference to the collection carries no new target, regardless
    # of whether it requests an edition. Keep explicit unknown/ambiguous
    # targets so they can abstain instead of inheriting the previous page.
    for previous in reversed(matches[:-1]):
        question = bool(re.search(re.escape(parts[i]) + r"\s*[?؟？]", query))
        # "Isn't X in the glossary?" and "I didn't see X in the glossary" ask
        # about X. "I don't need ..." and "Don't I have ...?" don't.
        words = normalize(parts[i])
        asks = SEARCHED.search(words) or (question and not re.search(r"\b(?:i|we|ich|wir)\b", words))
        if background(parts[i]) and not asks:
            i = previous
            continue
        if aliases and requested_name(parts[i], aliases[1]):
            break
        if describes_glossary(parts[i], question) and not edition_request(parts[i], parts[previous], aliases):
            i = previous
            continue
        if not generic_reference(parts[i]) and not edition_request(parts[i], parts[previous], aliases):
            break
        i = previous
    clause = parts[i]
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(parts) and (
            background(parts[j]) or re.fullmatch(
                r"(?:please )?(?:answer|reply|respond) in \w+(?: please)?", normalize(parts[j])
            )
        ):
            j += step
        if 0 <= j < len(parts):
            editions = edition_request(parts[j], parts[i], aliases)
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
    r"(?:mind \w+ing|\w+(?: up| me)?)|(?:wie|was|wo) \w+|is|are|was|does|wird|ist|ich|du|man|me|mir|bitte|find|access|^(?:define|definiere|explain|look up|schlage?)|is there(?: an?)?)(?: the)?$"
)
MEMBERSHIP = re.compile(
    r"(?:(?:mean )?according to|laut|(?:(?:entry|definition|\w+ed|(?:einen )?eintrag) )?"
    r"(?:in|im|from|في|в|在))(?: the| der| dem| من)?(?: forrt(?: s)?)?"
)
# A preposition on its own can also qualify an unknown name ("tools for X").
# Only accept one attached to a lookup cue or directly after the marker.
ENTRY = re.compile(
    r"(?:^(?:for|on|about|to|nach|zu|zum|zur|fur|uber)|"
    rf"\b(?:{ENTRY_NAME}|definition|explanation|url|meaning|link|permalink|looking|searching|read|say|point me|"
    r"erklarung) (?:for|on|about|of|to|zu|zum|zur|fur|uber|von)|"
    rf"^(?:page|entry) \w+ to|\b(?:{ENTRY_NAME}|link|covering))"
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
            if re.search(rf"\b(?:{ENTRY_NAME}|definition) (?:for|of|on|about|fur|zu) (?!the$).+", left):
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
                if right and not ENDING.search(right) and right not in GERMAN_ACTIONS:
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


# In "What about X?" and "the entry for X", X can be a term of its own.
FOLLOW_UP = re.compile(
    r"\b(?:what about|how about|was ist mit|wie ware es mit|look up|say about|"
    r"(?:entry|page|definition|eintrag|seite) (?:for|of|on|about|to|zu|zum|zur|fur|uber)) (?P<object>.+)|"
    r"\b(?:the|an?|den|die|das|einen?) (?P<named>(?:(?!(?:and|or|und|oder|of|link|version)\b)\w+ )+)(?:entry|page)$"
)
# These words show that X is no glossary term ("the research", "teaching it").
# "Grey literature" and "replication studies" can be terms. "Recent studies" can't.
NO_TERM = re.compile(
    r"^(?:the|an?|my|our|your|der|die|das|eine?)\b|\b(?:it|this|that|them|es|people|students?|studierenden?)\b|"
    r"^(?:(?:additional|any|current|earlier|more|new|newer|other|previous|published|recent|related|some|(?:ander|neu|neuer|weiter)e[nr]?) )*"
    r"(?:articles?|evidence|literature|papers?|research|scales?|stud(?:y|ies)|surveys?|artikeln?|forschung|studien?)$"
)
FOLLOW_UP_WORDS = REFERENCE_WORDS | frozenset("""
    actually meant meinte eigentlich definition nachstes als bei sieht aus
    now next then pull switch lets look at check read also schlag nach zeige noch dann jetzt und and about entry page
    what how for on of von zu zum zur mir me please nicht not isn aren t
""".split())


def follow_up_term(text, pattern):
    """The term that a follow-up names without repeating "glossary", and its editions.

    A known name has to be all that the request is about. Other words count as
    an unknown term only if they can't be an edition or a different object.
    """
    for part in reversed(request_parts(text)):
        # "Isn't there an entry for X?" asks. "I don't need X" doesn't.
        if background(part) and re.search(r"\b(?:i|we|ich|wir)\b", normalize(part)):
            continue
        rest, editions = split_edition(PURPOSE_CLAUSE.split(part)[0])
        words = normalize(rest)
        for match in pattern.finditer(words):
            around = (words[:match.start()] + words[match.end():]).split()
            if FOLLOW_UP_WORDS.issuperset(around):
                return match[0], editions
        asked = FOLLOW_UP.search(words)
        if asked and FOLLOW_UP_WORDS.issuperset(words[:asked.start()].split()):
            name = (asked["object"] or asked["named"]).strip()
            if not (FOLLOW_UP_WORDS.issuperset(name.split()) or NO_TERM.search(name) or edition_pattern()[0].search(name)):
                return name, editions
    return None, set()
