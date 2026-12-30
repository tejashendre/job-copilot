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
    # Countries outside the markets. Unknown used to stay empty, and an empty country passes S0: on
    # 14 Nov 2026, 771 of 3,000 published jobs were Hong Kong, Taipei, Manila and the like.
    "hong kong": "HK", "taiwan": "TW", "china": "CN", "japan": "JP", "korea": "KR", "south korea": "KR",
    "republic of korea": "KR", "philippines": "PH", "thailand": "TH", "indonesia": "ID", "malaysia": "MY",
    "vietnam": "VN", "viet nam": "VN", "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK",
    "mexico": "MX", "méxico": "MX", "colombia": "CO", "brazil": "BR", "brasil": "BR", "argentina": "AR",
    "chile": "CL", "peru": "PE", "costa rica": "CR",
    "united arab emirates": "AE", "uae": "AE", "saudi arabia": "SA", "qatar": "QA", "israel": "IL",
    "egypt": "EG", "south africa": "ZA", "nigeria": "NG", "kenya": "KE",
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
    # outside the markets (see _EXTRA_COUNTRIES)
    "IN": ["bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "chennai", "gurgaon", "gurugram", "noida",
           "new delhi", "delhi", "kolkata", "ahmedabad"],
    "JP": ["tokyo", "osaka"], "KR": ["seoul"], "TW": ["taipei"], "CN": ["shanghai", "beijing", "shenzhen"],
    "PH": ["manila", "pasig", "makati", "cebu"], "TH": ["bangkok"], "ID": ["jakarta"], "MY": ["kuala lumpur"],
    "VN": ["ho chi minh city", "hanoi"], "MX": ["mexico city", "guadalajara", "monterrey"],
    "CO": ["bogota", "bogotá", "medellin", "medellín"], "BR": ["são paulo", "sao paulo", "rio de janeiro"],
    "AR": ["buenos aires"], "AE": ["dubai", "abu dhabi"], "IL": ["tel aviv"], "SA": ["riyadh"],
    "ZA": ["cape town", "johannesburg", "sandton"], "EG": ["cairo"],
}
_CITY = {c: iso for iso, cities in _CITIES.items() for c in cities}


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold().strip()


# Two-letter suffixes that name a US state or Canadian province ("New York, NY", "Toronto, ON").
_US_STATES = frozenset("""AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT
NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY""".split())
_CA_PROVINCES = frozenset("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())


def _lookup(token: str) -> str:
    """Country or city names only. Two-letter codes are handled by _code, after names."""
    key = _fold(token)
    if len(token.strip()) <= 2:
        return ""
    return country_iso(token) or _EXTRA_COUNTRIES.get(key, "") or _CITY.get(key, "")


def _code(token: str, *, after_place: bool) -> str:
    """A two-letter token. After a place name ("City, XX") a US state or Canadian province code
    wins over the country it collides with: "Wilmington, DE" is Delaware, "Toronto, ON" Ontario.
    A city we know is resolved by name before this runs, so "Berlin, DE" stays Germany."""
    t = token.strip().upper()
    if len(t) != 2 or not t.isalpha():
        return ""
    if after_place and t in _US_STATES:
        return "US"
    if after_place and t in _CA_PROVINCES:
        return "CA"
    return country_iso(t)


# Words that stand where a place would, but are not one ("Remote - DE", "Remote (CA)").
_PLACEHOLDERS = frozenset({"remote", "hybrid", "anywhere", "home", "home office", "home-based",
                           "work from home", "wfh", "flexible", "on-site", "onsite"})


def _name_country(parts: list[str]) -> str:
    """Country from a country or city name, last part first."""
    for part in reversed(parts):
        iso = _lookup(part)
        if iso:
            return iso
    return ""


def location_to_country(location: str) -> str:
    """ISO alpha-2 from a free-text location; "" when not clear."""
    loc = (location or "").strip()
    if not loc:
        return ""
    parts = [p.strip() for p in re.split(r"[,/;|()–-]\s*|\s-\s", loc) if p.strip()]
    last = parts[-1].upper() if parts else ""
    two_letter = len(last) == 2 and last.isalpha()
    if two_letter and len(parts) > 1:
        before = parts[-2]
        # "Halifax, NS, CA" and "San Francisco, CA, US": province or state, then the country.
        if last in ("US", "CA") and before.upper() in (_US_STATES | _CA_PROVINCES) and len(before) == 2:
            return last
        place = before.casefold() not in _PLACEHOLDERS
        if place and (last in _US_STATES or last in _CA_PROVINCES):
            # A US state or Canadian province code beats a city name from elsewhere:
            # "Dublin, OH" is Ohio, not Ireland. Unless the code is the city's own country:
            # "Berlin, DE" stays Germany, "Vancouver, CA" stays Canada.
            named = _name_country(parts[:-1])
            if named and named == country_iso(last):
                return named
            return "US" if last in _US_STATES else "CA"
    direct = country_from_location(loc)
    if direct:
        return direct
    named = _name_country(parts)
    if named:
        return named
    # then two-letter codes, from the right ("London, UK", "DE")
    for i in range(len(parts) - 1, -1, -1):
        after_place = i > 0 and parts[i - 1].casefold() not in _PLACEHOLDERS
        iso = _code(parts[i], after_place=after_place)
        if iso:
            return iso
    return ""
