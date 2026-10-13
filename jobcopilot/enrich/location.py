"""Location text to ISO 3166-1 alpha-2, beyond the adapters' English country-name map.

Order: the adapters' map first ("Berlin, Germany"), then native and extra country names, then a
city table for city-only strings ("Paris", "Dublin"). A city that exists in several countries is
left out on purpose: unknown stays "".
A bare two-letter part counts only when it is a real ISO code and not the state of "City, ST".
"""

from __future__ import annotations

import re
import unicodedata

from jobcopilot.collect.common import ISO_ALPHA2, country_from_location, country_iso

_EXTRA_COUNTRIES = {
    # the European codes the adapters' map lacks
    "albania": "AL", "shqipëria": "AL", "shqiperia": "AL",
    "andorra": "AD",
    "bosnia and herzegovina": "BA", "bosnia": "BA", "bosnia & herzegovina": "BA", "bosna i hercegovina": "BA",
    "liechtenstein": "LI",
    "monaco": "MC",
    "moldova": "MD", "republic of moldova": "MD",
    "montenegro": "ME", "crna gora": "ME",
    "north macedonia": "MK", "macedonia": "MK", "severna makedonija": "MK",
    "serbia": "RS", "srbija": "RS",
    "san marino": "SM",
    "ukraine": "UA", "україна": "UA",
    "kosovo": "XK", "kosova": "XK",
    # native names
    "deutschland": "DE", "österreich": "AT", "osterreich": "AT", "schweiz": "CH", "suisse": "CH",
    "svizzera": "CH", "belgië": "BE", "belgique": "BE", "nederland": "NL", "españa": "ES",
    "italia": "IT", "sverige": "SE", "danmark": "DK", "norge": "NO",
    "suomi": "FI", "polska": "PL", "česko": "CZ", "česká republika": "CZ", "slovensko": "SK",
    "magyarország": "HU", "românia": "RO", "ελλάδα": "GR", "greece": "GR", "hrvatska": "HR",
    "slovenija": "SI", "lietuva": "LT", "latvija": "LV", "eesti": "EE", "éire": "IE",
    "luxemburg": "LU", "lëtzebuerg": "LU", "ísland": "IS", "българия": "BG", "bulgaria": "BG",
    "royaume-uni": "GB", "vereinigtes königreich": "GB", "reino unido": "GB", "regno unito": "GB",
    "états-unis": "US", "etats-unis": "US", "vereinigte staaten": "US", "estados unidos": "US",
    "pays-bas": "NL", "niederlande": "NL", "países bajos": "NL", "allemagne": "DE", "alemania": "DE",
    "francia": "FR", "frankreich": "FR", "irlande": "IE", "irland": "IE", "irlanda": "IE",
    "suède": "SE", "schweden": "SE", "suecia": "SE", "portogallo": "PT", "türkiye": "TR", "turkey": "TR",
}

