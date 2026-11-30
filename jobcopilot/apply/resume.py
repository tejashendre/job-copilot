"""Per-job resume tailoring (ARCHITECTURE section 8). Rules only: no AI call, nothing sent.

Source: config/resume.yaml (Tejas's own lines) and the preamble of resume/master_resume.tex (layout).
For one job it:
  1. picks how Tejas is portrayed (a `variant`: headline, summary, section order) from the classified family, with a title fallback;
  2. ranks every bullet by the desired-work groups the posting matched (config/target_profile.yaml);
  3. keeps each entry's `min` bullets, fills up to `max_bullets`, orders bullets inside an entry by rank;
  4. renders LaTeX and, when pdflatex is installed, compiles it and drops the lowest-ranked bullet until the
     page count is one.
It never rewords, adds or invents a line: every sentence on the page is a line of config/resume.yaml.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from jobcopilot import config

MASTER = config.ROOT / "resume" / "master_resume.tex"

_ESCAPE = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
           "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def load() -> dict:
    return config.load_yaml("resume.yaml")


def tex(text: str) -> str:
    """Plain text with **bold** to LaTeX: special characters escaped, bullets and pipes made safe."""
    out = "".join(_ESCAPE.get(ch, ch) for ch in str(text or ""))
    out = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", out)
    return (out.replace("•", r"\textbullet{}").replace(" | ", r" \textbar{} ")
            .replace("99-100%", r"99--100\%").replace("99-100\\%", r"99--100\%"))


def pick_variant(title: str, cfg: dict) -> str:
    """The first variant whose title phrases appear in the title, else the default."""
    t = (title or "").lower()
    for name, spec in (cfg.get("variants") or {}).items():
        for phrase in spec.get("title_phrases") or []:
            if re.search(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])", t):
                return name
    return str(cfg.get("default") or next(iter(cfg.get("variants") or {"": 0})))


def choose_variant(job: dict, cfg: dict, override: str | None = None) -> tuple[str, str]:
    """Family selects the narrative. Title refines A, or supplies the legacy fallback."""
    from jobcopilot.shortlist.focus import classify

    if override in cfg.get("variants", {}):
        return override, "Explicit variant override"
    family = classify(job)
    mapping = (cfg.get("family_narratives") or {}).get(family.primary)
    title_choice = pick_variant(job.get("title", ""), cfg)
    if not mapping:
        return title_choice, f"Title/default fallback for {family.primary}: {family.reason}"
    candidates = {name: spec for name, spec in cfg["variants"].items() if spec.get("narrative") == mapping}
    default = cfg["narrative_defaults"][mapping]
    choice = pick_variant(job.get("title", ""), {"variants": candidates, "default": default})
    return choice, f"{family.primary} selects narrative {mapping}: {family.reason}"


@dataclass
class Bullet:
    section: str
    entry: int
    index: int        # position in config: the tie-break, so the owner's own order holds when scores are equal
    text: str
    score: float


@dataclass
class Tailored:
    variant: str
    label: str
    headline: str
    summary: str
    order: list[str]
    kept: list[Bullet] = field(default_factory=list)
    dropped: list[Bullet] = field(default_factory=list)
    matched: list[str] = field(default_factory=list)
    pages: int | None = None
    note: str = ""
    narrative: str = ""
    selection_reason: str = ""

    def bullets_for(self, section: str, entry: int) -> list[Bullet]:
        return sorted((b for b in self.kept if b.section == section and b.entry == entry),
                      key=lambda b: (-b.score, b.index))


def _score(groups: list[str], matched: dict[str, int], weights: dict[str, float]) -> float:
    return sum(weights.get(g, 1.0) * min(matched.get(g, 0), 2) for g in groups or [])


def select(cfg: dict, variant: str, matched: dict[str, int], weights: dict[str, float],
           max_bullets: int | None = None) -> Tailored:
    spec = cfg["variants"][variant]
    order = list(spec.get("order") or ["experience", "systems", "skills", "education"])
    t = Tailored(variant=variant, label=str(spec.get("label") or variant), headline=spec.get("headline", ""),
                 summary=spec.get("summary", ""), order=order,
                 matched=sorted(g for g, n in matched.items() if n))
    limit = int(max_bullets if max_bullets is not None else cfg.get("max_bullets", 13))
    must, rest = [], []
    for section in order:
        sec = (cfg.get("sections") or {}).get(section)
        if not sec:
            continue
        for e, entry in enumerate(sec.get("entries") or []):
            bs = []
            for i, b in enumerate(entry.get("bullets") or []):
                score = _score(b.get("groups"), matched, weights)
                score += float((b.get("emphasis") or {}).get(spec.get("narrative", ""), 0))
                bs.append(Bullet(section, e, i, b["text"], score))
            bs.sort(key=lambda b: (-b.score, b.index))
            keep = min(int(entry.get("min", 1)), len(bs))
            must += bs[:keep]
            rest += bs[keep:]
    rest.sort(key=lambda b: (-b.score, b.section != order[0], b.index))
    room = max(limit - len(must), 0)
    t.kept = must + rest[:room]
    t.dropped = rest[room:]
    return t


def drop_one(t: Tailored, cfg: dict) -> bool:
    """Drop the lowest-ranked bullet above its entry's minimum. False when nothing can go."""
    mins = {}
    for section, sec in (cfg.get("sections") or {}).items():
        for e, entry in enumerate(sec.get("entries") or []):
            mins[(section, e)] = int(entry.get("min", 1))
    counts: dict[tuple[str, int], int] = {}
    for b in t.kept:
        counts[(b.section, b.entry)] = counts.get((b.section, b.entry), 0) + 1
    for b in sorted(t.kept, key=lambda b: (b.score, -b.index)):
        if counts[(b.section, b.entry)] > mins.get((b.section, b.entry), 1):
            t.kept.remove(b)
            t.dropped.append(b)
            return True
    return False


