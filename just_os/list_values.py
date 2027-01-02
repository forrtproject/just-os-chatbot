"""Distinguish cited list items from wrapped calculations in answers and source claims."""

import re


SEPARATOR = r"[,，،;；؛]"
CONJUNCTION = r"(?:(?i:and/or|and|or|und|oder|et|ou|y|e|o)\s+|&\s*)"


def source_group(marker: str) -> str:
    """Allow conjunctions and ranges between complete source markers."""
    join = rf"\s*(?:(?:{SEPARATOR}|[、–-])\s*)?{CONJUNCTION}?"
    return rf"{marker}(?:{join}{marker})*"


NUMBERED_HEADING = re.compile(r"[^\W\d_]+\s+\d+")
NUMBER = r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)"
SCALAR = rf"(?:{NUMBER}|[+−-]?[a-zA-Z])"
BINARY = r"\s*[-+*/=−]\s*"
TERM = rf"(?:{SCALAR}|\({SCALAR}(?:{BINARY}{SCALAR})*\))"
OPERAND = re.compile(rf"(?<!\w){TERM}[,.;]?$")
# Only classify the line here. Keep the writer's markers, saved numbers and
# temporary citation tags intact for the reference processor.
SOURCE = r"(?:\[(?:cite: *)?\d+(?:[,;] *(?:cite: *)?\d+)*\]|\ue002\d+\ue003)"
SOURCE_MARKER = re.compile(source_group(rf"(?<!\\){SOURCE}(?!\()"))
PUNCTUATION = r"[,.;:!?。！？：]?"
CITATION = rf"(?:\s*{SOURCE_MARKER.pattern})"
# A sentence ending can also fall between two markers, as in "3 [0]. [1]".
CITATIONS = rf"{CITATION}(?:[.:!?。！？：]{CITATION})*{PUNCTUATION}"
# In "12 [0], and [1] participants" the comma separates sources, not an aside.
ASIDE = rf"[,;]\s(?!\s*{CONJUNCTION}?{SOURCE}(?!\())(.*)"
EXPRESSION = rf"{TERM}(?:{BINARY}{TERM})*"
CALCULATION = re.compile(rf"{EXPRESSION}{PUNCTUATION}(?:{CITATIONS})?(?:{ASIDE})?")
OPEN_EXPRESSION = re.compile(rf"{EXPRESSION}[,;]?(?:{CITATION}[,;]?)?")
CITED_NUMBER = re.compile(rf"{NUMBER}{PUNCTUATION}{CITATIONS}")
QUALIFIED_VALUE = re.compile(rf"{SCALAR}({CITATION}?){ASIDE}")


def parallel_values(item: str, sibling: str) -> bool:
    """Distinguish a pair of cited values from a factor before a list."""
    # Both labels can be cited before or after their descriptions. Mixed
    # placement can signal a calculation ending in "3 [0], as reported."
    left, right = QUALIFIED_VALUE.match(item), QUALIFIED_VALUE.match(sibling)
    # A comma can also separate citations. Only treat prose as a description.
    if (left and right and bool(left[1]) == bool(right[1])
            and all(re.search(r"[^\W\d_]", SOURCE_MARKER.sub(" ", m[2])) for m in (left, right))):
        return True
    if not CITED_NUMBER.fullmatch(item):
        return False
    if OPEN_EXPRESSION.fullmatch(item):
        return bool(CITED_NUMBER.fullmatch(sibling) or not CALCULATION.fullmatch(sibling))
    # "2\n* 3. [0]" completes the sentence. Only parallel numbers with
    # the same terminal punctuation override that boundary.
    ending = SOURCE_MARKER.sub("", item).rstrip()[-1]
    return bool(CITED_NUMBER.fullmatch(sibling) and SOURCE_MARKER.sub("", sibling).rstrip().endswith(ending))