# Cities that belong to one country only in the postings this system reads.
_CITIES = {
    "AT": ["vienna", "wien", "graz", "linz", "salzburg", "innsbruck"],
    "BE": ["brussels", "bruxelles", "brussel", "antwerp", "antwerpen", "ghent", "gent", "leuven"],
    "BG": ["sofia", "plovdiv", "varna"],
    "CH": ["zurich", "zürich", "geneva", "genève", "geneve", "basel", "bern", "lausanne", "zug"],
    "CZ": ["prague", "praha", "brno", "ostrava"],
    "DE": ["berlin", "munich", "münchen", "munchen", "hamburg", "frankfurt", "cologne", "köln", "koln",
           "stuttgart", "düsseldorf", "dusseldorf", "leipzig", "dresden", "nuremberg", "nürnberg", "hannover"],
    "DK": ["copenhagen", "københavn", "kobenhavn", "aarhus", "odense"],
    "EE": ["tallinn", "tartu"],
    "ES": ["madrid", "barcelona", "valencia", "seville", "sevilla", "malaga", "málaga", "bilbao"],
    "FI": ["helsinki", "espoo", "tampere", "oulu"],
    "FR": ["paris", "lyon", "marseille", "toulouse", "nantes", "bordeaux", "lille", "nice", "strasbourg"],
    "GB": ["london", "manchester", "edinburgh", "glasgow", "bristol", "leeds", "cambridge", "oxford",
           "birmingham", "belfast", "cardiff"],
    "GR": ["athens", "athína", "thessaloniki"],
    "HR": ["zagreb", "split"],
    "HU": ["budapest"],
    "IE": ["dublin", "cork", "galway", "limerick"],
    "IT": ["rome", "roma", "milan", "milano", "turin", "torino", "bologna", "florence", "firenze", "naples", "napoli"],
    "LT": ["vilnius", "kaunas"],
    "LU": ["luxembourg city"],
    "LV": ["riga", "rīga"],
    "NL": ["amsterdam", "rotterdam", "the hague", "den haag", "utrecht", "eindhoven", "delft", "groningen"],
    "NO": ["oslo", "bergen", "trondheim", "stavanger"],
    "PL": ["warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław", "gdansk", "gdańsk", "poznan", "poznań"],
    "PT": ["lisbon", "lisboa", "porto"],
    "RO": ["bucharest", "bucurești", "bucuresti", "cluj-napoca", "cluj", "timișoara", "timisoara"],
    "RS": ["belgrade", "beograd", "novi sad"],
    "SE": ["stockholm", "gothenburg", "göteborg", "goteborg", "malmö", "malmo", "uppsala"],
    "SI": ["ljubljana", "maribor"],
    "SK": ["bratislava", "košice", "kosice"],
    "UA": ["kyiv", "kiev", "lviv", "kharkiv"],
    "US": ["new york", "san francisco", "seattle", "boston", "austin", "chicago", "los angeles"],
    "CA": ["toronto", "vancouver", "montreal", "montréal", "ottawa", "calgary"],
    "AU": ["sydney", "melbourne", "brisbane", "perth"],
    "NZ": ["auckland", "wellington"],
    "SG": ["singapore"],
}
_CITY = {c: iso for iso, cities in _CITIES.items() for c in cities}

# Two-letter US state (and DC) and Canadian province codes: "City, ST" in North American postings.
_US_STATES = frozenset("""
AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY
NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY
""".split())
_CA_PROVINCES = frozenset("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())
_US_CA_SUBDIVISIONS = _US_STATES | _CA_PROVINCES
_SUBDIVISION_COUNTRY = {**{c: "US" for c in _US_STATES}, **{c: "CA" for c in _CA_PROVINCES}}


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold().strip()


def _lookup(token: str) -> str:
    key = _fold(token)
    return country_iso(token) or _EXTRA_COUNTRIES.get(key, "") or _CITY.get(key, "")


def location_to_country(location: str) -> str:
    """ISO alpha-2 from a free-text location; "" when not clear."""
    loc = (location or "").strip()
    if not loc:
        return ""
    direct = country_from_location(loc)
    if direct:
        return direct
    pieces = re.split(r"([,/;|()–-]\s*|\s-\s)", loc)
    # (separator before, text) for each non-empty part
    parts = [(pieces[k - 1].strip() if k else "", pieces[k].strip())
             for k in range(0, len(pieces), 2) if pieces[k].strip()]
    slots = {i for i in range(len(parts)) if _state_slot(parts, i)}
    # A state code ("Cambridge, MA") or a code that is no country ("640-RS-FL-Miromar") places the job
    # in the US or Canada: a city table match elsewhere ("Cambridge" is GB) is then a namesake.
    allowed = {_SUBDIVISION_COUNTRY[c] for i, (_, t) in enumerate(parts)
               if (c := t.upper()) in _US_CA_SUBDIVISIONS and (i in slots or c not in ISO_ALPHA2)}
    # last part first ("Paris, France" ends in the country), then every part from the right
    for i in range(len(parts) - 1, -1, -1):
        if i in slots:
            continue
        iso = _lookup(parts[i][1])
        if iso and (not allowed or iso in allowed):
            return iso
    return ""


def _state_slot(parts: list[tuple[str, str]], i: int) -> bool:
    """True when part i reads as a US state or Canadian province code: the ST of "City, ST", or
    the CA of "US-CA". Then a clash with an ISO code ("Boulder, CO", "Atlanta, GA") is not taken
    as the country. A code after a state code ("Halifax, NS, CA") is the country again."""
    sep, code = parts[i][0], parts[i][1].upper()
    if code not in _US_CA_SUBDIVISIONS:
        return False
    prev = parts[i - 1][1].upper() if i else ""
    if prev in ("US", "USA"):
        return True
    return sep == "," and prev not in _US_CA_SUBDIVISIONS
