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
    t = rs.select(CFG, "forward_deployed", matched, WEIGHTS, max_bullets=12)
    assert len(t.kept) == 12
    tight = rs.select(CFG, "forward_deployed", matched, WEIGHTS, max_bullets=1)
    assert len(tight.kept) == 11                           # the entries' minimums win over a smaller budget
    jc = t.bullets_for("systems", 0)                       # Job Copilot keeps its 2 minimum, testing first
    assert len(jc) >= 2 and "1,064 automated tests" in jc[0].text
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


def test_same_title_different_work_and_explicit_override():
    job = {"title": "Business Analyst", "description": "Write SQL, build Tableau dashboards and KPIs reporting for leadership."}
    assert rs.tailor(job, {})[0].variant == "research_analytics"
    job["description"] = "Map business processes, root cause analysis, SOPs and operational efficiency."
    assert rs.tailor(job, {})[0].variant == "transformation"
    assert rs.tailor(job, {}, variant="solutions_consultant")[0].variant == "solutions_consultant"
    assert rs.tailor({"title": ""}, {})[0].variant == CFG["default"]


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
    job = {"id": "x", "title": "", "description": every}
    t, _ = rs.tailor(job, assess(job, rules, "unknown").groups, out_dir=tmp_path, variant=variant)
    assert t.pages == 1 and (tmp_path / "Resume.pdf").exists()


def test_cli_preview_writes_the_tex(tmp_path, capsys, monkeypatch):
    from jobcopilot import cli

    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    assert cli.main(["resume", "--title", "Forward Deployed Strategist", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "preview" / "Resume.tex").exists()
    assert "forward_deployed" in capsys.readouterr().out
