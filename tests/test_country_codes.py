"""Two-letter location suffixes: real cases from the slice 1.9 run, plus the collisions."""

import pytest

from jobcopilot.collect.common import country_iso
from jobcopilot.enrich.location import location_to_country
from jobcopilot.enrich.seniority import seniority_from_title


@pytest.mark.parametrize("location, iso", [
    ("New York, NY", "US"),          # was "NY"
    ("London, UK", "GB"),            # was "UK"
    ("Atlanta, GA", "US"),           # state, not Gabon
    ("Wilmington, DE", "US"),        # Delaware, not Germany
    ("Berlin, DE", "DE"),            # a known city resolves by name first
    ("Toronto, ON", "CA"),           # Ontario
    ("San Francisco, CA", "US"),     # known city: California, not Canada
    ("Paris, France", "FR"),
    ("Amsterdam", "NL"),
    ("DE", "DE"),                    # a bare code is a country
    ("UK", "GB"),
    ("Remote, EU", ""),              # EU is not a country
    ("Springfield, ZZ", ""),         # not a code at all
    ("", ""),
    # US and Canadian places named after cities elsewhere: the state or province wins
    ("Dublin, OH", "US"), ("Cambridge, MA", "US"), ("Birmingham, AL", "US"), ("Naples, FL", "US"),
    ("Vancouver, WA", "US"), ("Brisbane, CA", "US"), ("London, ON", "CA"),
    # ...unless the code is the city's own country
    ("Vancouver, BC", "CA"), ("Montreal, QC", "CA"),
    # province or state, then the country
    ("Halifax, NS, CA", "CA"), ("San Francisco, CA, US", "US"), ("US-CA", "US"),
    # "Remote" is not a place, so the code after it is a country
    ("Remote - DE", "DE"), ("Remote (CA)", "CA"), ("Remote (UK)", "GB"), ("Remote - EU", ""),
    ("Remote - US, Ann Arbor, MI", "US"), ("Austin, TX", "US"), ("ZZ", ""),
])
def test_location_to_country(location, iso):
    assert location_to_country(location) == iso


def test_country_iso_only_returns_real_codes():
    assert country_iso("uk") == "GB"
    assert country_iso("FR") == "FR"
    assert country_iso("NY") == ""
    assert country_iso("ZZ") == ""
    assert country_iso("XK") == "XK" and country_iso("EU") == "" and country_iso("ON") == ""


@pytest.mark.parametrize("title, level", [
    ("Account Executive, Early Stage", ""),
    ("Growth-Stage Sales Lead", "senior"),
    ("Stage Manager", ""),
    ("Stage - Business Developer (H/F)", "intern"),
    ("Stagiaire Marketing", "intern"),
    ("Data Analyst Intern", "intern"),
    # cases from the closed duplicate PR #18, kept so they stay covered
    ("Stage - Chargé de mission", "intern"), ("Stage Marketing Digital (H/F)", "intern"),
    ("Account Executive, Early Stage - UK&I", ""), ("Sales Manager, Early Stage", ""),
    ("Investor, Growth Stage", ""), ("Late-Stage Investment Associate", ""),
    ("Senior Account Executive, Early-Stage", "senior"),
])
def test_early_stage_is_not_an_internship(title, level):
    assert seniority_from_title(title) == level
