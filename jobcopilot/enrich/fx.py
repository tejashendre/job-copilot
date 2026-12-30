"""Currency rates for salary normalisation: ECB euro reference rates, stored in config/fx_rates.yaml.

`rates[CUR]` is units of CUR per 1 EUR. A currency missing from the file converts to nothing:
unknown stays empty. Refresh with `python3 -m jobcopilot.enrich.fx`.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import yaml

from jobcopilot.collect.common import USER_AGENT

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "fx_rates.yaml"


def fetch_ecb_rates(client: httpx.Client | None = None) -> tuple[str, dict[str, float]]:
    resp = (client or httpx).get(ECB_URL, headers={"User-Agent": USER_AGENT}, timeout=20.0)
    resp.raise_for_status()
    day = re.search(r"time='(\d{4}-\d{2}-\d{2})'", resp.text).group(1)
    rates = {c: float(r) for c, r in re.findall(r"currency='([A-Z]{3})' rate='([\d.]+)'", resp.text)}
    return day, rates


def save_rates(path: Path = DEFAULT_PATH) -> str:
    day, rates = fetch_ecb_rates()
    body = {"source": "ECB euro foreign exchange reference rates", "as_of": day, "rates": {"EUR": 1.0, **rates}}
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    return day


def load_rates(path: Path = DEFAULT_PATH) -> dict[str, float]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {k: float(v) for k, v in (data.get("rates") or {}).items()}


if __name__ == "__main__":
    print("saved rates as of", save_rates())
