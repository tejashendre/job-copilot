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
# A requirement line that names the work and not the word experience: "- 5+ years in solutions engineering",
# "3-5 years as a consultant". Only at the start of a line or sentence, and not a company's own age ("10 years in business").
_YEARS_LINE = re.compile(rf"(?:^|[.:;] )\W*(?:[a-z']+:? ){{0,4}}{_NUM}\s?(?:(?:-|–|to)\s?\d{{1,2}}\s?)?\+?\s?(?:years?|yrs?) "
                         r"(?:in|as|of|building|working|combined)\b(?! (?:business|operation|a row|the making|existence|growth))", re.I | re.M)
_NEAR = 70  # characters around the number that must mention experience


# Alternatives inside one line: "2+ years as a strategist OR 2+ years at a startup (alternatively: 5+ years in delivery)".
_ALTERNATIVE = re.compile(r"\balternatively\b|\bor\b[^\n]{0,40}?\d{1,2}\s?\+?\s?(?:(?:-|–|to)\s?\d{1,2}\s?)?(?:years?|yrs?)\b", re.I)


def years_asked(text: str) -> int | None:
    """Largest lower bound of years of experience stated in the text, or None. A line that offers alternatives
    asks for the smallest of them."""
    text = text or ""
    found: list[tuple[int, int]] = []   # (position, years)
    spans: list[tuple[int, int]] = []
    for pattern in _YEARS_PATTERNS:
        for m in pattern.finditer(text):
            if any(s <= m.start() < e for s, e in spans):
                continue
            spans.append((m.start(), m.end()))
            window = text[max(0, m.start() - _NEAR): m.end() + _NEAR]
            if re.search(_EXPERIENCE, window, re.I):
                found.append((m.start(1), int(m.group(1))))
    found += [(m.start(1), int(m.group(1))) for m in _YEARS_LINE.finditer(text)]
    lines: dict[int, list[int]] = {}
    for at, value in found:
        if 0 < value <= MAX_YEARS:
            lines.setdefault(text.rfind("\n", 0, at) + 1, []).append(value)
    best = [min(v) if len(set(v)) > 1 and _ALTERNATIVE.search(text[at:text.find("\n", at) if "\n" in text[at:] else None])
            else max(v) for at, v in lines.items()]
    return max(best, default=None)


# Kinds of hands-on coding demand. Measured on 30 Dec 2026 on 190 whole postings of the APPLY NOW list: 21 named three
# or more (forward-deployed engineers), 95 named none (deployment strategists, consultants).
# The site keeps 1,500 characters and 2 of 3 such demands come later, so this is read when the posting is fetched.
_CODING = [re.compile(p, re.I) for p in (
    r"\b(?:software|full[- ]?stack|back[- ]?end|ml|machine learning|data) (?:engineer(?:ing)?|develop(?:er|ment)) (?:experience|background|role|position)"
    r"|\bexperience (?:as|in) (?:an? )?(?:software|full[- ]?stack|back[- ]?end)\b",
    r"\bcomputer science\b|\bsoftware engineering degree\b",
    r"\bproduction[- ](?:(?:grade|quality|ready) )?(?:code|software)\b|\bcodebases?\b|\bship(?:ping)? code\b|\bwrite (?:[a-z-]+,? ){0,3}code\b",
    r"\b(?:typescript|golang|java|rust|react|node\.?js|kotlin|scala)\b|\bc\+\+",
    r"\b(?:strong|proficien(?:t|cy)|expert(?:ise)?|solid|fluent|deep) (?:[a-z-]+,? ){0,4}(?:python|programming|coding)\b",
)]


def coding_asked(text: str) -> int:
    """How many kinds of hands-on coding demand a posting names, 0 to 5. Orders the list; it never blocks a job."""
    return sum(1 for p in _CODING if p.search(text or ""))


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
# Read in titles only: "Customer Success Manager (Turkish speaking)" is a demand, a mention in the text may not be.
_TITLE_ONLY = {"ar": ["arabic"], "bg": ["bulgarian"], "el": ["greek"], "et": ["estonian"], "he": ["hebrew"], "hr": ["croatian"],
               "hu": ["hungarian"], "ja": ["japanese"], "ko": ["korean"], "lt": ["lithuanian"], "lv": ["latvian"],
               "ro": ["romanian"], "ru": ["russian"], "sk": ["slovak"], "sl": ["slovenian"], "sr": ["serbian"], "th": ["thai"],
               "tr": ["turkish"], "uk": ["ukrainian"], "vi": ["vietnamese"], "zh": ["mandarin", "chinese", "cantonese"],
               "id": ["bahasa"], "ta": ["tamil"], "te": ["telugu"], "kn": ["kannada"], "ml": ["malayalam"], "bn": ["bengali"]}
