"""The application pack for one job. Rules only: no AI call, no network unless the caller passes form questions.

Everything written here comes from three owner files and the posting itself:
  config/capability_profile.md  the points to lead with on the CV (quoted as written, never reworded)
  config/portfolio.yaml         one first-person statement per evidence item, with its claim limit
  config/answers.yaml           the owner's standard form answers
  config/eligibility.yaml       the only source of a work-authorisation answer

Rules that hold whatever the input:
  - no fact about the employer is written: the draft leaves a marked line for Tejas to write himself;
  - an evidence item marked `unverified`, or without a statement, is never written about;
  - a question about the right to work is answered only from a status Tejas confirmed for that country.
    For an unknown market the pack writes no answer and says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobcopilot import config
from jobcopilot.shortlist.rules import Assessment, Rules

OWN = "[Write this yourself: one sentence on why this employer. The system does not invent facts about a company.]"
NOT_RECORDED = ("Not recorded. Answer this yourself, truthfully. Your right to work in {where} is not confirmed in "
                "config/eligibility.yaml, so no answer is written for you.")
AUTH_ANSWERS = {
    "confirmed_right_to_work": "Yes: I have the right to work in {where} without sponsorship.",
    "needs_sponsorship": "I will need visa sponsorship to work in {where}.",
}


@dataclass
class Pack:
    job_id: str
    title: str
    company: str
    url: str
    klass: str
    cv_points: list[str] = field(default_factory=list)      # profile lines, as written, best match first
    statements: list[dict] = field(default_factory=list)    # {"name", "type", "text", "limit"}
    cover_note: str = ""
    questions: list[dict] = field(default_factory=list)     # {"label", "required", "answer", "source"}
    form_note: str = ""
    checks: list[str] = field(default_factory=list)         # what to settle before sending
    matched: dict[str, int] = field(default_factory=dict)   # desired-work groups the posting matched (resume tailoring)
    gaps: list[str] = field(default_factory=list)


def profile_points(text: str) -> list[str]:
    """The bullet points under Proven and Transferable in the capability profile, each joined to one line."""
    points, take, current = [], False, None
    for line in text.splitlines():
        if line.startswith("## "):
            take = line[3:].strip().lower().startswith(("proven", "transferable"))
            if current:
                points.append(current)
            current = None
            continue
        if not take:
            continue
        if line.startswith("- "):
            if current:
                points.append(current)
            current = line[2:].strip()
        elif current and line.strip():
            current += " " + line.strip()
    if current:
        points.append(current)
    return points


def cv_points(rules: Rules, matched: dict[str, int], profile_text: str, limit: int = 4) -> list[str]:
    """The profile points that speak to the groups this posting matched: most groups in common first.
    Chosen and ordered, never reworded."""
    scored = []
    for i, point in enumerate(profile_points(profile_text)):
        common = sum(rules.groups[g][0] for g in matched if rules.group_re[g].search(point))
        if common:
            scored.append((-common, i, point))
    return [p for _, _, p in sorted(scored)[:limit]]


def statements(rules: Rules, matched: dict[str, int], limit: int = 2) -> list[dict]:
    """Evidence statements for the cover note: verified items only, most groups covered first, never two of
    the same evidence type when another type is available (employment and own systems read better together)."""
    ranked = []
    for i, item in enumerate(rules.portfolio):
        text = (item.get("statement") or "").strip()
        if item.get("evidence_type") == "unverified" or not text:
            continue
        common = len(set(matched) & set(item.get("covers") or []))
        if common:
            ranked.append((-common, i, item))
    ranked.sort()
    picked, types = [], set()
    for _, _, item in ranked:                       # one per evidence type first
        if item.get("evidence_type") not in types and len(picked) < limit:
            picked.append(item)
            types.add(item.get("evidence_type"))
    for _, _, item in ranked:                       # then fill up
        if item not in picked and len(picked) < limit:
            picked.append(item)
    return [{"name": i["name"], "type": i.get("evidence_type", ""), "text": i["statement"].strip(),
             "limit": i.get("claim_limit", "")} for i in picked]


def cover_note(job: dict, rules: Rules, matched: dict[str, int], picked: list[dict], name: str) -> str:
    """A short draft to edit. The middle is the owner's own evidence; the employer line is left to him."""
    top = sorted(matched, key=lambda g: (-rules.groups[g][0], -matched[g], g))[:3]
    work = [rules.labels[g] for g in top]
    listed = (", ".join(work[:-1]) + " and " + work[-1]) if len(work) > 1 else (work[0] if work else "")
    company = (job.get("company") or "").strip() or "your"
    lines = [f"Dear {company} team,", ""]
    opening = f"I am applying for the {job.get('title', '').strip()} role."
    if listed:
        opening += f" The posting describes {listed}, which is the work I want to do."
    lines += [opening, "", OWN, ""]
    for s in picked:
        lines += [s["text"], ""]
    lines += ["I would welcome a conversation about what you need in this role and how I could help.", "",
              "Kind regards,", name.strip() or "[Your name]"]
    return "\n".join(lines).replace("\u2014", "-")


