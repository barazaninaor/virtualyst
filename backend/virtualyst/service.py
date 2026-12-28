"""Portfolios, trades and their valuation. Every amount comes from the fills, so nothing can drift apart."""
from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from math import gcd, inf
from typing import Any

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from virtualyst import db as t
from virtualyst import engine as e
from virtualyst.config import settings
from virtualyst.engine import Fill, Leg
from virtualyst.quotes import NEW_YORK

log = logging.getLogger(__name__)
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
LOCK = threading.RLock()  # one change at a time


class Refused(ValueError):
    """A request that cannot be done, with a reason for the user."""


@dataclass
class Trade:
    row: dict[str, Any]
    fills: list[Fill] = field(default_factory=list)
    income: float = 0.0
    ended: str = ""  # the source of the last fill
    entry: dict[str, Any] = field(default_factory=dict)

    @property
    def held(self) -> e.Quantities:
        return {leg: h.quantity for leg, h in e.holdings(self.fills).items() if h.quantity}

    @property
    def opening(self) -> list[Fill]:
        """The fills of the first order: the same time, and no leg twice."""
        found: dict[Leg, Fill] = {}
        for fill in self.fills:
            if fill.leg in found or fill.at != self.fills[0].at:
                break
            found[fill.leg] = fill
        return list(found.values())

    @property
    def cash(self) -> float:
        return e.cash_flow(self.fills) + self.income


def leg_name(symbol: str, leg: Leg) -> str:
    if not leg.right:
        return symbol
    return f"{symbol} {leg.expiration} {leg.strike:g} {'Call' if leg.right == 'C' else 'Put'}"


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def market_day(at: str) -> str:
    return datetime.fromisoformat(at).astimezone(NEW_YORK).date().isoformat()


