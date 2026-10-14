"""Slice 4.4: minimal records for S0 drops, S0.5 pre-rank, embedding only the top candidates, visa on S0 pass."""

from __future__ import annotations

import json
from datetime import date

from jobcopilot.collect import runner
from jobcopilot.collect.common import BoardError
from jobcopilot.enrich.esco import SkillMatcher
from jobcopilot.match.prerank import prerank
from jobcopilot.match.s1 import S1Scorer, scaled_prerank
from jobcopilot.registry.store import write_companies
from test_pipeline import NOW, _co, _collect, _job, feeds  # noqa: F401  (pytest puts tests/ on sys.path)

PROFILE = "# P\n\n## Proven\n\n- Partner onboarding and account management for marketplace sellers.\n"
TODAY = date(2026, 10, 13)


def _lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_dropped_jobs_are_stored_minimal_kept_while_unread_and_closed_by_absence(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    keep = _job("greenhouse", "acme", "keep", title="Partner Manager", location_raw="Berlin, Germany",
                description="Onboard marketplace partners.")
    dev = _job("greenhouse", "acme", "dev", title="Senior Backend Engineer", location_raw="Berlin, Germany",
               description="Write Go services. " * 50)
    _collect(tmp_path, {("greenhouse", "acme"): [keep, dev], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    by_ext = {d["external_id"]: d for d in _lines(tmp_path / "jobs_live.jsonl")}
    assert set(by_ext["dev"]) == set(runner.MINIMAL_FIELDS)            # no description, no enrichment, no visa
    assert by_ext["dev"]["s0_reason"].startswith("engineering:") and by_ext["dev"]["first_seen"]
    assert "description" in by_ext["keep"] and by_ext["keep"]["visa"]

    # The board fails: both jobs are kept; the dropped one keeps its verdict and is not enriched again.
    rep = _collect(tmp_path, {("greenhouse", "acme"): BoardError("HTTP 500", retryable=False),
                              ("feed", "remotive"): [], ("feed", "jobicy"): []})
    live = {j.external_id: j for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")}
    assert set(live) == {"keep", "dev"} and not live["dev"].s0_pass and live["dev"].s0_reason.startswith("engineering:")
    assert rep.enriched == 1 and rep.s0_pass == 1 and rep.s0_drops == {"engineering": 1}
    assert live["dev"].visa == "" and sum(rep.visa.values()) == 1

    # A successful read without the dropped job closes it (absent = closed works on the minimal record).
    rep = _collect(tmp_path, {("greenhouse", "acme"): [keep], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    assert [j.external_id for j in runner.load_jobs(tmp_path / "jobs_live.jsonl")] == ["keep"]
    assert rep.health.jobs_closed == 1


def test_repost_history_reads_the_minimal_record_of_a_dropped_job(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    # Dropped on its text (German required); a later posting of the same role has no such text and passes.
    old = _job("greenhouse", "acme", "old", title="Partner Manager", location_raw="Berlin, Germany",
               description="Fluent German is required.")
    _collect(tmp_path, {("greenhouse", "acme"): [old], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    assert set(_lines(tmp_path / "jobs_live.jsonl")[0]) == set(runner.MINIMAL_FIELDS)
    new = _job("greenhouse", "acme", "new", title="Partner Manager", location_raw="Berlin, Germany")
    rep = _collect(tmp_path, {("greenhouse", "acme"): [new], ("feed", "remotive"): [], ("feed", "jobicy"): []})
    job = runner.load_jobs(tmp_path / "jobs_live.jsonl")[0]
    assert job.external_id == "new" and job.s0_pass and job.repost_count == 1 and rep.reposts == 1


def test_prerank_orders_by_profile_words_skills_and_freshness():
    fit = _job("greenhouse", "a", "fit", title="Partner Onboarding Manager", first_seen="2026-10-01",
               description="Account management for marketplace sellers and partner onboarding.")
    far = _job("greenhouse", "a", "far", title="Warehouse Shift Lead", first_seen="2026-10-01",
               description="Forklift operation and stock counts.")
    fresh_far = _job("greenhouse", "a", "fresh", title="Warehouse Shift Lead", first_seen="2026-10-13",
                     description="Forklift operation and stock counts.")
    scores = prerank([fit, far, fresh_far], PROFILE, TODAY)
    assert scores[fit.id] > scores[fresh_far.id] > scores[far.id]
    assert all(0 <= v <= 1 for v in scores.values())

    # ESCO skill overlap with the profile lifts a job whose text shares no profile word.
    skills = SkillMatcher([{"uri": "esco:am", "label": "account management"}, {"uri": "esco:fork", "label": "forklift"}])
    a = _job("greenhouse", "a", "a", title="Role A", first_seen="2026-10-01", skills=["esco:am"])
    b = _job("greenhouse", "a", "b", title="Role B", first_seen="2026-10-01", skills=["esco:fork"])
    scores = prerank([a, b], PROFILE, TODAY, skills)
    assert scores[a.id] > scores[b.id]


def test_only_the_top_candidates_are_embedded_and_the_rest_score_below_them():
    jobs = [_job("greenhouse", "a", str(i), title=t, first_seen="2026-10-10", s0_pass=True)
            for i, t in enumerate(["Partner onboarding lead", "Marketplace account manager", "Partner account manager",
                                   "Warehouse lead", "Forklift driver"])]
    pre = prerank(jobs, PROFILE, TODAY)
    embedded: list[str] = []

    def embed(texts):
        embedded.extend(texts)
        return [[1.0, float(len(t) % 7)] for t in texts]

    scorer = S1Scorer(PROFILE, embed, TODAY)
    embedded.clear()   # the profile lines
    assert scorer.score_all(jobs, pre, max_candidates=2) == 2
    assert len(embedded) == 2 and (scorer.candidates, scorer.prerank_only) == (2, 3)
    best = sorted(jobs, key=lambda j: -pre[j.id])
    top, rest = best[:2], best[2:]
    assert {j.title for j in top} == {t.split("\n")[0] for t in embedded}
    assert min(j.s1_score for j in top) > max(j.s1_score for j in rest)
    assert [j.s1_score for j in rest] == sorted((j.s1_score for j in rest), reverse=True)  # pre-rank order kept


def test_scaled_prerank_stays_strictly_below_the_floor():
    assert scaled_prerank(1.0, 0.3001) < 0.3001 and scaled_prerank(0.0, 0.5) == 0.0
    assert scaled_prerank(0.5, 0.4) < scaled_prerank(0.6, 0.4)


def test_report_shows_prerank_and_embed_counts(tmp_path, feeds):
    write_companies(tmp_path / "companies.csv", [_co("acme")])
    jobs = [_job("greenhouse", "acme", str(i), title=f"Partner Manager {i}", location_raw="Berlin, Germany")
            for i in range(4)]
    rep = _collect(tmp_path, {("greenhouse", "acme"): jobs, ("feed", "remotive"): [], ("feed", "jobicy"): []},
                   embed=lambda texts: [[1.0, float(len(t))] for t in texts], profile=PROFILE, max_embed_candidates=3)
    assert (rep.prerank, rep.embed_candidates, rep.s1_scored, rep.embed_cap) == (4, 3, 3, 3)
    text = "\n".join(rep.lines())
    assert "prerank:  4 S0-pass jobs ranked, top 3 sent to S1 (s1.max_embed_candidates 3)" in text
    assert "s1:       3 scored by embeddings, 1 keep the pre-rank score (0 of them wait for embedding)" in text
    assert "prerank" in rep.stage_seconds


def test_lowercase_fast_paths_find_what_ignorecase_finds():
    from jobcopilot import config
    from jobcopilot.match import s1
    from jobcopilot.visa.signals import SignalMatcher

    texts = ["We CANNOT offer Visa Sponsorship. Relocation and Visa Support is not mentioned.",
             "Visa sponsorship is AVAILABLE for the right candidate. Kein Visum-Sponsoring.",
             "İstanbul office: we can sponsor your Skilled Worker visa.",   # lowercasing changes the length
             "Nothing about permits here."]
    fast = SignalMatcher(config.visa_signals())
    slow = SignalMatcher(config.visa_signals())   # the re.I path only, as before slice 4.4
    slow.positive = [(any_case, None) for any_case, _ in slow.positive]
    slow.negative = [(any_case, None) for any_case, _ in slow.negative]
    assert all(lower is not None for _, lower in fast.positive + fast.negative)   # the config phrases take the fast path
    for t in texts:
        assert fast.find(t) == slow.find(t)
    assert fast.find(texts[0]).negative and fast.find(texts[1]).positive and fast.find(texts[2]).positive

    job = _job("greenhouse", "a", "1", title="Lead", description="About us. YOUR MISSION: onboard partners.")
    assert s1.duties_text(job) == "Lead\nYOUR MISSION: onboard partners."
    job.description = "İ About us. Your mission: onboard partners."
    assert s1.duties_text(job) == "Lead\nYour mission: onboard partners."
