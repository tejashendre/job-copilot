"""Salary from posting text: amounts, currency, period, and EUR per year.

A currency marker is required, so bare numbers never count, and the currency must stand as its own
token next to the figure ("iron 50k" is not RON). A figure also needs a pay-period word or a
pay-context word ("salary", "base", "gehalt"...) near it; figures next to money-volume words
("payment volume", "GMV", "budget", "revenue") or with a million/billion suffix are not pay. The one
inference allowed is that a pay-context amount of 15,000 or more with no period is annual. Day and
hour rates keep their period but get no EUR/year figure (working time is unknown).

A figure with "not guaranteed" wording next to it ("up to", "bis zu", "jusqu'à", "hasta", commission,
Provision, OTE, variable, bonus) is not base pay: `parse_salary` skips it and `parse_variable_salary`
returns it, so it fills a separate field and never reaches the visa salary check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ANNUAL_FLOOR = 15_000

_CURRENCIES = {
    "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "£": "GBP", "gbp": "GBP",
    "$": "USD", "usd": "USD", "us$": "USD",
    "chf": "CHF", "fr.": "CHF",
    "sek": "SEK", "nok": "NOK", "dkk": "DKK", "pln": "PLN", "zł": "PLN", "czk": "CZK", "kč": "CZK",
    "huf": "HUF", "ron": "RON", "bgn": "BGN", "isk": "ISK",
    "cad": "CAD", "c$": "CAD", "aud": "AUD", "a$": "AUD", "nzd": "NZD", "sgd": "SGD", "s$": "SGD",
}
_CUR = r"(?<![a-z])(?:€|£|us\$|c\$|a\$|s\$|\$|zł|kč|fr\.|eur(?:os?)?|gbp|usd|chf|sek|nok|dkk|pln|czk|huf|ron|bgn|isk|cad|aud|nzd|sgd)"
_NUM = r"\d{1,3}(?:[.,'’  ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
def _amt(n: str, k: str) -> str:
    return rf"(?P<{n}>{_NUM})\s?(?P<{k}>k\b)?"

_MAG = r"(?!\s?(?:m\b|mn\b|mm\b|b\b|bn\b|mio\b|mrd\b|million|milliard|billion|trillion))"

_SPAN = re.compile(
    rf"(?:(?P<c1>{_CUR})\s?)?" + _amt("a", "ka") + _MAG
    + rf"(?:\s?(?:-|–|\u2014|to|bis|à|a|and|und|et)\s?(?:(?P<c2>{_CUR})\s?)?" + _amt("b", "kb") + r")?"
    + rf"(?:\s?(?P<c3>{_CUR})(?![a-z]))?",
    re.IGNORECASE,
)

_PERIODS = [
    ("hour", r"per hour|hourly|an hour|/\s?h(?:ou)?r\b|/h\b|pro stunde|par heure|por hora|stündlich|l'heure"),
    ("day", r"per day|daily|a day|/\s?day|pro tag|par jour|por d[ií]a|täglich"),
    ("month", r"per month|monthly|a month|/\s?(?:month|mo)\b|pro monat|monatlich|par mois|mensuel|por mes|mensual|al mes|/\s?mois|brut mensuel|per maand|per m[eå]nad"),
    ("year", r"per year|per annum|annual|yearly|a year|p\.?a\.?\b|/\s?(?:year|yr)\b|pro jahr|j[aä]hrlich|im jahr|par an|annuel|/\s?an\b|por a[nñ]o|anual|al a[nñ]o|per jaar|per [aå]r|/\s?[aå]r\b|brutto jahr"),
]

_PAY_CONTEXT = re.compile(
    r"salary|salaries|\bpay\b|\bpaid\b|compensation|remuneration|rémunération|salaire|gehalt|bruttogehalt|"
    r"vergütung|salario|retribuci[oó]n|sueldo|stipendio|\bwage|\bbase\b|\bote\b|on-target|brut\b|brutto|netto|"
    r"gross|\bcomp\b|per\s+(?:hour|day|week|month|year|annum)|\bsalarial|\bloon\b|\blön\b|\blønn\b|"
    r"\bpackage\b|\bbonus\b|\bsalarie\b|\bsalar",
)
_NOT_PAY = re.compile(
    r"volume|\bgmv\b|\btpv\b|revenue|turnover|\barr\b|budget|funding|raised|valuation|invest|"
    r"chiffre d'affaires|\bca\b|levée|umsatz|volumen|facturación|ingresos|transactions|"
    r"payments? processed|assets under|\baum\b|market cap|deal size|ticket",
)

# Wording that makes a figure a ceiling or variable pay, not a guaranteed amount. Read in the text just
# before and just after the figure; a base figure next to such a word is also set aside, which can
# only turn a visa OPEN into CHECK, never the reverse.
_NOT_GUARANTEED = re.compile(
    r"\bup to\b|\bbis zu\b|\bbis\s+(?:max|maximal|maximum)\b|jusqu['’]\s?(?:à|a)\b|\bhasta\b|\bcommissions?\b|"
    r"\bprovision(?:en|s)?\b|\bote\b|\bon[- ]target\b|\bvariable\b|\bvariablen?\b|\bbonus(?:es)?\b|"
    r"\brealistisch\b|\bréalisable\b|\bpotential earnings\b|\bearning potential\b",
    re.IGNORECASE,
)


@dataclass
class Salary:
    min: float
    max: float
    currency: str
    period: str          # year | month | day | hour | ""
    eur_year: float | None
    guaranteed: bool = True   # False: "up to", commission, OTE, bonus or variable wording near the figure


def _to_float(token: str, k: bool) -> float:
    """Amount from "50,000", "50.000", "3.500,50", "90'000", "50 000" or "4200.5"; `k` multiplies by 1000."""
    t = token.replace("\u2019", "'")
    seps = [i for i, c in enumerate(t) if c in ".,"]
    decimal = ""
    if seps:
        last = seps[-1]
        tail = t[last + 1:]
        kinds = {t[i] for i in seps}
        if len(kinds) > 1 or (len(seps) == 1 and len(tail) != 3):
            decimal = tail  # the last separator is the decimal mark
            t = t[:last]
    whole = re.sub(r"[.,' \u00a0]", "", t)
    value = float(f"{whole}.{decimal}" if decimal else whole)
    return value * 1000 if k else value


def _period_near(text: str, start: int, end: int) -> str:
    window = text[max(0, start - 25): end + 45].lower()
    best, best_pos = "", len(window) + 1
    for name, pattern in _PERIODS:
        m = re.search(pattern, window)
        if m and m.start() < best_pos:
            best, best_pos = name, m.start()
    return best


def _context(text: str, start: int, end: int) -> str:
    return text[max(0, start - 40): end + 40].lower()


def parse_salary(text: str, rates: dict[str, float] | None = None) -> Salary | None:
    """First guaranteed (base) salary stated in `text`, or None. `rates` = units of currency per 1 EUR
    (see fx.py)."""
    return next((s for s in _salaries(text, rates) if s.guaranteed), None)


def parse_variable_salary(text: str, rates: dict[str, float] | None = None) -> Salary | None:
    """First figure marked not guaranteed ("up to", commission, OTE...), or None. Never use it for a visa."""
    return next((s for s in _salaries(text, rates) if not s.guaranteed), None)


def _not_guaranteed(text: str, start: int, end: int) -> bool:
    return bool(_NOT_GUARANTEED.search(text[max(0, start - 35): start] + " " + text[end: end + 20]))


def _salaries(text: str, rates: dict[str, float] | None):
    for m in _SPAN.finditer(text or ""):
        cur = m.group("c1") or m.group("c2") or m.group("c3")
        if not cur:
            continue
        try:
            lo = _to_float(m.group("a"), bool(m.group("ka")))
            hi = _to_float(m.group("b"), bool(m.group("kb"))) if m.group("b") else lo
        except ValueError:
            continue
        if m.group("b") and not m.group("kb") and m.group("ka") and hi < 1000:
            hi *= 1000  # "50k - 70" style
        if hi < lo:
            lo, hi = hi, lo
        window = _context(text, m.start(), m.end())
        if _NOT_PAY.search(window):
            continue  # a payment volume, revenue or budget, not pay
        period = _period_near(text, m.start(), m.end())
        if not period and not _PAY_CONTEXT.search(window):
            continue  # no pay-period or pay-context word near the figure
        if not period and lo >= ANNUAL_FLOOR:
            period = "year"
        currency = _CURRENCIES[cur.lower()]
        factor = {"year": 1, "month": 12}.get(period)
        eur = None
        if factor and rates and currency in rates:
            eur = round((lo + hi) / 2 * factor / rates[currency], 2)
        if not period and not eur and lo < 100:
            continue  # a stray small number next to a currency sign, not a pay figure
        yield Salary(lo, hi, currency, period, eur, guaranteed=not _not_guaranteed(text, m.start(), m.end()))
