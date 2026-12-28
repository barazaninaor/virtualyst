"""The lists of Proofit and Nalpha, read with the owner's login from the secrets. It only reads."""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

PROOFIT, NALPHA = "https://proofit-backend.onrender.com", "https://nalpha-api.onrender.com"
SCREENS = ("breakout", "flag", "pullback", "squeeze", "covering", "gap", "unusual-volume")
KEEP = ("symbol", "sector", "price", "average_volume", "next_earnings", "identity", "level", "score", "headline")


def _ask(address: str, body: dict[str, Any] | None = None, token: str | None = None) -> Any:
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    request = urllib.request.Request(address, json.dumps(body).encode() if body else None, headers)
    with urllib.request.urlopen(request, timeout=90) as answer:  # a sleeping server needs about a minute
        return json.load(answer)


def _token(site: str) -> str:
    return _ask(f"{site}/auth/login", {"username": os.environ["SITES_USERNAME"], "password": os.environ["SITES_PASSWORD"]})["token"]


def ready() -> bool:
    return bool(os.getenv("SITES_USERNAME") and os.getenv("SITES_PASSWORD"))


def proofit() -> dict[str, Any]:
    found = _ask(f"{PROOFIT}/api/ideas", token=_token(PROOFIT))
    return {"session": found["session"], "screens": {
        s["id"]: [{k: m.get(k) for k in KEEP} for m in s["matches"]] for s in found["screens"] if s["id"] in SCREENS}}


def nalpha() -> dict[str, Any]:
    keep = ("symbol", "kind", "earnings", "iv", "iv_rank", "realized", "liquidity", "last", "m3", "m6", "range52")
    return {"rows": [{k: r.get(k) for k in keep} for r in _ask(f"{NALPHA}/screener", token=_token(NALPHA))["rows"]]}
