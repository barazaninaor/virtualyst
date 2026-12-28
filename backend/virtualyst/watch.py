"""The watch in the cloud: follows prices, manages the virtual trades, opens new ones by fixed rules, and sends alerts.

It has no broker and cannot send a real order. The numbers of every rule are in config.toml under [watch].
Logs on GitHub are public, so a run prints only how many things happened."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta
from math import sqrt
from typing import Any

from sqlalchemy import delete, insert, select

from virtualyst import db as t
from virtualyst import engine as e
from virtualyst import sites
from virtualyst.config import settings
from virtualyst.quotes import NEW_YORK
from virtualyst.service import Refused, Service, stamp
from virtualyst.telegram import Telegram

log = logging.getLogger(__name__)
SESSION = 390  # minutes
UNKNOWN = "could not be checked"  # the service says so when Yahoo sends no facts


def average(values: list[float], count: int) -> float | None:
    return sum(values[-count:]) / count if len(values) >= count else None


class Today:
    """The candle of today against the days before it."""

    def __init__(self, bars: dict[str, list[Any]], now: datetime) -> None:
        self.price, self.open, self.high, self.low = (bars[k][-1] for k in ("close", "open", "high", "low"))
        self.closes = bars["close"][:-1]
        self.before = self.closes[-1]
        ranges = [max(h, c) - min(low, c) for h, low, c in
                  zip(bars["high"][-15:-1], bars["low"][-15:-1], bars["close"][-16:-2], strict=True)]
        self.atr = sum(ranges) / len(ranges)
        self.change = 100 * (self.price / self.before - 1)
        self.gap = 100 * (self.open / self.before - 1)
        minutes = (now - now.replace(hour=9, minute=30, second=0, microsecond=0)).total_seconds() / 60
        usual = average(bars["volume"][:-1], 63) or 0
        self.pace = bars["volume"][-1] / (usual * min(max(minutes / SESSION, 0.05), 1)) if usual else 0
        self.floor = min(bars["low"][-61:-1])
        self.sma50, self.sma200 = average(self.closes, 50), average(self.closes, 200)
        self.upper_half = self.price >= (self.high + self.low) / 2


def signed(amount: float) -> str:
    return f"{'-' if amount < 0 else '+'}${abs(amount):,.0f}"


class Watch:
    def __init__(self, service: Service, telegram: Telegram | None = None, lists: Any = sites) -> None:
        self.service, self.telegram, self.lists = service, telegram or Telegram(), lists
        self.rules, self.now = settings()["watch"], service.quotes.now()
        self.options_ready = self.now.time() >= time.fromisoformat(self.rules["options_from"])
        self.messages: list[str] = []
        self.opened = self.closed = 0

    # Memory

    def recall(self, key: str) -> tuple[Any, datetime | None]:
        with self.service.database.begin() as db:
            row = db.execute(select(t.memory).where(t.memory.c.key == key)).mappings().first()
        return (json.loads(row["value"]), datetime.fromisoformat(row["at"])) if row else (None, None)

    def remember(self, key: str, value: Any) -> None:
        with self.service.database.begin() as db:
            db.execute(delete(t.memory).where(t.memory.c.key == key))
            db.execute(insert(t.memory).values(key=key, value=json.dumps(value), at=stamp(self.now)))

    def first_time(self, key: str) -> bool:
        """True once a day for each key."""
        if key in self.given:
            return False
        self.given.append(key)
        return True

    def site(self, name: str) -> dict[str, Any]:
        """The lists of a site. They are read again after 3 hours, and an old copy serves when the site fails."""
        saved, at = self.recall(name)
        if self.lists.ready() and (at is None or self.now - at > timedelta(hours=3)):
            try:
                saved = getattr(self.lists, name)()
                self.remember(name, saved)
            except Exception as error:
                log.warning("No lists from %s: %s", name, type(error).__name__)
                if self.first_time(f"site:{name}"):
                    self.messages.append(f"⚠️ The lists of {name.capitalize()} could not be read today. The last ones stay in use.")
        return saved or {}

    # A run

    def run(self) -> str:
        if not self.rules["enabled"]:
            return "The watch is off"
        day = self.now.date().isoformat()
        saved, _ = self.recall("given")
        self.given: list[str] = saved["keys"] if saved and saved["day"] == day else []
        picture = self.service.overview()
        if not picture["prices"]:
            return "No prices"
        try:
            if picture["market_open"]:
                self.manage(picture)
                self.look_for_trades()
            elif self.now.weekday() < 5 and self.now.time() >= time(16, 5) and self.traded_today() and self.first_time("summary"):
                self.summary(picture)
        finally:
            self.report(day)
        return f"Market open: {picture['market_open']}. Opened {self.opened}, closed {self.closed}, messages {len(self.messages)}"

    def traded_today(self) -> bool:
        name = settings()["account"]["benchmark"]
        return self.service.quotes.stocks([name])[name]["day"] == self.now.date().isoformat()

    def report(self, day: str) -> None:
        sent = True
        if self.telegram.token:
            try:
                chat, _ = self.recall("telegram")
                if chat is None and (chat := self.telegram.find_chat()) is not None:
                    self.remember("telegram", chat)
                    self.telegram.send(chat, "✅ Virtualyst is connected. Alerts about the virtual portfolios will arrive here.")
                if chat is None:
                    log.warning("%s", self.telegram.problem())
                elif self.messages:
                    self.telegram.send(chat, "\n\n".join(self.messages))
            except RuntimeError as error:
                log.warning("%s", error)
                sent = False
        else:
            log.warning("TELEGRAM_TOKEN is empty, so no message can be sent")
        if not sent and "summary" in self.given:
            self.given.remove("summary")  # try the summary again in the next run
        self.remember("given", {"day": day, "keys": self.given})

    # Open trades

    def manage(self, picture: dict[str, Any]) -> None:
        limits, stocks = settings()["options"], settings()["stocks"]
        for home in picture["portfolios"]:
            for row in home["open"]:
                # A bought option that nobody bids for is worth nothing when the trade closes now.
                dead = {leg["name"]: 0.0 for leg in row["legs"] if leg["right"] and leg["quantity"] > 0 and leg["price_kind"] == "last"}
                fresh = all(leg["price_kind"] == "live" or leg["name"] in dead for leg in row["legs"])
                pnl = row["pnl"] - sum(leg["value"] for leg in row["legs"] if leg["name"] in dead)
                stock = len(row["legs"]) == 1 and row["legs"][0]["right"] is None
                reason = None
                if stock and fresh:
                    sign, spot = 1 if row["quantity"] > 0 else -1, row["spot"]
                    if row["stop"] and sign * (spot - row["stop"]) <= 0:
                        reason = f"The price (${spot:.2f}) passed the stop at ${row['stop']:g}"
                    elif row["target"] and sign * (spot - row["target"]) >= 0:
                        reason = f"The price (${spot:.2f}) reached the target at ${row['target']:g}"
                    elif home["rules"] == "swing":
                        entry = row["entry_price"]
                        if 100 * sign * (spot - entry) / entry >= stocks["protect_from_gain_percent"]:
                            level = round(spot - (spot - entry) * stocks["protect_risk_of_gain_percent"] / 100, 2)
                            if not row["stop"] or sign * (level - row["stop"]) > 0:
                                self.service.edit(row["id"], {"stop": level})
                                if self.first_time(f"stop:{row['id']}"):
                                    self.messages.append(f"🔒 {row['symbol']} ({home['name']}): the stop was raised to "
                                                         f"${level:g} to protect the profit."
                                                         if sign > 0 else
                                                         f"🔒 {row['symbol']} ({home['name']}): the stop was lowered to "
                                                         f"${level:g} to protect the profit.")
                                continue
                elif home["rules"] == "options" and fresh and not stock and self.options_ready and self.narrow(row):
                    share = limits["take_profit_share_iron_butterfly" if row["strategy"] == "Iron Butterfly" else "take_profit_share"]
                    if row["max_profit"] and pnl >= share * row["max_profit"] > 0:
                        reason = f"{100 * pnl / row['max_profit']:.0f}% of the maximum profit was reached"
                    elif row["max_loss"] and pnl <= -limits["stop_loss_share"] * row["max_loss"]:
                        reason = "The loss reached the course's limit"
                    elif row["days_left"] is not None and row["days_left"] <= self.rules["options"]["exit_days"]:
                        reason = f"Days left to expiration: {row['days_left']}"
                if reason:
                    self.close(home, row, reason, dead)
                    continue
                for text in row["alerts"]:
                    if self.first_time(f"alert:{row['id']}:{text[:24]}"):
                        self.messages.append(f"👀 {row['symbol']} ({home['name']}): {text}")

    def narrow(self, row: dict[str, Any]) -> bool:
        """The sold options have a real price. A wide quote would look like a large loss or a large win."""
        for leg in row["legs"]:
            if leg["right"] and leg["quantity"] < 0:
                quote = self.service.quotes.chain(row["symbol"], leg["expiration"]).get((leg["right"], leg["strike"]))
                if not quote or quote["ask"] - quote["bid"] > max(0.3, 0.25 * (quote["ask"] + quote["bid"]) / 2):
                    return False
        return True

    def close(self, home: dict[str, Any], row: dict[str, Any], reason: str, prices: dict[str, float]) -> None:
        try:
            self.service.close(row["id"], prices=prices)
        except Refused as error:
            if self.first_time(f"close:{row['id']}"):
                self.messages.append(f"⚠️ {row['symbol']} ({home['name']}): this trade should be closed ({reason}), but it "
                                     f"did not work: {error}")
            return
        self.closed += 1
        after = next(r for p in self.service.overview()["portfolios"] for r in p["closed"] if r["id"] == row["id"])
        color = "🟢" if after["pnl"] > 0 else "🔴"
        self.messages.append(f"{color} Virtual trade closed: {row['symbol']}, {row['strategy']} ({home['name']})\n"
                             f"Result: {signed(after['pnl'])}. {reason}.")

    # New trades

    def look_for_trades(self) -> None:
        homes = {p["id"]: p for p in self.service.overview()["portfolios"]}
        self.homes = {k: homes[n] for k, n in self.rules["portfolios"].items() if n in homes and not homes[n]["archived"]}
        proofit, nalpha = self.site("proofit"), self.site("nalpha").get("rows", [])
        screens = proofit.get("screens", {}) if proofit.get("session") and (
            self.now.date() - date.fromisoformat(proofit["session"])).days <= self.rules["list_age_days"] else {}
        if proofit and not screens and self.first_time("old lists"):
            self.messages.append("⚠️ The last Proofit scan is too old, so it opens no trades. It updates when the computer is on.")
        good = {name: [m for m in found if (m["price"] or 0) >= self.rules["minimum_price"]
                       and (m["average_volume"] or 0) >= self.rules["minimum_volume"] and m["level"]]
                for name, found in screens.items()}
        squeezable = {m["symbol"] for name in ("squeeze", "covering") for m in screens.get(name, [])}
        falling = [r for r in nalpha if r["kind"] != "etf" and r["symbol"] not in squeezable
                   and (r["m3"] or 0) < -10 and (r["m6"] or 0) < -10 and (r["last"] or 0) >= self.rules["minimum_price"]]
        premium = [r for r in nalpha if (r["iv_rank"] or 0) >= self.rules["options"]["iv_rank"]
                   and (r["liquidity"] or 0) >= self.rules["options"]["liquidity"]]
        wanted, _ = self.recall("long_term")  # the owner's own list. It is only in the database, because the code is public
        bench = settings()["account"]["benchmark"]
        symbols = {bench, *(wanted or []), *(m["symbol"] for found in good.values() for m in found),
                   *(r["symbol"] for r in [*falling, *premium])}
        day, self.today = self.now.date().isoformat(), {}
        for name, bars in self.service.quotes.history(sorted(symbols)).items():
            if len(bars["day"]) >= 70 and bars["day"][-1] == day:
                self.today[name] = Today(bars, self.now)
        self.market(bench)
        self.swing(good, falling)
        if self.options_ready and self.now.time() <= time(15, 50):
            self.sell_premium(premium, bench)
            self.sell_puts(wanted or [])
        self.read_analystick(wanted or [])  # last, because it is slow

    def market(self, bench: str) -> None:
        bar = self.today.get(bench)
        if bar and abs(bar.change) >= 1.5 and self.first_time("market"):
            self.messages.append(f"📉📈 The whole market is moving: {bench} {bar.change:+.1f}% today.")

    def swing(self, good: dict[str, list[dict[str, Any]]], falling: list[dict[str, Any]]) -> None:
        rules, late = self.rules, self.now.time() >= time.fromisoformat(self.rules["late_from"])
        plans: list[tuple[str, dict[str, Any], float, str]] = []  # portfolio, candidate, level, reason
        strong = {name: [m for m in found if (m["score"] or 0) >= rules["minimum_score"]] for name, found in good.items()}
        for kind, names in (("breakouts", ("breakout", "flag")), ("squeezes", ("squeeze",))):
            for item in (m for name in names for m in strong.get(name, [])):
                bar = self.today.get(item["symbol"])
                if bar and bar.price > item["level"] and bar.pace >= rules["volume_pace"]:
                    plans.append((kind, item, item["level"], f"Above {item['level']:g} on {bar.pace:.1f}x volume. {item['headline']}"))
        for item in strong.get("pullback", []):
            bar = self.today.get(item["symbol"])
            if bar and item["level"] < bar.price <= item["level"] * 1.03 and bar.change > 0 and bar.upper_half:
                plans.append(("pullbacks", item, item["level"], f"Holds support near {item['level']:g} and rises. {item['headline']}"))
        for item in {m["symbol"]: m for found in good.values() for m in found}.values():
            bar = self.today.get(item["symbol"])
            if bar and bar.gap >= rules["gap_percent"] and bar.pace >= rules["gap_volume_pace"] and bar.low > bar.before and bar.upper_half:
                plans.append(("gaps", item, bar.before, f"Gap of {bar.gap:.1f}% that stayed open, on {bar.pace:.1f}x volume"))
        for row in falling:
            bar = self.today.get(row["symbol"])
            if (bar and bar.sma50 and bar.sma200 and bar.price < bar.floor and bar.sma50 < bar.sma200
                    and bar.pace >= rules["volume_pace"]):
                plans.append(("shorts", {**row, "next_earnings": row["earnings"], "identity": None, "score": 4}, bar.floor,
                              f"Fell below its 60-day low of {bar.floor:.2f} on {bar.pace:.1f}x volume, in a falling trend"))
        for kind, item, level, reason in sorted(plans, key=lambda p: -(p[1]["score"] or 0)):
            if late:
                self.trade_stock(kind, item, level, reason)
            elif kind != "pullbacks" and self.first_time(f"early:{kind}:{item['symbol']}"):
                bar = self.today[item["symbol"]]
                name = {"breakouts": "Breakout", "squeezes": "Breakout with many short sellers", "gaps": "Open gap",
                        "shorts": "Break below support"}[kind]
                self.messages.append(f"👀 {item['symbol']}: {name}, not confirmed at the close yet.\n"
                                     f"${bar.price:.2f}, {bar.change:+.1f}% today, volume pace {bar.pace:.1f}. Level: ${level:.2f}")

    def free_to_open(self, kind: str, symbol: str) -> bool:
        home = self.homes.get(kind)
        if home is None or any(r["symbol"] == symbol for r in home["open"]):
            return False
        limit = self.now - timedelta(days=self.rules["again_after_days"])
        return not any(r["symbol"] == symbol and datetime.fromisoformat(r["closed_at"]) > limit for r in home["closed"])

    def trade_stock(self, kind: str, item: dict[str, Any], level: float, reason: str) -> None:
        symbol, rules = item["symbol"], self.rules
        if not self.free_to_open(kind, symbol) or not item["next_earnings"]:
            return
        days = (date.fromisoformat(item["next_earnings"][:10]) - self.now.date()).days
        if 0 <= days <= settings()["stocks"]["days_before_earnings"]:
            return
        bar, home, sign = self.today[symbol], self.homes[kind], -1 if kind == "shorts" else 1
        if kind != "gaps" and 100 * sign * (bar.price / level - 1) > rules["maximum_chase_percent"]:
            return
        far = max(sign * (bar.price - level) + rules["stop_buffer_atr"] * bar.atr, rules["stop_atr"] * bar.atr)
        if 100 * far / bar.price > rules["maximum_stop_percent"]:
            return
        gain = max(rules["reward_risk"] * far, 1.005 * bar.price * settings()["stocks"]["minimum_target_percent"] / 100)
        risky = kind == "squeezes" or item.get("identity") in ("Speculative", "Extreme")
        part = settings()["stocks"]["speculative_position_percent" if risky else "single_position_percent"]
        shares = int(min(home["equity"] * rules["risk_percent"] / 100 / far, home["equity"] * 0.98 * part / 100 / bar.price))
        if shares < 1:
            return
        self.open(kind, {"symbol": symbol, "legs": [{"quantity": sign * shares}], "thesis": f"Cloud watch: {reason}"[:1000],
                         "stop": round(bar.price - sign * far, 2), "target": round(bar.price + sign * gain, 2)}, known=True)

    def open(self, kind: str, order: dict[str, Any], known: bool = False) -> bool:
        """Opens a virtual trade when it meets every rule. `known`: the earnings date came from a list."""
        home = self.homes[kind]
        try:
            plan = self.service.preview(home["id"], order)
            if not plan["enough"] or [w for w in plan["warnings"] if not (known and UNKNOWN in w)]:
                return False
            self.service.open(home["id"], order)
        except Refused:
            return False
        self.opened += 1
        legs = "\n".join(f"{'Buy' if leg['quantity'] > 0 else 'Sell'}: {abs(leg['quantity'])} × {leg['name']} at ${leg['price']:.2f}"
                         for leg in plan["legs"])
        limits = (f"Stop ${order['stop']:g}, target ${order['target']:g}" if order.get("stop") else
                  f"Maximum profit ${plan['max_profit']:,.0f}, maximum loss ${plan['max_loss']:,.0f}")
        why = order["thesis"].removeprefix("Cloud watch: ")
        self.messages.append(f"🆕 Virtual trade opened ({home['name']})\n{legs}\n{limits}\n{why[:1].upper() + why[1:]}")
        self.homes = {k: next(p for p in self.service.overview()["portfolios"] if p["id"] == h["id"]) if k == kind else h
                      for k, h in self.homes.items()}
        return True

    # Options

    def board(self, symbol: str, days: list[int]) -> tuple[str, dict[tuple[str, float], dict[str, Any]]] | None:
        """The expiration nearest to the wanted day, and its contracts that trade well, with a delta for each."""
        least, wanted, most = days
        quotes, today, rate = self.service.quotes, self.now.date(), settings()["options"]["risk_free_rate"]
        try:
            left = {d: (date.fromisoformat(d) - today).days for d in quotes.expirations(symbol)}
            fits = [d for d, n in left.items() if least <= n <= most]
            if not fits:
                return None
            day = min(fits, key=lambda d: abs(left[d] - wanted))
            chain = quotes.chain(symbol, day)
        except Exception as error:
            log.warning("No options: %s", type(error).__name__)
            return None
        rules, found, spot = self.rules["options"], {}, self.today[symbol].price
        for (right, strike), quote in chain.items():
            middle, spread = (quote["bid"] + quote["ask"]) / 2, quote["ask"] - quote["bid"]
            if (quote["bid"] <= 0 or spread > max(rules["leg_spread_dollars"], rules["leg_spread_share"] * middle)
                    or (quote["interest"] or 0) < rules["open_interest"]):
                continue
            years = e.years_left(day, today)
            iv = e.implied_vol(right, middle, spot, strike, years, rate)
            if iv:
                found[right, strike] = {**quote, "iv": iv, "delta": e.model(right, spot, strike, years, iv, rate)["delta"]}
        return day, found

    def sell_premium(self, rows: list[dict[str, Any]], bench: str) -> None:
        rules, market = self.rules["options"], self.today.get(bench)
        for row in sorted(rows, key=lambda r: -r["iv_rank"]):
            symbol, bar = row["symbol"], self.today.get(row["symbol"])
            if not bar or not bar.sma200 or not market or not market.sma200 or not self.free_to_open("premium", symbol):
                continue
            if row["kind"] != "etf" and not row["earnings"]:
                continue
            if row["realized"] and row["iv"] and row["iv"] < row["realized"]:
                continue  # the options are not expensive against the real movement
            if not (board := self.board(symbol, rules["days"])) or (row["earnings"] and row["earnings"][:10] <= board[0]):
                continue
            day, chain = board
            rights = "P" if bar.price > bar.sma200 else "C" if market.price < market.sma200 else "PC"
            legs, credit, widest = [], 0.0, 0.0
            for right in rights:
                side = {k: q for (r, k), q in chain.items() if r == right and (k < bar.price if right == "P" else k > bar.price)}
                if not side:
                    break
                sold = min(side, key=lambda k: abs(abs(side[k]["delta"]) - rules["sold_delta"]))
                if abs(abs(side[sold]["delta"]) - rules["sold_delta"]) > 0.08:
                    break
                move = bar.price * side[sold]["iv"] * sqrt(e.years_left(day, self.now.date()))
                further = [k for k in side if (k < sold if right == "P" else k > sold)]
                if not further:
                    break
                bought = min(further, key=lambda k: abs(abs(k - sold) - move))
                legs += [(right, sold, -1), (right, bought, 1)]
                credit += side[sold]["bid"] - side[bought]["ask"]
                widest = max(widest, abs(sold - bought))
            if len(legs) != 2 * len(rights) or credit < rules["minimum_credit_share"] * widest:
                continue
            home = self.homes["premium"]
            loss = 100 * (widest - credit)
            used = sum(r["max_loss"] or 0 for r in home["open"])
            allowed = home["equity"] / 100
            count = int(min(allowed * rules["trade_risk_percent"], allowed * rules["total_risk_percent"] - used) / loss)
            if count < 1:
                continue
            earnings = f"earnings on {row['earnings'][:10]}, after" if row["earnings"] else "no earnings before"
            self.open("premium", {"symbol": symbol, "legs": [
                {"right": right, "strike": strike, "expiration": day, "quantity": sign * count} for right, strike, sign in legs],
                "thesis": f"Cloud watch: IV Rank {row['iv_rank']}, sold near delta {rules['sold_delta']}, {earnings} expiration"},
                known=True)

    def read_analystick(self, wanted: list[str]) -> None:
        """Reads the oldest analyses again, as many as the time of one run allows."""
        if not self.lists.ready():
            return
        rules, start, failures = self.rules["analystick"], self.lists.clock(), 0
        saved = self.recall("analystick")[0] or {"stocks": [], "opinions": {}}
        opinions, cheap, weak = saved["opinions"], [], []
        try:
            site = self.lists.Analystick()
            if not saved["stocks"] or self.first_time("analystick stocks"):
                saved["stocks"] = site.stocks()
            due = []
            for symbol in dict.fromkeys([*wanted, *saved["stocks"]]):
                at = opinions.get(symbol, {}).get("at")
                days = rules["long_term_days" if symbol in wanted else "other_days"]
                if at is None or self.now - datetime.fromisoformat(at) >= timedelta(days=days):
                    due.append((symbol not in wanted, at or "", symbol))
            for _, _, symbol in sorted(due):
                if failures == 3 or self.lists.clock() - start > rules["seconds"]:
                    break
                before = opinions.get(symbol, {})
                try:
                    now = site.opinion(symbol)
                except Exception as error:
                    failures += 1
                    log.warning("No analysis: %s", type(error).__name__)
                    now = {k: v for k, v in before.items() if k != "at"}  # keep the last answer, and let the others have a turn
                opinions[symbol] = {**now, "at": stamp(self.now)}
                if symbol in wanted and now.get("business") == "weak" != before.get("business"):
                    weak.append(symbol)
                if now.get("answer") == "yes" != before.get("answer"):
                    cheap.append(f"{symbol}: ${now['price']:,.2f}, estimated value ${now['value']:,.2f}, "
                                 f"business score {now['business_score']}")
        except Exception as error:
            failures += 1
            log.warning("No analysis: %s", type(error).__name__)
        self.remember("analystick", saved)
        if failures and self.first_time("site:analystick"):
            self.messages.append("⚠️ Some Analystick analyses could not be read today. The last ones stay in use.")
        if cheap:
            self.messages.append("🔎 Analystick: good businesses priced below their estimated value:\n" + "\n".join(cheap)
                                 + "\nThis is a point to check. No trade was opened.")
        if weak:
            self.messages.append(f"⏸️ Analystick rates these businesses as weak: {', '.join(weak)}. No puts will be sold on "
                                 "them while this is so.")

    def sell_puts(self, symbols: list[str]) -> None:
        rules = self.rules["puts"]
        opinions = (self.recall("analystick")[0] or {}).get("opinions", {})
        for symbol in symbols:
            if self.lists.ready() and symbol not in opinions:
                continue  # its analysis is read first
            opinion = opinions.get(symbol, {})
            if opinion.get("business") == "weak":
                continue  # a high price stops nothing: the owner chose these stocks, and a put enters below the price
            bar = self.today.get(symbol)
            if not bar or not self.free_to_open("puts", symbol) or not (board := self.board(symbol, rules["days"])):
                continue
            day, chain = board
            puts = {k: q for (right, k), q in chain.items() if right == "P" and k < bar.price}
            if not puts:
                continue
            strike = min(puts, key=lambda k: abs(abs(puts[k]["delta"]) - rules["sold_delta"]))
            quote, home = puts[strike], self.homes["puts"]
            left = (date.fromisoformat(day) - self.now.date()).days
            yearly = 100 * quote["bid"] / strike * 365 / left
            if (abs(abs(quote["delta"]) - rules["sold_delta"]) > 0.08 or yearly < rules["yearly_yield_percent"]
                    or 100 * strike > home["equity"] * settings()["long_term"]["single_position_percent"] / 100):
                continue
            self.open("puts", {"symbol": symbol, "legs": [{"right": "P", "strike": strike, "expiration": day, "quantity": -1}],
                               "thesis": f"Cloud watch: a long-term stock, entry at {strike:g} if assigned. "
                                         f"The premium is {yearly:.0f}% a year of the cash kept aside"
                                         + (f". Analystick: {opinion['title']}" if opinion.get("title") else "")})

    # After the close

    def summary(self, picture: dict[str, Any]) -> None:
        def today(at: str | None) -> bool:
            return at is not None and datetime.fromisoformat(at).astimezone(NEW_YORK).date() == self.now.date()

        rows = picture["portfolios"]
        trades = [r for p in rows for r in [*p["open"], *p["closed"]]]
        new, done = sum(today(r["opened_at"]) for r in trades), [r for r in trades if today(r["closed_at"])]
        lines = [f"{p['name']}: ${p['equity']:,.0f} ({p['return_percent']:+.2f}%, today {signed(p['day_change'])})"
                 for p in rows if not p["archived"]]
        self.messages.append(f"📊 Today in the Virtual Portfolios\nOpened {new}, closed {len(done)}"
                             + (f" (result: {signed(sum(r['pnl'] for r in done))})" if done else "") + "\n\n" + "\n".join(lines))
