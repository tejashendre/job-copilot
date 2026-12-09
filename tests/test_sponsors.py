"""Offline tests for slice 1.5: name matcher, register parsing, flagging, discovery, CLI wiring."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from jobcopilot.models import Company
from jobcopilot.registry import sponsors as sp
from jobcopilot.registry.store import read_companies, write_companies

FIX = Path(__file__).parent / "fixtures" / "sponsors"
UK_TEXT = (FIX / "uk_register_sample.csv").read_text(encoding="utf-8")
NL_HTML = (FIX / "nl_register_sample.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("raw,expected", [
    ("Datadog UK Ltd", "datadog"),
    ("Mistral AI SAS", "mistral ai"),
    ("Adyen N.V.", "adyen"),
    ("10X Genomics B.V.", "10x genomics"),
    ("The Foo Group Limited", "foo"),
    ("Société Générale S.A.", "societe generale"),
    ("Ben & Jerry's Holdings", "ben and jerry s"),
    ("Ltd", ""),
])
def test_normalise(raw, expected):
    assert sp.normalise(raw) == expected


def test_uk_parse_keeps_worker_licences_once_and_drops_temporary():
    names = sp.parse_uk_csv(UK_TEXT)
    assert "Datadog Ireland Limited" in names and names.count("Monzo Bank Ltd") == 1
    assert "Care Home (Temporary) Ltd" not in names


def test_nl_parse_unquotes_names():
    names = sp.parse_nl_html(NL_HTML)
    assert '"Aa-Dee" Machinefabriek en Staalbouw Nederland B.V.' in names
    assert "Booking.com B.V." in names and len(names) == 7


def test_matcher_exact_legal_suffix_trading_as_and_fuzzy():
    idx = sp.NameIndex(sp.parse_uk_csv(UK_TEXT))
    assert idx.match("Datadog Ireland") == "Datadog Ireland Limited"
    assert idx.match("Deliveroo") == "Roofoods Ltd t/a Deliveroo"      # trading-as alias
    assert idx.match("Monzo Bank") == "Monzo Bank Ltd"
    assert idx.match("Datadog Irelend") == "Datadog Ireland Limited"   # one-letter slip, fuzzy
    assert idx.match("Mistral AI") == "Mistral AI UK Limited"


def test_matcher_rejects_look_alikes_and_short_names():
    idx = sp.NameIndex(["Mistral AI UK Limited", "Ab Ltd", "Monzo Bank Ltd"])
    assert idx.match("Mistral Care Homes") is None
    assert idx.match("Monzo Pension Fund") is None
    assert idx.match("Aa") is None and idx.match("Abb") is None        # short: exact only
    assert idx.match("") is None


def test_apply_flags_sets_and_clears_only_loaded_registers():
    cos = [Company(slug="a:1", name="Monzo Bank", ats="a", board="1", sponsor_nl=True),
           Company(slug="a:2", name="Adyen", ats="a", board="2", sponsor_uk=True),
           Company(slug="a:3", name="Unknown Startup", ats="a", board="3")]
    counts = sp.apply_flags(cos, sp.NameIndex(sp.parse_uk_csv(UK_TEXT)), None)
    assert counts == {"uk": 1, "nl": 0}
    assert [c.sponsor_uk for c in cos] == [True, False, False]
    assert cos[0].sponsor_nl is True                                   # NL not loaded: untouched


def test_unmatched_lists_register_names_without_a_company():
    cos = [Company(slug="a:1", name="Monzo Bank", ats="a", board="1")]
    out = sp.unmatched(sp.parse_uk_csv(UK_TEXT), cos)
    assert "Monzo Bank Ltd" not in out and "Datadog Ireland Limited" in out


def test_discover_adds_verified_boards_with_register_provenance():
    with httpx.Client() as client, respx.mock:
        respx.get(url__regex=r"https://boards-api\.greenhouse\.io/v1/boards/datadog/jobs.*").mock(
            return_value=httpx.Response(200, json={"jobs": [{
                "id": 1, "title": "Engineer", "absolute_url": "https://x/1",
                "location": {"name": "London"}, "updated_at": "2026-10-01T00:00:00Z"}]}))
        respx.get(url__regex=r".*").mock(return_value=httpx.Response(404))
        found = sp.discover(["Datadog UK Ltd", "Nobody At All Ltd"], "uk_register", "GB",
                            client, known=set(), limit=10)
    assert [c.slug for c in found] == ["greenhouse:datadog"]
    c = found[0]
    assert (c.found_via, c.sponsor_uk, c.sponsor_nl, c.country_hq) == ("uk_register", True, False, "GB")
    assert c.name == "Datadog UK Ltd"


def test_discover_respects_limit_and_known():
    with httpx.Client() as client, respx.mock:
        route = respx.get(url__regex=r".*").mock(return_value=httpx.Response(404))
        assert sp.discover(["A Company"], "nl_register", "NL", client, set(), limit=0) == []
        assert route.call_count == 0


def test_build_end_to_end_offline(tmp_path):
    path = tmp_path / "companies.csv"
    write_companies(path, [Company(slug="lever:monzo", name="Monzo Bank", ats="lever", board="monzo"),
                           Company(slug="ashby:adyen", name="Adyen", ats="ashby", board="adyen")])
    with httpx.Client() as client:
        out = sp.build(path, discover_limit=0, uk_text=UK_TEXT, nl_html=NL_HTML, client=client)
    assert out["matched_uk"] == 1 and out["matched_nl"] == 1 and out["registry_size"] == 2
    by = {c.slug: c for c in read_companies(path)}
    assert by["lever:monzo"].sponsor_uk and not by["lever:monzo"].sponsor_nl
    assert by["ashby:adyen"].sponsor_nl and not by["ashby:adyen"].sponsor_uk


def test_fetch_uk_follows_the_csv_link_and_failure_is_not_fatal():
    csv_url = "https://assets.publishing.service.gov.uk/media/abc/register.csv"
    with httpx.Client() as client, respx.mock:
        respx.get(sp.UK_PAGE).mock(return_value=httpx.Response(200, text=f'<a href="{csv_url}">csv</a>'))
        respx.get(csv_url).mock(return_value=httpx.Response(200, text=UK_TEXT))
        assert "Monzo Bank Ltd" in sp.fetch_uk(client)
    with httpx.Client() as client, respx.mock:
        respx.get(sp.UK_PAGE).mock(return_value=httpx.Response(503))
        assert sp._safe(sp.fetch_uk, client, "uk") == []


def test_cli_sponsors_needs_a_registry(tmp_path, capsys):
    from jobcopilot.cli import main
    assert main(["sponsors", "--data-dir", str(tmp_path)]) == 1


# ---- per-job evidence: the saved snapshot and the licence lookup (offline, saved fixtures)

def _snapshot():
    from jobcopilot.registry import sponsors as sp

    uk = (FIX / "uk_register_sample.csv").read_text(encoding="utf-8")
    nl = (FIX / "nl_register_sample.html").read_text(encoding="utf-8")
    return {"GB": {"register": "UK register of licensed sponsors (workers)", "source": "x", "page": sp.UK_PAGE,
                   "published": "2026-12-08", "read": "2026-12-09", "rows": sp.uk_rows(uk)},
            "NL": {"register": "IND public register of recognised sponsors (work)", "source": sp.NL_URL,
                   "page": sp.NL_URL, "published": "", "read": "2026-12-09", "rows": sp.nl_rows(nl)}}


def test_uk_rows_keep_town_and_every_worker_route_skilled_worker_first():
    rows = {r["name"]: r for r in _snapshot()["GB"]["rows"]}
    assert rows["Monzo Bank Ltd"]["route"].startswith("Skilled Worker; ")
    assert rows["Mistral AI UK Limited"]["town"] == "London"
    assert "Care Home (Temporary) Ltd" not in rows                     # temporary-worker licence only


def test_nl_rows_keep_the_kvk_number():
    rows = {r["name"]: r for r in _snapshot()["NL"]["rows"]}
    assert rows["Adyen N.V."]["kvk"] == "34259528"


def test_licence_lookup_gives_the_register_entry_with_its_strength(tmp_path):
    import json

    from jobcopilot.registry import sponsors as sp

    path = tmp_path / sp.SNAPSHOT_NAME
    sp.save_snapshot(path, _snapshot())
    regs = sp.Registers.load(path)
    lic = regs.licence("Deliveroo", "GB")
    assert lic["entry"] == "Roofoods Ltd t/a Deliveroo" and lic["strength"] == "exact"
    assert lic["published"] == "2026-12-08" and lic["source"] == sp.UK_PAGE and "London" in lic["detail"]
    assert regs.licence("Monzo Bank", "GB")["strength"] == "exact"
    assert regs.licence("Adyen", "NL")["strength"] == "short name" and "KVK 34259528" in regs.licence("Adyen", "NL")["detail"]
    assert regs.licence("Adyen", "DE") is None                        # no register for that country
    assert regs.licence("Unknown Startup", "GB") is None              # a miss is not proof of no licence
    assert sp.Registers.load(tmp_path / "missing.json") is None
    assert json.loads(path.read_text(encoding="utf-8"))["GB"]["rows"]