_LANG_BY_WORD = {w: code for code, words in _LANGUAGES.items() for w in words}
_LANG_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _LANG_BY_WORD), key=len, reverse=True)) + r")\b", re.I)

_TITLE_LANG_BY_WORD = _LANG_BY_WORD | {w: code for code, words in _TITLE_ONLY.items() for w in words}
_TW = "(" + "|".join(sorted(map(re.escape, _TITLE_LANG_BY_WORD), key=len, reverse=True)) + ")"
_TITLE_LANG = [
    re.compile(rf"\b{_TW}[- ]+(?:language |native )?speak(?:ing|ers?)\b", re.I),       # "Dutch speaking", "French Speaker"
    re.compile(rf"\b(?:fluent|native|with|in)(?: (?:fluent|native|excellent|good))? {_TW}\b(?! (?:market|client|customer|compan))", re.I),
    re.compile(rf"\((?:[^()]*[/,&] ?)?{_TW}(?: ?[/,&+][^()]*)?\)", re.I),               # "(German/English)", "(French)"
]


def title_languages(title: str) -> list[str]:
    """["de:fluent"] for a title that names the language the person must work in ("Solutions Consultant
    (Italian-speaking)", "SAP Consultant with German"). A market ("Dutch Market") is not a language demand."""
    found = {_TITLE_LANG_BY_WORD[m.group(1).lower()] for p in _TITLE_LANG for m in p.finditer(title or "")}
    if len(found) == 1 and re.search(r"[/,&+]| and ", title or ""):   # "with German and English": read the pair
        found |= {_TITLE_LANG_BY_WORD[m.group(1).lower()] for m in re.finditer(rf"\b{_TW}\b", title, re.I)}
    return [f"{code}:fluent" for code in sorted(found)]


_LEVELS = [  # (level, pattern); first match in the sentence wins, strongest first
    ("native", r"\b(native|mother[- ]tongue|bilingual|langue maternelle|bilingue|muttersprach\w*|nativo|lengua materna|biling[üu]e)\b"),
    ("fluent", r"\b(fluent|fluency|proficien\w*|courant\w*|fließend|fliessend|verhandlungssicher|fluido|C1|C2|excellent command|excellent communicator|full professional|maîtrise|maitrise|sehr gute)\b"),
    ("professional", r"\b(professional|business[- ]level|working proficiency|good command|B2|upper[- ]intermediate|bon niveau|gute|buen nivel|avanzado)\b"),
    ("basic", r"\b(conversational|basic|intermediate|B1|A1|A2|notions|grundkenntnisse|nociones)\b"),
]
_PLUS = re.compile(
    r"\b(a plus|plus\b|nice to have|bonus|asset|advantage|preferred|desirable|is a benefit|souhaité|serait un plus|atout|"
    r"von vorteil|wünschenswert|idealerweise|ein plus|deseable|se valora|valorable)\b", re.I)
# "... English and German (non-negotiable) - additional languages are a plus": the plus is about other languages
# than the ones named, so it does not soften them.
_OTHER_PLUS = re.compile(r"\b(?:additional|other|further|more|any other) (?:european )?languages?\b[^.;\n]{0,30}?"
                         r"\b(?:plus|bonus|asset|advantage|benefit)\b", re.I)


def required_languages(text: str) -> list[str]:
    """["fr:fluent", ...] for languages a sentence demands at a stated level. A mention without a level,
    or one marked as a plus, is not a requirement and is left out."""
    found: dict[str, str] = {}
    for sentence in re.split(r"(?<=[.!?;\n])\s+|\n+", text or ""):
        sentence = _OTHER_PLUS.sub(" ", sentence)
        langs = {_LANG_BY_WORD[m.group(1).lower()] for m in _LANG_RE.finditer(sentence)}
        if not langs or _PLUS.search(sentence):
            continue
        level = next((name for name, pat in _LEVELS if re.search(pat, sentence, re.I)), "")
        if not level:
            continue
        for code in langs:
            found.setdefault(code, level)
    return [f"{code}:{level}" for code, level in sorted(found.items())]
