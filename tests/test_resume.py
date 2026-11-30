"""Per-job resume tailoring: truthful by construction (nothing reworded, every number sourced), one page."""

import re
import shutil

import pytest

from jobcopilot import config
from jobcopilot.apply import resume as rs
from jobcopilot.shortlist.rules import Rules, assess

CFG = rs.load()
PROFILE = config.target_profile()
WEIGHTS = {g: float(s.get("weight", 1)) for g, s in PROFILE["desired_work"].items()}


def _all_text(cfg=CFG) -> list[str]:
    out = [cfg["header"]["name"]] + [c[0] for c in cfg["header"]["contact"]]
    for v in cfg["variants"].values():
        out += [v["headline"], v["summary"]]
    for sec in cfg["sections"].values():
        for e in sec["entries"]:
            out += [e.get("heading", ""), e.get("meta", ""), e.get("line", "")]
            out += [b["text"] for b in e.get("bullets") or []]
    out += [line["text"] for line in cfg["skills"]["lines"]]
    out += [line["left"] for line in cfg["education"]["lines"]]
    return out


def _bullets(cfg=CFG) -> list[str]:
    return [b["text"] for sec in cfg["sections"].values() for e in sec["entries"] for b in e.get("bullets") or []]


def test_every_number_in_the_resume_source_is_in_the_profile_or_the_master_resume():
    sources = ((config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
               + rs.MASTER.read_text(encoding="utf-8")).replace(",", "")
    for text in _all_text():
        for n in re.findall(r"\d[\d,.]*\d|\d", text):
            assert n.replace(",", "") in sources, f"{n!r} in {text[:60]!r} is not in the profile or master resume"


def test_no_em_dash_anywhere():
    assert "\u2014" not in (config.CONFIG_DIR / "resume.yaml").read_text(encoding="utf-8")
    t, source = rs.tailor({"title": "AI Deployment Strategist"}, {})
    assert "\u2014" not in source


@pytest.mark.parametrize("title, variant", [
    ("Forward Deployed Engineer - Paris", "forward_deployed"),
    ("Applied AI Engineer, Startups", "forward_deployed"),
    ("Associate AI Deployment Strategist", "deployment_strategist"),
    ("Applied Value Engineer", "deployment_strategist"),
    ("Solution Consultant - London", "solutions_consultant"),
    ("Implementation Manager", "solutions_consultant"),
    ("AI Transformation Analyst", "transformation"),
    ("Business Transformation Advisory - Paris", "transformation"),
    ("Chief Happiness Officer", "deployment_strategist"),   # no phrase: the default
])
def test_the_portrayal_follows_the_job_title(title, variant):
    assert rs.pick_variant(title, CFG) == variant


def test_every_line_on_the_page_is_a_config_line_never_reworded():
    t, source = rs.tailor({"title": "Associate AI Deployment Strategist"},
                          {"ai_adoption": 2, "customer_discovery": 2, "value_roi": 1})
    allowed = {rs.tex(b) for b in _bullets()}
    items = [line.strip()[len(r"\item "):] for line in source.splitlines() if line.strip().startswith(r"\item")]
    assert items and all(i in allowed for i in items)
    assert rs.tex(CFG["variants"]["deployment_strategist"]["summary"]) in source
    assert rs.tex(CFG["variants"]["deployment_strategist"]["headline"]) in source


def test_matched_work_moves_bullets_up_and_minimums_hold():
    matched = {"testing_oversight": 2}
    t = rs.select(CFG, "forward_deployed", matched, WEIGHTS, max_bullets=10)
    assert len(t.kept) == 10
    tight = rs.select(CFG, "forward_deployed", matched, WEIGHTS, max_bullets=1)
    assert len(tight.kept) == 9                            # the entries' minimums win over a smaller budget
    jc = t.bullets_for("systems", 0)                       # testing evidence ranks first
    assert len(jc) >= 2 and "1,064 tests passed" in jc[0].text
    for section, sec in CFG["sections"].items():
        if section not in t.order:
            continue
        for e, entry in enumerate(sec["entries"]):
            if entry.get("bullets"):
                assert len(t.bullets_for(section, e)) >= min(entry.get("min", 1), len(entry["bullets"]))


def test_dropping_never_goes_below_an_entry_minimum():
    t = rs.select(CFG, "transformation", {}, WEIGHTS)
    while rs.drop_one(t, CFG):
        pass
    for section, sec in CFG["sections"].items():
        if section in t.order:
            for e, entry in enumerate(sec["entries"]):
                if entry.get("bullets"):
                    assert len(t.bullets_for(section, e)) == min(entry.get("min", 1), len(entry["bullets"]))


def test_section_order_follows_the_variant():
    _, fde = rs.tailor({"title": "Forward Deployed Engineer"}, {})
    _, sol = rs.tailor({"title": "Solutions Consultant"}, {})
    assert fde.index("Selected AI Systems") < fde.index("Professional Experience")
    assert sol.index("Professional Experience") < sol.index("Selected AI Systems")
    assert "Consulting Projects" not in fde        # the team project is only in the transformation portrayal


def test_latex_special_characters_are_escaped():
    assert rs.tex("M&A at 99-100% for $800M+ #1 a_b") == r"M\&A at 99--100\% for \$800M+ \#1 a\_b"
    assert rs.tex("**bold** • x | y") == r"\textbf{bold} \textbullet{} x \textbar{} y"


def test_without_latex_the_tex_is_still_written(tmp_path, monkeypatch):
    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    t, source = rs.tailor({"title": "AI Transformation Analyst"}, {}, out_dir=tmp_path)
    assert (tmp_path / "Resume.tex").read_text(encoding="utf-8") == source
    assert t.pages is None and "pdflatex is not installed" in t.note


def test_page_count_is_read_from_the_latex_log():
    assert rs._pages("Output written on Resume.pdf (1 page, 61234 bytes).") == 1
    assert rs._pages("Output written on\nResume.pdf (2 pages, 9 bytes).") == 2
    assert rs._pages("no output") is None


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="needs pdflatex")
@pytest.mark.parametrize("variant", list(CFG["variants"]))
def test_every_portrayal_compiles_to_one_page(tmp_path, variant):
    rules = Rules(PROFILE, config.portfolio())
    every = " ".join(p for g in PROFILE["desired_work"].values() for p in g["phrases"])  # matches every group
    job = {"id": "x", "title": "Preview", "description": every}
    t, _ = rs.tailor(job, assess(job, rules, "unknown").groups, out_dir=tmp_path, variant=variant)
    assert t.pages == 1 and (tmp_path / "Resume.pdf").exists()