def preamble(master: Path = MASTER) -> str:
    text = master.read_text(encoding="utf-8")
    return text[:text.index(r"\begin{document}")]


def render(t: Tailored, cfg: dict, master: Path = MASTER) -> str:
    h = cfg.get("header") or {}
    contact = r" \textbar{} ".join(rf"\href{{{link}}}{{{tex(text)}}}" if link else tex(text)
                                   for text, link in h.get("contact") or [])
    out = [preamble(master).replace("pdftitle={Tejas Hendre Resume}", "pdftitle={Tejas Hendre Resume, " + tex(t.label) + "}"),
           r"\begin{document}", r"\begin{center}",
           rf"\textbf{{\LARGE {tex(h.get('name', ''))}}} \\[0.30em]",
           rf"\textbf{{{tex(t.headline)}}} \\[0.22em]", contact, r"\end{center}",
           r"\section*{Summary}", tex(t.summary), ""]
    for section in t.order:
        if section == "skills":
            sk = cfg.get("skills") or {}
            out += [rf"\section*{{{tex(sk.get('title', 'Skills'))}}}",
                    " \\\\\n".join(rf"\textbf{{{tex(line['label'])}:}} {tex(line['text'])}" for line in sk.get("lines") or []), ""]
            continue
        if section == "education":
            ed = cfg.get("education") or {}
            out += [rf"\section*{{{tex(ed.get('title', 'Education'))}}}",
                    " \\\\\n".join(tex(line["left"]) + (rf" \hfill \textit{{{tex(line['right'])}}}" if line.get("right") else "")
                                   for line in ed.get("lines") or []), ""]
            continue
        sec = (cfg.get("sections") or {}).get(section)
        if not sec:
            continue
        out.append(rf"\section*{{{tex(sec.get('title', section))}}}")
        first = True
        for e, entry in enumerate(sec.get("entries") or []):
            bullets = t.bullets_for(section, e)
            if not bullets and not entry.get("line"):
                continue
            if not first:
                out.append(r"\roleGap" if section == "experience" else r"\projectGap")
            first = False
            head = tex(entry["heading"])
            if entry.get("link"):
                head = rf"\href{{{entry['link']}}}{{{head}}}"
            head = rf"\textbf{{{head}}}"
            if entry.get("place"):
                out.append(rf"{head} \hfill \textbf{{{tex(entry['place'])}}} \\")
                out.append(rf"\textit{{{tex(entry.get('meta', ''))}}} \hfill \textit{{{tex(entry.get('date', ''))}}}")
            else:
                meta = rf" \textbar{{}} \textit{{{tex(entry['meta'])}}}" if entry.get("meta") else ""
                date = rf" \hfill \textit{{{tex(entry['date'])}}}" if entry.get("date") else ""
                out.append(head + meta + date + (r" \\" if entry.get("line") else ""))
            if entry.get("line"):
                out.append(tex(entry["line"]))
            if bullets:
                out += [r"\begin{itemize}"] + [rf"    \item {tex(b.text)}" for b in bullets] + [r"\end{itemize}"]
        out.append("")
    out.append(r"\end{document}")
    return "\n".join(out) + "\n"


