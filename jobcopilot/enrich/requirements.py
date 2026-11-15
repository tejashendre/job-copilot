"""What a posting asks for: years of experience and required languages with level.

These are signals for ranking and for the one hard rule about required languages. Nothing here
blocks a job: `years_asked` is information, and languages marked as a plus are not returned.
Patterns cover English, French, German and Spanish.
"""

from __future__ import annotations

import re

MAX_YEARS = 15   # above this the figure is the employer talking about itself ("over 25 years of experience")

_YEARS_WORD = r"(?:years?|yrs?|ans?|années?|jahre?n?|años?|anos?)"
_NUM = r"(\d{1,2})"
_EXPERIENCE = r"(?:experience|expérience|erfahrung|berufserfahrung|experiencia|exp\b|expertise)"
_YEARS_PATTERNS = [
    # "3-5 years", "3 to 5 years", "3 à 5 ans", "3 bis 5 Jahre": the lower bound is what is asked
    re.compile(rf"{_NUM}\s?(?:-|–|to|à|a|bis)\s?\d{{1,2}}\s?\+?\s?{_YEARS_WORD}", re.I),
    # "5+ years", "at least 3 years", "minimum of 2 years", "mindestens 3 Jahre", "5 ans"
    re.compile(rf"{_NUM}\s?\+?\s?{_YEARS_WORD}", re.I),
]
_NEAR = 70  # characters around the number that must mention experience


def years_asked(text: str) -> int | None:
    """Largest lower bound of years of experience stated in the text, or None."""
    best: int | None = None
    spans: list[tuple[int, int]] = []
    for pattern in _YEARS_PATTERNS:
        for m in pattern.finditer(text or ""):
            if any(s <= m.start() < e for s, e in spans):
                continue
            spans.append((m.start(), m.end()))
            window = text[max(0, m.start() - _NEAR): m.end() + _NEAR]
            if not re.search(_EXPERIENCE, window, re.I):
                continue
            value = int(m.group(1))
            if 0 < value <= MAX_YEARS:
                best = value if best is None else max(best, value)
    return best


_LANGUAGES = {
    "en": ["english", "anglais", "englisch", "inglés", "ingles"],
    "fr": ["french", "français", "francais", "französisch", "franzosisch", "francés", "frances", "francese"],
    "de": ["german", "allemand", "deutsch", "alemán", "aleman", "tedesco"],
    "es": ["spanish", "espagnol", "spanisch", "español", "espanol", "castellano"],
    "it": ["italian", "italien", "italienisch", "italiano"],
    "nl": ["dutch", "néerlandais", "neerlandais", "niederländisch", "nederlands", "neerlandés"],
    "pt": ["portuguese", "portugais", "portugiesisch", "portugués", "portugues", "português"],
    "sv": ["swedish", "suédois", "schwedisch", "svenska"],
    "da": ["danish", "danois", "dänisch", "dansk"],
    "no": ["norwegian", "norvégien", "norwegisch", "norsk"],
    "fi": ["finnish", "finnois", "finnisch", "suomi"],
    "pl": ["polish", "polonais", "polnisch", "polski"],
    "cs": ["czech", "tchèque", "tschechisch"],
}
_LANG_BY_WORD = {w: code for code, words in _LANGUAGES.items() for w in words}
_LANG_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _LANG_BY_WORD), key=len, reverse=True)) + r")\b", re.I)

_LEVELS = [  # (level, pattern); first match in the sentence wins, strongest first
    ("native", r"\b(native|mother[- ]tongue|bilingual|langue maternelle|bilingue|muttersprach\w*|nativo|lengua materna|biling[üu]e)\b"),
    ("fluent", r"\b(fluent|fluency|proficien\w*|courant\w*|fließend|fliessend|verhandlungssicher|fluido|C1|C2|excellent command|full professional|maîtrise|maitrise|sehr gute)\b"),
    ("professional", r"\b(professional|business[- ]level|working proficiency|good command|B2|upper[- ]intermediate|bon niveau|gute|buen nivel|avanzado)\b"),
    ("basic", r"\b(conversational|basic|intermediate|B1|A1|A2|notions|grundkenntnisse|nociones)\b"),
]
_PLUS = re.compile(
    r"\b(a plus|plus\b|nice to have|bonus|asset|advantage|preferred|desirable|is a benefit|souhaité|serait un plus|atout|"
    r"von vorteil|wünschenswert|idealerweise|ein plus|deseable|se valora|valorable)\b", re.I)


def required_languages(text: str) -> list[str]:
    """["fr:fluent", ...] for languages a sentence demands at a stated level. A mention without a level,
    or one marked as a plus, is not a requirement and is left out."""
    found: dict[str, str] = {}
    for sentence in re.split(r"(?<=[.!?;\n])\s+|\n+", text or ""):
        langs = {_LANG_BY_WORD[m.group(1).lower()] for m in _LANG_RE.finditer(sentence)}
        if not langs or _PLUS.search(sentence):
            continue
        level = next((name for name, pat in _LEVELS if re.search(pat, sentence, re.I)), "")
        if not level:
            continue
        for code in langs:
            found.setdefault(code, level)
    return [f"{code}:{level}" for code, level in sorted(found.items())]