def answer_questions(questions: list[dict] | None, country: str, owner_status: str,
                     drafts: dict[str, str] | None = None) -> list[dict]:
    """Each form question with the owner's own answer where one exists. A right-to-work question is answered
    only from a confirmed status (config/eligibility.yaml); an assumption is never written as an answer.
    `drafts` (label -> text, from data/answer_drafts.jsonl) fills only a question nothing else answers."""
    if not questions:
        return []
    knock = [re.compile(p, re.I) for p in config.knockout_patterns()]
    standard = [(a.get("id", ""), [re.compile(m, re.I) for m in a.get("match") or []], str(a.get("answer") or "").strip())
                for a in (config.answers().get("standard_answers") or [])]
    where = country or "this country"
    out = []
    for q in questions:
        label = str(q.get("label") or "").strip()
        if not label:
            continue
        row = {"label": label, "required": bool(q.get("required")), "answer": "", "source": ""}
        if any(r.search(label) for r in knock):
            template = AUTH_ANSWERS.get(owner_status)
            row["answer"] = (template or NOT_RECORDED).format(where=where)
            row["source"] = "config/eligibility.yaml" if template else "no answer written"
        else:
            for ident, patterns, answer in standard:
                if any(p.search(label) for p in patterns):
                    row["answer"] = answer or "Not filled in: answer yourself (config/answers.yaml, " + ident + ")."
                    row["source"] = "config/answers.yaml" if answer else "not filled in"
                    break
            if not row["source"] and (drafts or {}).get(label):
                row["answer"] = drafts[label]
                row["source"] = "draft from dossier"
        out.append(row)
    return out


def build(job: dict, a: Assessment, rules: Rules, *, questions: list[dict] | None = None, form_note: str = "",
          owner_status: str = "unknown", profile_text: str | None = None,
          drafts: dict[str, str] | None = None) -> Pack:
    """`job` is a shortlist row's job dict, `a` its assessment. `questions` are the form's questions when they
    could be read ([{"label", "required"}]); `owner_status` is the CONFIRMED status for the job's country
    (`unknown` when none is: the shortlist's cautious assumption is not a confirmed status)."""
    text = profile_text if profile_text is not None else (config.CONFIG_DIR / "capability_profile.md").read_text(encoding="utf-8")
    applicant = config.answers().get("applicant") or {}
    picked = statements(rules, a.groups)
    pack = Pack(job_id=job.get("id", ""), title=job.get("title", ""), company=job.get("company", ""),
                url=job.get("url", ""), klass=a.klass, cv_points=cv_points(rules, a.groups, text),
                statements=picked, questions=answer_questions(questions, job.get("country", ""), owner_status, drafts),
                form_note=form_note, gaps=list(a.gaps), matched=dict(a.groups))
    pack.cover_note = cover_note(job, rules, a.groups, picked, str(applicant.get("name") or ""))
    pack.checks = list(a.questions)
    if not picked:
        pack.checks.append("no verified evidence item covers this posting: write the evidence paragraph yourself or skip it")
    if owner_status == "unknown":
        pack.checks.append(f"your right to work in {job.get('country') or 'this country'} is not confirmed: "
                           "the form may ask, and only you can answer")
    if any(q["source"] == "draft from dossier" for q in pack.questions):
        pack.checks.append("form answers marked as drafts were written by a model from your dossier: "
                           "check every claim before you use them")
    pack.checks.append("replace the bracketed line in the cover note with your own sentence about this employer")
    return pack


def as_text(pack: Pack) -> str:
    """The pack as plain text, for saving next to the application."""
    out = [f"APPLICATION PACK (draft, edit before use): {pack.title} at {pack.company}", pack.url, "",
           "BEFORE YOU SEND"] + [f"- {c}" for c in pack.checks] + ["", "LEAD YOUR CV WITH (from your approved profile)"]
    out += [f"- {p}" for p in pack.cv_points] or ["- no profile point matches this posting closely"]
    out += ["", "COVER NOTE DRAFT", pack.cover_note, ""]
    if pack.statements:
        out += ["CLAIM LIMITS"] + [f"- {s['name']} [{s['type']}]: {s['limit']}" for s in pack.statements] + [""]
    if pack.questions:
        out += ["FORM QUESTIONS"]
        for q in pack.questions:
            tag = " [draft, edit before use]" if q["source"] == "draft from dossier" else ""
            out += [f"- {q['label']}{' (required)' if q['required'] else ''}{tag}", f"  {q['answer'] or 'Answer yourself.'}"]
    elif pack.form_note:
        out += ["FORM QUESTIONS", pack.form_note]
    if pack.gaps:
        out += ["", "GAPS TO BE HONEST ABOUT"] + [f"- {g}" for g in pack.gaps]
    return "\n".join(out).replace("\u2014", "-") + "\n"