def can_compile() -> bool:
    return shutil.which("pdflatex") is not None


def compile_pdf(source: str, out_dir: Path, name: str = "Resume") -> tuple[Path | None, int | None, str]:
    """(pdf path, page count, note). (None, None, why) when pdflatex is not installed or the build fails."""
    exe = shutil.which("pdflatex")
    if not exe:
        return None, None, "pdflatex is not installed here: compile the .tex on a machine with LaTeX"
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"{name}.tex"
        src.write_text(source, encoding="utf-8")
        run = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", f"{name}.tex"],
                             cwd=tmp, capture_output=True, text=True, timeout=120)
        pdf = Path(tmp) / f"{name}.pdf"
        if run.returncode != 0 or not pdf.exists():
            return None, None, "pdflatex failed: " + (run.stdout[-400:] if run.stdout else "no output")
        pages = _pages(run.stdout + (Path(tmp) / f"{name}.log").read_text(encoding="utf-8", errors="replace"))
        target = out_dir / f"{name}.pdf"
        shutil.copyfile(pdf, target)
    return target, pages, ""


def _pages(log: str) -> int | None:
    """Page count from pdflatex's own line "Output written on Resume.pdf (1 page, ...)"."""
    m = re.search(r"Output written on\s.*?\((\d+)\s+pages?", log, re.S)
    return int(m.group(1)) if m else None


def tailor(job: dict, matched: dict[str, int], *, out_dir: Path | None = None, cfg: dict | None = None,
           profile: dict | None = None, variant: str | None = None) -> tuple[Tailored, str]:
    """Choose and order the resume for one job. With `out_dir`, write Resume.tex there and, when pdflatex is
    present, Resume.pdf, measured to one page. Returns (what was chosen, LaTeX source)."""
    cfg = cfg or load()
    profile = profile or config.target_profile()
    weights = {g: float(s.get("weight", 1)) for g, s in (profile.get("desired_work") or {}).items()}
    name, reason = choose_variant(job, cfg, variant)
    t = select(cfg, name, matched or {}, weights)
    t.narrative = cfg["variants"][name].get("narrative", "")
    t.selection_reason = reason
    source = render(t, cfg)
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        if shutil.which("pdflatex"):
            for _ in range(len(t.kept) + 1):
                pdf, pages, note = compile_pdf(source, out_dir)
                t.pages, t.note = pages, note
                if pdf is None or (pages or 1) <= 1 or not drop_one(t, cfg):
                    break
                source = render(t, cfg)
            if t.pages and t.pages > 1:
                t.note = f"still {t.pages} pages with every entry at its minimum: shorten config/resume.yaml"
        else:
            t.note = "pdflatex is not installed here: compile Resume.tex on a machine with LaTeX"
        (out_dir / "Resume.tex").write_text(source, encoding="utf-8")
    return t, source


def as_text(t: Tailored) -> str:
    """A short plain summary of what was chosen, for the pack page and the CLI."""
    lines = [f"Resume variant: {t.label} ({t.variant})", f"Headline: {t.headline}", f"Narrative: {t.narrative}", f"Selection: {t.selection_reason}",
             f"Matched work: {', '.join(t.matched) or 'none'}", f"Bullets kept: {len(t.kept)}, left out: {len(t.dropped)}"]
    if t.pages is not None:
        lines.append(f"Pages: {t.pages}")
    if t.note:
        lines.append(f"Note: {t.note}")
    return "\n".join(lines)
