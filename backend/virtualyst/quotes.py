"""Prices from Yahoo. Free, not official, and late by up to 15 minutes. Tests use their own class instead.

Yahoo gives stock prices to the hosted server, but usually no options and no company facts. A home computer and
GitHub can get them, and the command `snapshot` saves the prices there for the site."""
from __future__ import annotations

import time
from datetime import date, datetime
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

import yfinance as yf

NEW_YORK = ZoneInfo("America/New_York")
KEEP = 45  # seconds


def number(value: Any) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) else None


class Yahoo:
    def __init__(self) -> None:
        self._kept: dict[Any, tuple[float, Any]] = {}

    def _keep(self, key: Any, make: Any, seconds: float = KEEP) -> Any:
        now = time.monotonic()
        if key in self._kept and now - self._kept[key][0] < seconds:
            return self._kept[key][1]
        value = make()
        if value:  # Yahoo sometimes sends nothing. Do not remember it
            self._kept[key] = (now, value)
        return value

    def now(self) -> datetime:
        return datetime.now(NEW_YORK)

    def stocks(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """Last price, the close before it, the day of the last price, and dividends and splits of 3 months."""
        names = sorted(set(symbols))
        return self._keep(("stocks", tuple(names)), lambda: self._stocks(names)) if names else {}

    def _stocks(self, names: list[str]) -> dict[str, dict[str, Any]]:
        data = yf.download(names, period="3mo", interval="1d", group_by="ticker", auto_adjust=False,
                           actions=True, progress=False, threads=True)
        found = {}
        for name in names:
            try:
                bars = data[name].dropna(subset=["Close"])
            except KeyError:
                continue
            if bars.empty:
                continue
            found[name] = {
                "price": float(bars["Close"].iloc[-1]),
                "previous": float(bars["Close"].iloc[-2]) if len(bars) > 1 else None,
                "day": bars.index[-1].date().isoformat(),
                "closes": {i.date().isoformat(): float(v) for i, v in bars["Close"].items()},
                "dividends": {i.date().isoformat(): float(v) for i, v in bars["Dividends"].items() if v > 0},
                "splits": {i.date().isoformat(): float(v) for i, v in bars["Stock Splits"].items() if v > 0},
            }
        return found

    def history(self, symbols: list[str]) -> dict[str, dict[str, list[Any]]]:
        """Daily candles of about 13 months, for the cloud watch."""
        data = yf.download(sorted(set(symbols)), period="13mo", interval="1d", group_by="ticker", auto_adjust=False,
                           progress=False, threads=True)
        found = {}
        for name in set(symbols):
            try:
                bars = data[name].dropna(subset=["Open", "High", "Low", "Close"])
            except KeyError:
                continue
            if len(bars):
                found[name] = {"day": [i.date().isoformat() for i in bars.index],
                               **{k.lower(): [float(v) for v in bars[k].fillna(0)] for k in ("Open", "High", "Low", "Close", "Volume")}}
        return found

    def expirations(self, symbol: str) -> list[str]:
        return self._keep(("expirations", symbol), lambda: list(yf.Ticker(symbol).options), 600)

    def chain(self, symbol: str, expiration: str) -> dict[tuple[str, float], dict[str, Any]]:
        """Bid, ask and last of every contract, by right and strike."""
        return self._keep(("chain", symbol, expiration), lambda: self._chain(symbol, expiration))

    def _chain(self, symbol: str, expiration: str) -> dict[tuple[str, float], dict[str, Any]]:
        got = yf.Ticker(symbol).option_chain(expiration)
        found = {}
        for right, table in (("C", got.calls), ("P", got.puts)):
            for row in table.to_dict("records"):
                found[(right, float(row["strike"]))] = {
                    "bid": number(row.get("bid")) or 0.0, "ask": number(row.get("ask")) or 0.0,
                    "last": number(row.get("lastPrice")), "interest": number(row.get("openInterest")),
                    "volume": number(row.get("volume")), "iv": number(row.get("impliedVolatility"))}
        return found

    def facts(self, symbol: str) -> dict[str, Any]:
        """Name, sector and the next earnings day. Missing ones are None. Nothing at all when Yahoo refuses."""
        return self._keep(("facts", symbol), lambda: self._facts(symbol), 6 * 3600)

    def _facts(self, symbol: str) -> dict[str, Any]:
        ticker, info, earnings = yf.Ticker(symbol), {}, None
        try:
            info = ticker.info or {}
        except Exception:  # Yahoo often refuses this page; the trade can go on without it
            pass
        try:
            days = (ticker.calendar or {}).get("Earnings Date") or []
            coming = [d for d in days if isinstance(d, date) and d >= self.now().date()]
            earnings = min(coming).isoformat() if coming else None
        except Exception:
            pass
        if not info.get("shortName"):
            return {}
        return {"name": info["shortName"], "sector": info.get("sector"), "earnings": earnings}
