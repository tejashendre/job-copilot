"""Location text to ISO 3166-1 alpha-2, beyond the adapters' English country-name map.

Order: the adapters' map first ("Berlin, Germany"), then native and extra country names, then a
city table for city-only strings ("Paris", "Dublin"). A city that exists in several countries is
left out on purpose: unknown stays "".
"""

from __future__ import annotations

import re
import unicodedata

from jobcopilot.collect.common import country_from_location, country_iso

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
    parts = [p.strip() for p in re.split(r"[,/;|()–-]\s*|\s-\s", loc) if p.strip()]
    # last part first ("Paris, France" ends in the country), then every part from the right
    for part in reversed(parts):
        iso = _lookup(part)
        if iso:
            return iso
    return ""