def test_cli_preview_writes_the_tex(tmp_path, capsys, monkeypatch):
    from jobcopilot import cli

    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    assert cli.main(["resume", "--title", "Forward Deployed Strategist", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "preview" / "Resume.tex").exists()
    assert "forward_deployed" in capsys.readouterr().out


@pytest.mark.parametrize("family,narrative,variant", [
    ("F1", "A", "deployment_strategist"), ("F2", "A", "deployment_strategist"),
    ("F3", "B", "transformation"), ("F4", "B", "transformation"),
    ("F5", "C", "research_analytics"), ("F6", "B", "transformation"),
    ("F7", "C", "research_analytics"), ("F8", "C", "research_analytics"),
    ("F9", "B", "transformation"),
])
def test_family_drives_narrative_even_when_title_disagrees(monkeypatch, family, narrative, variant):
    from jobcopilot.match.families import Family
    monkeypatch.setattr("jobcopilot.shortlist.focus.classify", lambda job: Family(family, "duty evidence"))
    t, _ = rs.tailor({"title": "Uninformative title"}, {})
    assert (t.narrative, t.variant) == (narrative, variant)
    assert family in t.selection_reason and "duty evidence" in rs.as_text(t)


@pytest.mark.parametrize("family", ["REVIEW", "NONE", "OUT"])
def test_unclear_family_preserves_title_default_fallback(monkeypatch, family):
    from jobcopilot.match.families import Family
    monkeypatch.setattr("jobcopilot.shortlist.focus.classify", lambda job: Family(family, "unclear duties"))
    t, _ = rs.tailor({"title": "Solutions Consultant"}, {})
    assert t.variant == "solutions_consultant" and "fallback" in t.selection_reason
    t, _ = rs.tailor({"title": "Unclassified vacancy"}, {})
    assert t.variant == CFG["default"]


@pytest.mark.parametrize("title,variant", [
    ("AI Deployment Strategist", "deployment_strategist"),
    ("SaaS Implementation Consultant", "solutions_consultant"),
    ("Business Transformation Analyst", "transformation"),
    ("Product Analyst", "research_analytics"),
    ("Private Markets Research Analyst", "research_analytics"),
])
def test_representative_titles_use_real_classifier(title, variant):
    t, source = rs.tailor({"title": title}, {})
    assert t.variant == variant
    assert "ESCP" in source and "Imperial College Business School" in source
    assert "3.70/4.00" in source and "8.33/10" in source
    assert "50" in source and "scholarship" in source
    assert "CAPM exam scheduled December 2026" in source
    assert "Hindi" in source and "Marathi (Native)" in source
    assert "Outlier.AI" in source


def test_evidence_corrections_and_research_emphasis():
    for file in [config.CONFIG_DIR / "resume.yaml", config.CONFIG_DIR / "capability_profile.md",
                 config.CONFIG_DIR / "portfolio.yaml", rs.MASTER]:
        text = file.read_text()
        assert "48 to 24" not in text and "QA-rated" not in text and "100% SLA" not in text
    t, _ = rs.tailor({"title": "Product Analyst"}, {})
    pitchbook = t.bullets_for("experience", 1)
    assert "3,000+" in pitchbook[0].text
    assert "8-14" in pitchbook[1].text
    assert all(b.text in _bullets() for b in t.kept)
    assert "estimated opportunity" in " ".join(_bullets())


def test_explicit_variant_override_is_explained():
    t, _ = rs.tailor({"title": "Product Analyst"}, {}, variant="forward_deployed")
    assert t.variant == "forward_deployed" and "override" in t.selection_reason


def test_native_indian_languages_already_pass_existing_eligibility_rules():
    from jobcopilot.match.s0 import S0Rules
    rules = S0Rules()
    assert rules.own_levels["hi"] >= 7 and rules.own_levels["mr"] >= 7


def test_current_owner_master_resolves_titles_dates_and_languages():
    entries = CFG["sections"]["experience"]["entries"]
    assert "Morningstar Development Program Associate" in entries[1]["meta"]
    assert entries[2]["heading"] == "Independent AI & Business Solutions Consultant"
    assert entries[2]["date"] == "Jan 2025 to Present"
    assert entries[2]["place"] == "India / Remote"
    assert "AI Output Evaluator and Trainer" in entries[3]["heading"]
    languages = next(line["text"] for line in CFG["skills"]["lines"] if line["label"] == "Languages")
    assert "German (A1-A2)" in languages
    assert "Hindi & Marathi (Native)" in languages
    assert "measurement basis unconfirmed" in rs.MASTER.read_text()
