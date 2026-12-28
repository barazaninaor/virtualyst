"""The lists of Proofit and Nalpha and the analysis of Analystick, read with the owner's login from the secrets. It only reads."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

PROOFIT, NALPHA = "https://proofit-backend.onrender.com", "https://nalpha-api.onrender.com"
ANALYSTICK = "https://analystick.onrender.com"
SCREENS = ("breakout", "flag", "pullback", "squeeze", "covering", "gap", "unusual-volume")
KEEP = ("symbol", "sector", "price", "average_volume", "next_earnings", "identity", "level", "score", "headline")


def _ask(address: str, body: dict[str, Any] | None = None, token: str | None = None) -> Any:
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    request = urllib.request.Request(address, json.dumps(body).encode() if body else None, headers)
    with urllib.request.urlopen(request, timeout=90) as answer:  # a sleeping server needs about a minute
        return json.load(answer)


def _token(site: str, path: str = "/auth/login") -> str:
    return _ask(f"{site}{path}", {"username": os.environ["SITES_USERNAME"], "password": os.environ["SITES_PASSWORD"]})["token"]


def ready() -> bool:
    return bool(os.getenv("SITES_USERNAME") and os.getenv("SITES_PASSWORD"))


def proofit() -> dict[str, Any]:
    found = _ask(f"{PROOFIT}/api/ideas", token=_token(PROOFIT))
    return {"session": found["session"], "screens": {
        s["id"]: [{k: m.get(k) for k in KEEP} for m in s["matches"]] for s in found["screens"] if s["id"] in SCREENS}}


def nalpha() -> dict[str, Any]:
    keep = ("symbol", "kind", "earnings", "iv", "iv_rank", "realized", "liquidity", "last", "m3", "m6", "range52")
    return {"rows": [{k: r.get(k) for k in keep} for r in _ask(f"{NALPHA}/screener", token=_token(NALPHA))["rows"]]}


class Analystick:
    """Asks for one stock at a time, because an analysis can take half a minute."""

    def __init__(self) -> None:
        self.token = _token(ANALYSTICK, "/api/login")

    def stocks(self) -> list[str]:
        """The companies in its model portfolios."""
        found = _ask(f"{ANALYSTICK}/api/portfolios", token=self.token)["portfolios"]
        return sorted({h["symbol"] for p in found for h in p["holdings"] if h["stock"]})

    def opinion(self, symbol: str) -> dict[str, Any]:
        """Is the business good and is the price low. The answer is yes, maybe, no or unknown."""
        try:
            report = _ask(f"{ANALYSTICK}/api/analyze/{symbol}", token=self.token)
        except urllib.error.HTTPError as error:
            if error.code in (404, 422):  # a fund, or a company without enough data
                return {"answer": "unknown"}
            raise
        found = report["overview"]["opportunity"]
        keep = ("answer", "title", "business", "value", "business_score", "limits")
        return {"price": report["quote"]["price"], **{k: found[k] for k in keep}}


def clock() -> float:
    return time.monotonic()
