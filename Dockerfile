# Job Copilot: one image for the website and the daily collector (ARCHITECTURE section 10).
# Runs on the Oracle VPS through compose.yaml; see docs/ORACLE_DEPLOY.md.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed

RUN useradd --create-home --uid 1000 jc
WORKDIR /app

# Compile the approved resume layout on the server, including TeX Gyre Heros.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    texlive-latex-extra texlive-fonts-recommended tex-gyre \
    && kpsewhich tgheros.sty && kpsewhich needspace.sty && pdflatex --version

# Dependencies first, so a code change does not reinstall them. Editable install on purpose:
# jobcopilot.config finds config/ and data/ next to the package (ROOT = /app).
COPY pyproject.toml ./
COPY jobcopilot/__init__.py jobcopilot/__init__.py
# The optional "ca" secret only matters behind a TLS-inspecting proxy (build tests); the VPS needs none.
RUN --mount=type=secret,id=ca,required=false \
    if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; \
    pip install -e ".[enrich,match,site]"

COPY jobcopilot ./jobcopilot
COPY config ./config
# Layout of the tailored resume (jobcopilot/apply/resume.py reads its preamble).
COPY resume/master_resume.tex ./resume/master_resume.tex
COPY deploy/collect.sh ./deploy/collect.sh
# Main's registry; data/ is a volume, so the collector merges run state into a copy of this each run.
COPY data/companies.csv ./seed/companies.csv
RUN mkdir -p data .cache /state && chown -R jc:jc data .cache /state && chmod +x deploy/collect.sh

USER jc
# Verify the deployed compiler, fonts and page count as the same user that serves downloads.
RUN python -c "from pathlib import Path; from tempfile import TemporaryDirectory; from jobcopilot.apply.resume import tailor; tmp = TemporaryDirectory(); result, _ = tailor({'title': ''}, {}, out_dir=Path(tmp.name)); assert result.pages == 1, result.note"
EXPOSE 8000
CMD ["python", "-m", "jobcopilot", "serve", "--host", "0.0.0.0", "--port", "8000"]