class Service:
    def __init__(self, database: Engine, quotes: Any) -> None:
        self.database, self.quotes = database, quotes

    # Reading

    def _trades(self, db: Connection) -> list[Trade]:
        trades = {r["id"]: Trade(dict(r)) for r in
                  db.execute(select(t.trades).where(~t.trades.c.voided).order_by(t.trades.c.id)).mappings()}
        for r in db.execute(select(t.fills).order_by(t.fills.c.id)).mappings():
            if r["trade_id"] in trades:
                trades[r["trade_id"]].fills.append(
                    Fill(Leg(r["option_right"], r["strike"], r["expiration"]), r["quantity"], r["price"], r["fee"], r["at"]))
                trades[r["trade_id"]].ended = r["source"]
        for r in db.execute(select(t.entries)).mappings():
            if r["trade_id"] in trades:
                trades[r["trade_id"]].entry = {k: v for k, v in r.items() if k != "trade_id"}
        for r in db.execute(select(t.incomes)).mappings():
            if r["trade_id"] in trades:
                trades[r["trade_id"]].income += r["amount"]
        return list(trades.values())

    def _portfolio(self, db: Connection, portfolio: int) -> dict[str, Any]:
        row = db.execute(select(t.portfolios).where(t.portfolios.c.id == portfolio)).mappings().first()
        if row is None:
            raise Refused("This portfolio does not exist.")
        return dict(row)

    def _trade(self, db: Connection, trade: int) -> Trade:
        for item in self._trades(db):
            if item.row["id"] == trade:
                return item
        raise Refused("This trade does not exist.")

    # Prices

    def market_open(self, bars: dict[str, Any]) -> bool:
        """Open now, and the last price is from today, which also rules out holidays."""
        now = self.quotes.now()
        return (now.weekday() < 5 and time(9, 30) <= now.time() < time(16, 0)
                and any(b["day"] == now.date().isoformat() for b in bars.values()))

    def _marks(self, db: Connection, trades: list[Trade], bars: dict[str, Any]) -> dict[tuple[str, Leg], tuple[float, str]]:
        """A price for every open leg, with its kind: live, last, saved (by another computer, in the same trading day),
        old (saved on an earlier day) or cost."""
        saved = {r["contract"]: (r["price"], market_day(r["at"])) for r in db.execute(select(t.marks)).mappings()}
        latest = max((b["day"] for b in bars.values()), default="9999")
        found: dict[tuple[str, Leg], tuple[float, str]] = {}
        for trade in trades:
            symbol = trade.row["symbol"]
            for leg, held in e.holdings(trade.fills).items():
                if not held.quantity or (symbol, leg) in found:
                    continue
                name, price, kind = leg_name(symbol, leg), None, "live"
                if not leg.right:
                    price = bars[symbol]["price"] if symbol in bars else None
                else:
                    quote = self._contract(symbol, leg)
                    if quote and quote["bid"] > 0 and quote["ask"] > 0:
                        price = (quote["bid"] + quote["ask"]) / 2
                    elif quote and quote["last"] is not None:
                        price, kind = quote["last"], "last"
                if price is not None:
                    db.execute(delete(t.marks).where(t.marks.c.contract == name))
                    db.execute(insert(t.marks).values(contract=name, price=price, at=stamp(self.quotes.now())))
                else:
                    price, kind = held.average, "cost"
                    if name in saved:
                        price, kind = saved[name][0], "saved" if leg.right and saved[name][1] >= latest else "old"
                found[symbol, leg] = (price, kind)
        return found

    def _contract(self, symbol: str, leg: Leg) -> dict[str, Any] | None:
        try:
            return self.quotes.chain(symbol, leg.expiration).get((leg.right, leg.strike))
        except Exception as error:  # one missing chain must not hide the whole portfolio
            log.warning("No option prices for %s %s: %s", symbol, leg.expiration, type(error).__name__)
            return None

    def _has_chain(self, symbol: str, leg: Leg) -> bool:
        try:
            return bool(self.quotes.chain(symbol, leg.expiration))
        except Exception:
            return False

    def _bars(self, symbols: list[str]) -> dict[str, Any]:
        try:
            return self.quotes.stocks([*symbols, settings()["account"]["benchmark"]])
        except Exception as error:
            log.warning("No stock prices: %s", type(error).__name__)
            return {}

    def _facts(self, symbol: str) -> dict[str, Any]:
        try:
            found = self.quotes.facts(symbol)
        except Exception:
            found = {}
        return found or {"name": None, "sector": None, "earnings": None}

    # What the market does to a trade: dividends and expiration

    def _dividends(self, db: Connection, trades: list[Trade], bars: dict[str, Any]) -> None:
        for trade in trades:
            for day, each in bars.get(trade.row["symbol"], {}).get("dividends", {}).items():
                shares = sum(f.quantity for f in trade.fills if not f.leg.right and market_day(f.at) < day)
                if not shares:
                    continue
                known = select(t.incomes.c.id).where(t.incomes.c.trade_id == trade.row["id"], t.incomes.c.day == day)
                if db.execute(known).first() is None:
                    amount = round(shares * each, 2)
                    db.execute(insert(t.incomes).values(trade_id=trade.row["id"], day=day, amount=amount, kind="dividend"))
                    trade.income += amount

    def _expire(self, db: Connection, trades: list[Trade], bars: dict[str, Any]) -> None:
        """Settles expired options at the close of their last day. A lone sold put becomes shares, and so does a
        sold call that the shares of the same trade cover. Everything else settles in cash, which is worth the same."""
        now = self.quotes.now()
        for trade in trades:
            closes = bars.get(trade.row["symbol"], {}).get("closes", {})
            due = [leg for leg in trade.held if leg.right and (
                leg.expiration < now.date().isoformat()
                or (leg.expiration == now.date().isoformat() and now.time() >= time(16, 15)))]
            for leg in due:
                close = closes.get(leg.expiration)
                if close is None:
                    continue
                held = trade.held
                quantity, alone = held[leg], sum(1 for other in held if other.right) == 1
                worth = max(close - leg.strike, 0) if leg.right == "C" else max(leg.strike - close, 0)
                shares = -quantity * 100 * (1 if leg.right == "P" else -1)
                assigned = worth > 0 and quantity < 0 and alone and (
                    leg.right == "P" or held.get(Leg(), 0) >= -shares)
                self._add(db, trade, Fill(leg, -quantity, 0.0 if assigned else worth, 0.0, stamp(now)), "expiration")
                if assigned:
                    self._add(db, trade, Fill(Leg(), shares, leg.strike, 0.0, stamp(now)), "assignment")

    def _add(self, db: Connection, trade: Trade, fill: Fill, source: str) -> None:
        trade.fills.append(fill)
        trade.ended = source
        db.execute(insert(t.fills).values(
            trade_id=trade.row["id"], option_right=fill.leg.right, strike=fill.leg.strike, expiration=fill.leg.expiration,
            quantity=fill.quantity, price=fill.price, fee=fill.fee, at=fill.at, source=source))

    # Cash that is free

    def _free(self, starting: float, trades: list[Trade], price: Any) -> float:
        """Cash left after what short stocks and sold options could demand. Minus infinity: a sold call is not covered."""
        free = starting + sum(trade.cash for trade in trades)
        spare: dict[str, int] = defaultdict(int)
        for trade in trades:
            spare[trade.row["symbol"]] += max(trade.held.get(Leg(), 0), 0)
        needs = []
        for trade in trades:
            held, symbol = trade.held, trade.row["symbol"]
            own = max(held.get(Leg(), 0), 0)
            sold = e.naked_calls({leg: q for leg, q in held.items() if leg.right})
            missing = e.naked_calls(held)
            spare[symbol] -= min(own, sold)
            needs.append((held, symbol, missing))
        for held, symbol, missing in needs:
            stock = held.get(Leg(), 0)
            if stock < 0:
                free -= -stock * price(symbol, Leg()) * (1 + settings()["margin"]["short_stock_extra"])
            if missing > spare[symbol]:
                return -inf
            spare[symbol] -= missing
            free -= e.option_reserve(held, missing)
        return free

    # Trading

    def _fills(self, symbol: str, legs: list[dict[str, Any]]) -> tuple[list[Fill], list[str]]:
        """Turns requested legs into fills. Without a price it trades like a market order: a stock at its last price,
        an option bought at the ask and sold at the bid. That works only while the market is open."""
        cost, now = settings()["costs"], self.quotes.now()
        bars = self._bars([symbol])
        if symbol not in bars:
            raise Refused(f"No price was found for {symbol}.")
        is_open = self.market_open(bars)
        fills, sources = [], []
        for item in legs:
            leg = Leg(item.get("right"), item.get("strike"), item.get("expiration"))
            quantity, price = item["quantity"], item.get("price")
            if not quantity:
                raise Refused("The quantity cannot be zero.")
            if leg.right and (not leg.strike or not leg.expiration):
                raise Refused("An option needs a strike and an expiration.")
            if leg.right and leg.expiration < now.date().isoformat():
                raise Refused("This option already expired.")
            if price is None and not is_open:
                raise Refused("The market is closed. Trade during market hours, or enter the price yourself.")
            if leg.right:
                quote = self._contract(symbol, leg)
                if quote is None and (price is None or self._has_chain(symbol, leg)):
                    raise Refused(f"{leg_name(symbol, leg)} was not found." if self._has_chain(symbol, leg) else
                                  "Yahoo sends no option prices now. Enter the price of every leg yourself.")
                if price is None:
                    price = quote["ask"] if quantity > 0 else quote["bid"]
                    if price <= 0:
                        raise Refused(f"{leg_name(symbol, leg)} has no {'ask' if quantity > 0 else 'bid'} price now.")
                fee = abs(quantity) * cost["per_contract"]
            else:
                price = bars[symbol]["price"] if price is None else price
                fee = max(abs(quantity) * cost["per_share"], cost["stock_minimum"])
            fills.append(Fill(leg, quantity, round(price, 4), round(fee, 2), stamp(now)))
            sources.append("manual" if item.get("price") is not None else "market")
        if len({f.leg for f in fills}) != len(fills):
            raise Refused("The same leg appears twice.")
        return fills, sources

    def _price(self, db: Connection, trades: list[Trade], symbol: str) -> Any:
        bars = self._bars(sorted({x.row["symbol"] for x in trades if x.held} | {symbol}))
        marks = self._marks(db, trades, bars)
        return lambda name, leg: marks[name, leg][0] if (name, leg) in marks else bars[name]["price"]

    def preview(self, portfolio: int, order: dict[str, Any]) -> dict[str, Any]:
        with LOCK, self.database.begin() as db:
            return self._plan(db, portfolio, order)[0]

    def _plan(self, db: Connection, portfolio: int, order: dict[str, Any]) -> tuple[dict[str, Any], Trade, list[str]]:
        """The trade as it would be, with its limits, the cash it needs and the course rules it does not meet."""
        home, symbol = self._portfolio(db, portfolio), order["symbol"].upper().strip()
        if home["archived"]:
            raise Refused("This portfolio is archived.")
        if not SYMBOL.fullmatch(symbol):
            raise Refused("The symbol is not valid.")
        if not order["legs"]:
            raise Refused("Add at least one leg.")
        fills, sources = self._fills(symbol, order["legs"])
        facts = self._facts(symbol)
        trade = Trade({"id": 0, "portfolio_id": portfolio, "symbol": symbol, "thesis": order.get("thesis") or "",
                       "stop": order.get("stop"), "target": order.get("target"), "sector": facts["sector"],
                       "opened_at": fills[0].at}, fills)
        others = [x for x in self._trades(db) if x.row["portfolio_id"] == portfolio]
        price = self._price(db, [*others, trade], symbol)
        before, after = self._free(home["starting_cash"], others, price), self._free(home["starting_cash"], [*others, trade], price)
        if after == -inf:
            raise Refused("A sold call is not covered, so the loss has no limit. Buy a call further away, or hold the shares.")
        equity = home["starting_cash"] + sum(self._total(x, price) for x in others)
        profit, loss = e.result_range(fills) if e.one_expiration(trade.held) else (None, None)
        stock = trade.held == {Leg(): trade.held.get(Leg())}
        plan = {"symbol": symbol, "name": facts["name"], "strategy": e.shape(trade.held), "side": e.side(trade.held),
                "legs": [{"name": leg_name(symbol, f.leg), "quantity": f.quantity, "price": f.price} for f in fills],
                "cash": round(trade.cash, 2), "fees": round(e.fees(fills), 2),
                "max_profit": None if stock else _round(profit), "max_loss": None if stock else _round(loss),
                "free_before": round(before, 2), "free_after": round(after, 2), "enough": after >= 0,
                "earnings": facts["earnings"]}
        plan["warnings"] = self._warnings(home, trade, others, plan, equity, price)
        return plan, trade, sources

    def _total(self, trade: Trade, price: Any) -> float:
        return trade.cash + sum(q * leg.size * price(trade.row["symbol"], leg) for leg, q in trade.held.items())

    def _warnings(self, home: dict[str, Any], trade: Trade, others: list[Trade], plan: dict[str, Any],
                  equity: float, price: Any) -> list[str]:
        found, held, row = [], trade.held, trade.row
        rules, today = settings()["stocks"], self.quotes.now().date()
        soon = (date.fromisoformat(plan["earnings"]) - today).days if plan["earnings"] else None
        if not row["thesis"].strip():
            found.append("No reason is written for this trade.")
        if plan["name"] is None:
            found.append("The sector and the earnings date could not be checked. Look them up before the trade.")
        if plan["side"] == "Options":
            limits, loss = settings()["options"], plan["max_loss"]
            if home["rules"] != "long_term" and loss and 100 * loss / equity > limits["one_trade_percent"]:
                found.append(f"It can lose {100 * loss / equity:.1f}% of the portfolio. The course stops at {limits['one_trade_percent']}%.")
            last = max(leg.expiration for leg in held if leg.right)
            if plan["earnings"] and plan["earnings"] <= last:
                found.append(f"Earnings on {plan['earnings']}, before expiration.")
            return found
        size, entry = held[Leg()], trade.fills[0].price
        sign = 1 if size > 0 else -1
        same = sum(abs(x.held[Leg()]) * price(row["symbol"], Leg()) for x in others
                   if x.row["symbol"] == row["symbol"] and Leg() in x.held)
        part = 100 * (abs(size) * entry + same) / equity
        limit = settings()["long_term"]["single_position_percent"] if home["rules"] == "long_term" else rules["single_position_percent"]
        if part > limit:
            found.append(f"The position is {part:.1f}% of the portfolio. The limit is {limit}%.")
        if row["sector"]:
            sector = 100 * (abs(size) * entry + sum(abs(x.held.get(Leg(), 0)) * price(x.row["symbol"], Leg())
                                                   for x in others if x.row["sector"] == row["sector"] and Leg() in x.held)) / equity
            if sector > rules["sector_percent"]:
                found.append(f"{row['sector']} would be {sector:.0f}% of the portfolio. The limit is {rules['sector_percent']}%.")
        if home["rules"] == "long_term":
            return found
        stop, target = row["stop"], row["target"]
        if not stop:
            found.append("No stop is set.")
        if not target:
            found.append("No target is set.")
        if stop and sign * (entry - stop) <= 0:
            found.append("The stop is on the wrong side of the entry.")
        if target and sign * (target - entry) <= 0:
            found.append("The target is on the wrong side of the entry.")
        elif target:
            gain = 100 * sign * (target - entry) / entry
            if gain < rules["minimum_target_percent"]:
                found.append(f"The target is only {gain:.1f}% away. The course asks for {rules['minimum_target_percent']}%.")
            if stop and sign * (entry - stop) > 0:
                ratio = (target - entry) / (entry - stop)
                if ratio < rules["minimum_reward_risk"]:
                    found.append(f"The reward is {ratio:.1f} times the risk. The course asks for at least {rules['minimum_reward_risk']}.")
        if soon is not None and 0 <= soon <= rules["days_before_earnings"]:
            found.append(f"Earnings in {soon} days. The course does not enter within {rules['days_before_earnings']} days.")
        return found

    def open(self, portfolio: int, order: dict[str, Any]) -> int:
        with LOCK, self.database.begin() as db:
            plan, trade, sources = self._plan(db, portfolio, order)
            if not plan["enough"]:
                raise Refused(f"Not enough free cash. It is short by ${-plan['free_after']:,.0f}.")
            row = {k: v for k, v in trade.row.items() if k != "id"}
            trade.row["id"] = db.execute(insert(t.trades).values(**row, voided=False)).inserted_primary_key[0]
            fills, trade.fills = trade.fills, []
            for fill, source in zip(fills, sources, strict=True):
                self._add(db, trade, fill, source)
            bar = self._bars([trade.row["symbol"]]).get(trade.row["symbol"])
            spot = bar["price"] if bar else None
            greeks = self._greeks({f.leg: (f.quantity, f.price) for f in trade.fills}, spot)[1]
            db.execute(insert(t.entries).values(trade_id=trade.row["id"], spot=spot, stop=row["stop"],
                                                earnings=plan["earnings"], **greeks))
            return trade.row["id"]

    def change(self, trade_id: int, legs: list[dict[str, Any]]) -> None:
        """Adds legs to an open trade: to close part of it, to add to it, or to roll an option."""
        with LOCK, self.database.begin() as db:
            trade = self._trade(db, trade_id)
            if not trade.held:
                raise Refused("This trade is already closed.")
            fills, sources = self._fills(trade.row["symbol"], legs)
            home = self._portfolio(db, trade.row["portfolio_id"])
            trades = [x for x in self._trades(db) if x.row["portfolio_id"] == home["id"]]
            mine = next(x for x in trades if x.row["id"] == trade_id)
            closing = all(mine.held.get(f.leg, 0) * f.quantity < 0 and abs(f.quantity) <= abs(mine.held[f.leg]) for f in fills)
            mine.fills = [*mine.fills, *fills]
            free = self._free(home["starting_cash"], trades, self._price(db, trades, trade.row["symbol"]))
            if free == -inf:
                raise Refused("A sold call would stay without cover. Close it first, or in the same step.")
            if free < 0 and not closing:
                raise Refused(f"Not enough free cash. It is short by ${-free:,.0f}.")
            for fill, source in zip(fills, sources, strict=True):
                self._add(db, trade, fill, source)

    def close(self, trade_id: int, percent: float = 100, prices: dict[str, float] | None = None) -> None:
        with LOCK:
            with self.database.begin() as db:
                trade = self._trade(db, trade_id)
            legs = []
            for leg, quantity in trade.held.items():
                part = quantity if percent >= 100 else int(quantity * percent / 100)
                if part:
                    legs.append({"right": leg.right, "strike": leg.strike, "expiration": leg.expiration, "quantity": -part,
                                 "price": (prices or {}).get(leg_name(trade.row["symbol"], leg))})
            if not legs:
                raise Refused("There is nothing to close.")
            self.change(trade_id, legs)

    def edit(self, trade_id: int, changes: dict[str, Any]) -> None:
        with LOCK, self.database.begin() as db:
            self._trade(db, trade_id)
            allowed = {k: v for k, v in changes.items() if k in ("stop", "target", "thesis")}
            if allowed:
                db.execute(update(t.trades).where(t.trades.c.id == trade_id).values(**allowed))

    def void(self, trade_id: int, reason: str) -> None:
        """Takes a mistaken entry out of every number. The row stays in the database with the reason."""
        with LOCK, self.database.begin() as db:
            self._trade(db, trade_id)
            db.execute(update(t.trades).where(t.trades.c.id == trade_id).values(voided=True, void_reason=reason))

    # Portfolios

    def seed(self) -> None:
        """The first portfolios, one for each strategy. Runs only when there are none."""
        with LOCK, self.database.begin() as db:
            if db.execute(select(func.count()).select_from(t.portfolios)).scalar():
                return
            for item in settings()["portfolio"]:
                db.execute(insert(t.portfolios).values(**item, starting_cash=settings()["account"]["starting_cash"],
                                                       created_at=stamp(self.quotes.now()), archived=False))

    def create(self, name: str, goal: str, rules: str, starting_cash: float) -> int:
        with LOCK, self.database.begin() as db:
            if db.execute(select(t.portfolios.c.id).where(func.lower(t.portfolios.c.name) == name.lower())).first():
                raise Refused("A portfolio with this name exists.")
            return db.execute(insert(t.portfolios).values(
                name=name, goal=goal, rules=rules, starting_cash=starting_cash,
                created_at=stamp(self.quotes.now()), archived=False)).inserted_primary_key[0]

    def update(self, portfolio: int, changes: dict[str, Any]) -> None:
        with LOCK, self.database.begin() as db:
            home = self._portfolio(db, portfolio)
            if "starting_cash" in changes and changes["starting_cash"] != home["starting_cash"]:
                if db.execute(select(t.trades.c.id).where(t.trades.c.portfolio_id == portfolio)).first():
                    raise Refused("The starting cash cannot change after the first trade.")
                db.execute(delete(t.snapshots).where(t.snapshots.c.portfolio_id == portfolio))
            if changes.get("archived") and any(x.held for x in self._trades(db) if x.row["portfolio_id"] == portfolio):
                raise Refused("Close the open trades first.")
            db.execute(update(t.portfolios).where(t.portfolios.c.id == portfolio).values(**changes))

    # The whole picture

    def overview(self) -> dict[str, Any]:
        with LOCK, self.database.begin() as db:
            homes = [dict(r) for r in db.execute(select(t.portfolios).order_by(t.portfolios.c.id)).mappings()]
            trades = self._trades(db)
            bars = self._bars(sorted({x.row["symbol"] for x in trades if x.held}))
            self._dividends(db, [x for x in trades if x.held], bars)
            self._expire(db, trades, bars)
            marks = self._marks(db, trades, bars)
            bench = bars.get(settings()["account"]["benchmark"])
            result = [self._report(db, h, [x for x in trades if x.row["portfolio_id"] == h["id"]], bars, marks, bench)
                      for h in homes]
            return {"updated": stamp(self.quotes.now()), "market_open": self.market_open(bars),
                    "prices": bench is not None, "benchmark": settings()["account"]["benchmark"], "portfolios": result}

    def _report(self, db: Connection, home: dict[str, Any], trades: list[Trade], bars: dict[str, Any],
                marks: dict[tuple[str, Leg], tuple[float, str]], bench: dict[str, Any] | None) -> dict[str, Any]:
        def price(symbol: str, leg: Leg) -> float:
            return marks[symbol, leg][0]

        equity = home["starting_cash"] + sum(self._total(x, price) for x in trades)
        rows = [self._row(home, x, bars, marks, equity) for x in trades]
        kinds = [kind for x in trades for leg in x.held for kind in [marks[x.row["symbol"], leg][1]]]
        if bench and "old" not in kinds and "cost" not in kinds and not home["archived"]:
            db.execute(delete(t.snapshots).where(t.snapshots.c.portfolio_id == home["id"], t.snapshots.c.day == bench["day"]))
            db.execute(insert(t.snapshots).values(portfolio_id=home["id"], day=bench["day"], equity=round(equity, 2),
                                                  benchmark=bench["price"]))
        history = [dict(r) for r in db.execute(
            select(t.snapshots.c.day, t.snapshots.c.equity, t.snapshots.c.benchmark)
            .where(t.snapshots.c.portfolio_id == home["id"]).order_by(t.snapshots.c.day)).mappings()]
        earlier = [h for h in history if not bench or h["day"] < bench["day"]]
        values = {"long": 0.0, "short": 0.0, "options": 0.0}
        for x in trades:
            for leg, q in x.held.items():
                worth = q * leg.size * price(x.row["symbol"], leg)
                values["options" if leg.right else "long" if q > 0 else "short"] += worth
        cash = home["starting_cash"] + sum(x.cash for x in trades)
        return {**{k: home[k] for k in ("id", "name", "goal", "rules", "starting_cash", "created_at", "archived")},
                "equity": round(equity, 2), "cash": round(cash, 2),
                "free": _round(self._free(home["starting_cash"], trades, price)),
                "return_percent": round(100 * (equity / home["starting_cash"] - 1), 2),
                "benchmark_percent": round(100 * (history[-1]["benchmark"] / history[0]["benchmark"] - 1), 2) if history else None,
                "day_change": round(equity - (earlier[-1]["equity"] if earlier else home["starting_cash"]), 2),
                "values": {k: round(v, 2) for k, v in values.items()},
                "drawdown": _drawdown([home["starting_cash"], *(h["equity"] for h in history)]),
                "stats": _stats(rows), "history": history,
                "open": [r for r in rows if r["legs"]], "closed": [r for r in rows if not r["legs"]][::-1]}

    def _greeks(self, legs: dict[Leg, tuple[int, float]], spot: float | None) -> tuple[dict[Leg, dict[str, float]], dict[str, float | None]]:
        """IV and Greeks from the prices: of one contract for each leg, and of the whole trade (100 shares a contract)."""
        today, rate = self.quotes.now().date(), settings()["options"]["risk_free_rate"]
        names, single = ("delta", "gamma", "theta", "vega"), {}
        for leg, (_, price) in legs.items():
            if leg.right:
                left = e.years_left(leg.expiration, today)
                iv = e.implied_vol(leg.right, price, spot, leg.strike, left, rate) if spot else None
                if iv:
                    greeks = e.model(leg.right, spot, leg.strike, left, iv, rate)
                    single[leg] = {"iv": round(100 * iv, 1), **{k: round(greeks[k], 4) for k in names}}
        options = [leg for leg in legs if leg.right]
        if len(single) != len(options):
            return single, dict.fromkeys(("iv", *names))
        whole = {k: sum(legs[leg][0] * 100 * single[leg][k] for leg in options) for k in names}
        whole["delta"] += sum(q for leg, (q, _) in legs.items() if not leg.right)
        return single, {"iv": round(sum(x["iv"] for x in single.values()) / len(single), 1) if single else None,
                        **{k: round(v, 2) for k, v in whole.items()}}

    def _row(self, home: dict[str, Any], trade: Trade, bars: dict[str, Any],
             marks: dict[tuple[str, Leg], tuple[float, str]], equity: float) -> dict[str, Any]:
        row, symbol, held = trade.row, trade.row["symbol"], trade.held
        today = self.quotes.now().date()
        spot = bars[symbol]["price"] if symbol in bars else None
        previous = bars[symbol]["previous"] if symbol in bars else None
        books = e.holdings(trade.fills)
        first = {f.leg: f.quantity for f in trade.opening}
        single, greeks = self._greeks({leg: (q, marks[symbol, leg][0]) for leg, q in held.items()}, spot)
        legs = []
        for leg, q in held.items():
            mark, kind = marks[symbol, leg]
            item = {"name": leg_name(symbol, leg), "right": leg.right, "strike": leg.strike, "expiration": leg.expiration,
                    "quantity": q, "average": round(books[leg].average, 4), "price": round(mark, 4), "price_kind": kind,
                    "value": round(q * leg.size * mark, 2), "pnl": round(q * leg.size * (mark - books[leg].average), 2)}
            legs.append(item | single.get(leg, {}))
        value = sum(leg["value"] for leg in legs)
        pnl = trade.cash + value
        realized = sum(h.realized for h in books.values()) - e.fees(trade.fills) + trade.income
        shown = held or first
        options = any(leg.right for leg in shown)
        ranged = options and e.one_expiration(shown)
        profit, loss = e.result_range(trade.fills if held else trade.opening) if ranged else (None, None)
        basis = sum(abs(f.quantity) * f.price * f.leg.size for f in trade.opening)
        expirations = [leg.expiration for leg in held if leg.right]
        contracts = sorted((leg for leg in shown if leg.right), key=lambda leg: (leg.expiration, leg.strike, leg.right))
        entry, out, quantity = self._sides(trade)
        until = today if held else date.fromisoformat(market_day(trade.fills[-1].at))
        begin = trade.entry.get("stop")
        risk = abs(entry - begin) * abs(quantity) if begin and entry and not options else None
        sold = [abs(leg.strike / spot - 1) * (1 if (spot < leg.strike) == (leg.right == "C") else -1)
                for leg in held if leg.right and held[leg] < 0] if spot else []
        found = {"id": row["id"], "symbol": symbol, "strategy": e.shape(held if held else first), "side": e.side(first),
                 "thesis": row["thesis"], "stop": row["stop"], "target": row["target"], "sector": row["sector"],
                 "opened_at": row["opened_at"], "closed_at": None if held else trade.fills[-1].at, "spot": spot,
                 "legs": legs, "value": round(value, 2), "pnl": round(pnl, 2), "realized": round(realized, 2),
                 "unrealized": round(pnl - realized, 2), "fees": round(e.fees(trade.fills), 2), "income": round(trade.income, 2),
                 "pnl_percent": round(100 * pnl / basis, 2) if basis and e.side(first) != "Options" else None,
                 "max_profit": _round(profit), "max_loss": _round(loss),
                 "days_left": (date.fromisoformat(min(expirations)) - today).days if expirations else None,
                 **(greeks if held else dict.fromkeys(greeks)), "at_entry": trade.entry,
                 "days_held": (until - date.fromisoformat(market_day(trade.fills[0].at))).days,
                 "day_percent": round(100 * (spot / previous - 1), 2) if spot and previous else None,
                 "quantity": gcd(*(shown[leg] for leg in contracts)) if options else held.get(Leg(), quantity),
                 "entry_price": None if options else _round(books[Leg()].average if held else entry),
                 "exit_price": None if options or held else _round(out), "cost": round(basis, 2),
                 "weight": round(100 * abs(value) / equity, 1) if held else None,
                 "risk_multiple": round(pnl / risk, 2) if risk else None,
                 "contracts": [{"quantity": shown[leg], "right": leg.right, "strike": leg.strike, "expiration": leg.expiration}
                               for leg in contracts],
                 "premium": round(-sum(f.quantity * f.price * 100 for f in trade.opening if f.leg.right), 2) if options else None,
                 "breakevens": e.breakevens(held, trade.cash) if held and ranged else [],
                 "sold_distance": round(100 * min(sold), 1) if sold else None,
                 "of_max_profit": round(100 * pnl / profit) if ranged and profit and profit != inf and profit > 0 else None,
                 "return_on_risk": round(100 * pnl / loss, 1) if ranged and loss and loss != inf and loss > 0 else None,
                 "risk_weight": round(100 * loss / equity, 1) if held and ranged and loss and loss != inf and loss > 0 else None,
                 "ended": None if held else {"expiration": "Expired", "assignment": "Assigned"}.get(trade.ended, "Closed"),
                 "fills": [{"name": leg_name(symbol, f.leg), "quantity": f.quantity, "price": f.price, "fee": f.fee, "at": f.at}
                           for f in trade.fills]}
        found["alerts"] = self._alerts(home, trade, found, bars.get(symbol), equity) if held else []
        return found

    def _sides(self, trade: Trade) -> tuple[float | None, float | None, int]:
        """Average price in and out of the stock, and all the shares that went in."""
        fills = [f for f in trade.fills if not f.leg.right]
        if not fills:
            return None, None, 0
        into = [f for f in fills if f.quantity * fills[0].quantity > 0]
        away = [f for f in fills if f.quantity * fills[0].quantity < 0]
        average = [sum(f.quantity * f.price for f in part) / sum(f.quantity for f in part) if part else None for part in (into, away)]
        return average[0], average[1], sum(f.quantity for f in into)

    def _alerts(self, home: dict[str, Any], trade: Trade, row: dict[str, Any], bar: dict[str, Any] | None,
                equity: float) -> list[str]:
        """Reasons to look at a trade now, from the rules of the courses. They are not orders."""
        found, held, spot = [], trade.held, row["spot"]
        for day, ratio in (bar or {}).get("splits", {}).items():
            if day > market_day(trade.fills[0].at):
                found.append(f"The stock split {ratio:g} to 1 on {day}. The quantities here were not changed.")
        if any(leg["price_kind"] in ("old", "cost") for leg in row["legs"]):
            found.append("No current price, so the value is not up to date.")
        if spot and Leg() in held:
            sign, average = (1 if held[Leg()] > 0 else -1), e.holdings(trade.fills)[Leg()].average
            if row["stop"] and sign * (spot - row["stop"]) <= 0:
                found.append(f"The price passed the stop of {row['stop']:g}.")
            if row["target"] and sign * (spot - row["target"]) >= 0:
                found.append(f"The price reached the target of {row['target']:g}.")
            gain, rules = 100 * sign * (spot - average) / average, settings()["stocks"]
            if home["rules"] == "swing" and gain >= rules["protect_from_gain_percent"]:
                level = spot - (spot - average) * rules["protect_risk_of_gain_percent"] / 100
                if not row["stop"] or sign * (row["stop"] - level) < 0:
                    found.append(f"It gained {gain:.0f}%. The course would move the stop to about {level:.2f}.")
        options = [leg for leg in held if leg.right]
        if not options:
            return found
        limits, profit, loss = settings()["options"], row["max_profit"], row["max_loss"]
        share = limits["take_profit_share_iron_butterfly" if row["strategy"] == "Iron Butterfly" else "take_profit_share"]
        if profit and row["pnl"] >= share * profit > 0:
            found.append(f"It earned {100 * row['pnl'] / profit:.0f}% of its maximum profit. The course closes at {100 * share:.0f}%.")
        if home["rules"] != "long_term" and loss and row["pnl"] <= -limits["stop_loss_share"] * loss:
            found.append(f"It lost {-100 * row['pnl'] / loss:.0f}% of the most it can lose.")
        for leg in options:
            if spot and held[leg] < 0 and (spot > leg.strike if leg.right == "C" else spot < leg.strike):
                found.append(f"The sold {leg.strike:g} {'call' if leg.right == 'C' else 'put'} is in the money.")
        if row["days_left"] < 0:
            found.append("It expired and waits for a closing price.")
        elif row["days_left"] <= limits["days_left_warning"]:
            found.append("It expires today." if not row["days_left"] else f"Days to expiration: {row['days_left']}.")
        return found

    def options(self, symbol: str, expiration: str | None) -> dict[str, Any]:
        """The expirations of a symbol, and the contracts of one of them near the price."""
        symbol = symbol.upper().strip()
        if not SYMBOL.fullmatch(symbol):
            raise Refused("The symbol is not valid.")
        bars = self._bars([symbol])
        if symbol not in bars:
            raise Refused(f"No price was found for {symbol}.")
        try:
            days = self.quotes.expirations(symbol)
        except Exception as error:
            raise Refused("The option prices are not available now.") from error
        found = {"symbol": symbol, "price": round(bars[symbol]["price"], 2), "day": bars[symbol]["day"],
                 "market_open": self.market_open(bars), "expirations": days, "expiration": None, "contracts": []}
        if days:
            wanted = (self.quotes.now().date() + timedelta(days=30)).isoformat()
            found["expiration"] = expiration if expiration in days else next((d for d in days if d >= wanted), days[-1])
            try:
                chain = self.quotes.chain(symbol, found["expiration"])
            except Exception as error:
                raise Refused("The option prices are not available now.") from error
            found["contracts"] = [{"right": right, "strike": strike, **quote} for (right, strike), quote in sorted(chain.items())]
        return found


def _round(value: float | None) -> float | None:
    return None if value is None or abs(value) == inf else round(value, 2)


def _drawdown(values: list[float]) -> float:
    """The largest fall from a high, in percent."""
    high, worst = values[0], 0.0
    for value in values:
        high = max(high, value)
        worst = max(worst, 100 * (high - value) / high)
    return round(worst, 2)


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    results = [r["pnl"] for r in rows if not r["legs"]]
    wins, losses = [x for x in results if x > 0], [x for x in results if x <= 0]
    return {"closed": len(results), "win_rate": round(100 * len(wins) / len(results)) if results else None,
            "average_win": round(sum(wins) / len(wins), 2) if wins else None,
            "average_loss": round(sum(losses) / len(losses), 2) if losses else None,
            "profit_factor": round(sum(wins) / -sum(losses), 2) if wins and sum(losses) < 0 else None,
            "expectancy": round(sum(results) / len(results), 2) if results else None}
