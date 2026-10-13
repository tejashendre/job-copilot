"""France Travail (ex Pole emploi) Offres d'emploi v2. OAuth2 client credentials: a token is fetched on
first use and refreshed shortly before it expires. The scope defaults to DEFAULT_SCOPE; FRANCE_TRAVAIL_SCOPE overrides it."""

from __future__ import annotations

import os

import time

import httpx

from jobcopilot.collect.common import BoardError, html_to_text, iso_date
from jobcopilot.collect.feeds.base import PAGE_PAUSE, pause
from jobcopilot.collect.feeds.keyed import json_body, request, require
from jobcopilot.models import DESCRIPTION_LIMIT, Ats, Job, job_id

SOURCE = "france_travail"
TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=/partenaire"
URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
PAGE_SIZE = 150
ENV = ["FRANCE_TRAVAIL_CLIENT_ID", "FRANCE_TRAVAIL_CLIENT_SECRET"]
# The scope is a public API name, not a secret; FRANCE_TRAVAIL_SCOPE overrides it when set.
DEFAULT_SCOPE = "api_offresdemploiv2 o2dsoffre"
REFRESH_MARGIN = 30  # seconds before expiry at which the token is replaced


class TokenCache:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._token = ""
        self._expires = 0.0

    def get(self, keys: dict[str, str], client: httpx.Client | None) -> str:
        if self._token and self._clock() < self._expires - REFRESH_MARGIN:
            return self._token
        resp = request("POST", TOKEN_URL, client=client, data={
            "grant_type": "client_credentials", "client_id": keys["FRANCE_TRAVAIL_CLIENT_ID"],
            "client_secret": keys["FRANCE_TRAVAIL_CLIENT_SECRET"], "scope": os.environ.get("FRANCE_TRAVAIL_SCOPE") or DEFAULT_SCOPE})
        data = json_body(resp, SOURCE)
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            raise BoardError("france_travail: no access_token in token response")
        self._token = token
        self._expires = self._clock() + float(data.get("expires_in") or 0)
        return token


def fetch(client: httpx.Client | None = None, *, env=None, max_pages: int = 2, pause_s: float = PAGE_PAUSE,
          tokens: TokenCache | None = None) -> list[Job]:
    keys = require(SOURCE, ENV, env)
    tokens = tokens or TokenCache()
    jobs: list[Job] = []
    for page in range(max_pages):
        start = page * PAGE_SIZE
        # 200 is a full result, 206 a partial one (more pages exist), 204 no result at all.
        resp = request("GET", URL, client=client, ok=(200, 204, 206),
                       headers={"Authorization": f"Bearer {tokens.get(keys, client)}"},
                       params={"range": f"{start}-{start + PAGE_SIZE - 1}"})
        if resp.status_code == 204 or not resp.content:
            break
        data = json_body(resp, SOURCE)
        items = data.get("resultats") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BoardError("france_travail: unexpected payload shape")
        for j in items:
            try:
                ext = str(j["id"])
                place = j.get("lieuTravail") or {}
                jobs.append(Job(
                    id=job_id(Ats.FEED.value, SOURCE, ext), ats=Ats.FEED.value, board=SOURCE, external_id=ext,
                    company=(j.get("entreprise") or {}).get("nom") or "", title=j["intitule"].strip(),
                    url=(j.get("origineOffre") or {}).get("urlOrigine")
                        or f"https://candidat.francetravail.fr/offres/recherche/detail/{ext}",
                    location_raw=place.get("libelle") or "", country="FR",
                    department=j.get("secteurActiviteLibelle") or "", employment_type=j.get("typeContrat") or "",
                    posted_at=iso_date(j.get("dateCreation")),
                    description=html_to_text(j.get("description") or "")[:DESCRIPTION_LIMIT],
                ))  # salary text ("salaire.libelle") is free text: left to enrichment, not parsed here
            except (KeyError, TypeError, AttributeError) as exc:
                raise BoardError(f"france_travail: malformed job: {exc!r}") from exc
        if resp.status_code == 200 or len(items) < PAGE_SIZE:
            break
        if page + 1 < max_pages:
            pause(pause_s)
    return jobs
