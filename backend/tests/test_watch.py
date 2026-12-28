"""The cloud watch with made-up prices, lists and messages. There is no network."""
from datetime import datetime

import pytest
from test_portfolio import EXP, Prices, desk, home, leg, order  # noqa: F401

from virtualyst.engine import model
from virtualyst.quotes import NEW_YORK
from virtualyst.watch import Watch

LATE, NOON, CLOSED = (datetime(2026, 12, 29, h, 30, tzinfo=NEW_YORK) for h in (15, 12, 16))


class Chat:
    token = "test"

    def __init__(self):
        self.sent, self.works = [], True

    def find_chat(self):
        return 7

    def send(self, chat, text):
        if not self.works:
            raise RuntimeError("no")
        self.sent.append(text)


class Lists:
    screens, rows, session = {}, [], "2026-12-28"
    answers, asked, seconds = {}, [], 0

    def __init__(self):
        self.answers, self.asked = {}, []

    def Analystick(self):
        return self

    def clock(self):
        return self.seconds

    def stocks(self):
        return ["AAA"]

    def opinion(self, symbol):
        self.asked.append(symbol)
        answer = self.answers.get(symbol, "maybe")
        if answer == "error":
            raise TimeoutError
        return {"answer": answer, "title": "A title", "business": "weak" if answer == "no" else "good",
                "value": 150.0, "price": 100.0, "business_score": 80, "limits": []}

    def ready(self):
        return True

    def proofit(self):
        return {"session": self.session, "screens": self.screens}

    def nalpha(self):
        return {"rows": self.rows}


def bars(price, start=80.0, volume=3e6, opened=None, low=None, count=260):
    """A steady move from `start` to 99, and then the candle of today."""
    closes = [start + (99 - start) * i / (count - 2) for i in range(count - 1)]
    opened = opened or closes[-1]
    return {"day": ["2026-01-01"] * (count - 1) + ["2026-12-29"], "open": [*closes, opened], "close": [*closes, price],
            "high": [*(c + 1 for c in closes), max(price, opened) + .1], "low": [*(c - 1 for c in closes), low or min(price, opened) - .1],
            "volume": [1e6] * (count - 1) + [volume]}


def item(**more):
    return {"symbol": "XYZ", "sector": "Technology", "price": 99.0, "average_volume": 1e6, "next_earnings": "2027-02-20",
            "identity": "Calm", "level": 100.0, "score": 5, "headline": "Rested near the high.", **more}


@pytest.fixture
def world(desk):  # noqa: F811
    desk.quotes.moment, desk.quotes.candles = LATE, {"SPY": bars(100)}
    desk.quotes.history = lambda symbols: {s: b for s, b in desk.quotes.candles.items() if s in symbols}
    lists, chat = Lists(), Chat()

    def run(at=None):
        desk.quotes.moment = at or desk.quotes.moment
        chat.sent.clear()
        Watch(desk, chat, lists).run()
        return "\n".join(chat.sent)
    return desk, lists, chat, run


def test_breakout_waits_for_the_end_of_the_day(world):
    desk, lists, _, run = world  # noqa: F811
    lists.screens = {"flag": [item()]}
    desk.quotes.price["XYZ"], desk.quotes.candles["XYZ"] = 101.0, bars(101)
    assert "not confirmed at the close" in run(NOON) and not home(desk)["open"]
    assert "not confirmed at the close" not in run(NOON)
    assert "Virtual trade opened" in run(LATE)
    row = home(desk)["open"][0]
    assert row["stop"] < 100 and row["target"] >= 111 and row["thesis"].startswith("Cloud watch: Above 100")
    risk = (101 - row["stop"]) * row["quantity"]
    assert risk <= 1000 and row["weight"] <= 20
    run(LATE)
    assert len(home(desk)["open"]) == 1


@pytest.mark.parametrize("change", [{"next_earnings": "2027-01-05"}, {"next_earnings": None}, {"score": 3}, {"price": 5.0},
                                    {"average_volume": 1e5}, {"level": 90.0}, {"level": 102.0}])
def test_breakouts_that_miss_a_rule_are_left_out(world, change):
    desk, lists, _, run = world  # noqa: F811
    lists.screens = {"flag": [item(**change)]}
    desk.quotes.price["XYZ"], desk.quotes.candles["XYZ"] = 101.0, bars(101)
    run()
    assert not home(desk)["open"]


def test_old_lists_and_quiet_volume_open_nothing(world):
    desk, lists, _, run = world  # noqa: F811
    lists.screens = {"flag": [item()]}
    desk.quotes.price["XYZ"], desk.quotes.candles["XYZ"] = 101.0, bars(101, volume=1e6)
    run()
    lists.session = "2026-12-15"
    desk.quotes.candles["XYZ"] = bars(101)
    with desk.database.begin() as db:
        db.exec_driver_sql("delete from memory")
    assert "is too old" in run() and not home(desk)["open"]


def test_gap_pullback_squeeze_and_short(world):
    desk, lists, _, run = world  # noqa: F811
    desk.quotes.price |= {"GAP": 104.0, "PUL": 100.5, "SQZ": 101.0, "LOW": 95.0}
    desk.quotes.candles |= {"GAP": bars(104, opened=103), "PUL": bars(100.5, volume=5e5, low=99), "SQZ": bars(101),
                            "LOW": bars(95, start=160)}
    lists.screens = {"gap": [item(symbol="GAP", score=2)], "pullback": [item(symbol="PUL", level=99.5)],
                     "squeeze": [item(symbol="SQZ")]}
    lists.rows = [{"symbol": "LOW", "kind": "stock", "earnings": "2027-02-20", "iv": 30, "iv_rank": 10, "realized": 30,
                   "liquidity": 3, "last": 98, "m3": -20, "m6": -30, "range52": 5}]
    run()
    assert [[r["symbol"] for r in home(desk, n)["open"]] for n in (2, 3, 4, 5)] == [["GAP"], ["PUL"], ["SQZ"], ["LOW"]]
    assert home(desk, 4)["open"][0]["weight"] <= 5
    short = home(desk, 5)["open"][0]
    assert short["quantity"] < 0 and short["stop"] > 95 > short["target"]


def test_stop_target_and_protection(world):
    desk, _, _, run = world  # noqa: F811
    desk.open(1, order(leg(10, price=100.0), stop=95.0, target=130.0))
    desk.open(1, order(leg(10, price=50.0), symbol="ABC", stop=45.0, target=60.0))
    desk.quotes.price |= {"XYZ": 120.0, "ABC": 44.0}
    text = run()
    assert "ABC" in text and "🔴" in text and "stop was raised to $115" in text
    assert [r["stop"] for r in home(desk)["open"]] == [115]
    desk.quotes.price["XYZ"] = 114.0
    assert "🟢" in run() and not home(desk)["open"]


def chain(spot, iv=0.6):
    left = 31 / 365
    made = {}
    for strike in range(60, 141):
        for right in "CP":
            price = model(right, spot, strike, left, iv, 0.04)["price"]
            made[right, float(strike)] = (round(price * .98, 2), round(price * 1.02, 2))
    return made


def test_sells_premium_and_takes_profit(world):
    desk, lists, _, run = world  # noqa: F811
    lists.rows = [{"symbol": "XYZ", "kind": "etf", "earnings": None, "iv": 60, "iv_rank": 72, "realized": 50, "liquidity": 4,
                   "last": 100, "m3": 5, "m6": 5, "range52": 50}]
    desk.quotes.candles["XYZ"], desk.quotes.quotes = bars(100), chain(100)
    assert "Sell Premium" in run(NOON)
    row = home(desk, 6)["open"][0]
    assert row["strategy"] == "Bull Put Spread" and row["max_loss"] <= 3000 and row["contracts"][0]["expiration"] == EXP
    desk.quotes.quotes = chain(100, iv=0.25)
    assert "of the maximum profit" in run(NOON) and not home(desk, 6)["open"]


def test_wide_quotes_at_the_open_close_nothing(world):
    desk, _, _, run = world  # noqa: F811
    legs = [leg(-1, "P", 95.0, 2.0), leg(1, "P", 90.0, 0.8)]
    desk.quotes.quotes = {("P", 95.0): (2.0, 9.0), ("P", 90.0): (0.1, 0.3)}
    desk.open(6, order(*legs))
    run(NOON)
    assert len(home(desk, 6)["open"]) == 1
    desk.quotes.quotes = {("P", 95.0): (4.9, 5.0), ("P", 90.0): (0.1, 0.3)}
    run(datetime(2026, 12, 29, 9, 45, tzinfo=NEW_YORK))
    assert len(home(desk, 6)["open"]) == 1
    assert "reached the course's limit" in run(NOON) and not home(desk, 6)["open"]


def test_condor_in_a_fall_without_the_market(world):
    desk, lists, _, run = world  # noqa: F811
    lists.rows = [{"symbol": "XYZ", "kind": "etf", "earnings": None, "iv": 60, "iv_rank": 72, "realized": 50, "liquidity": 4,
                   "last": 100, "m3": -5, "m6": -5, "range52": 5}]
    desk.quotes.candles["XYZ"], desk.quotes.quotes = bars(100, start=160), chain(100)
    run(NOON)
    assert home(desk, 6)["open"][0]["strategy"] == "Iron Condor"


def test_puts_on_long_term_stocks(world):
    desk, _, chat, run = world  # noqa: F811
    Watch(desk, chat, Lists()).remember("long_term", ["XYZ"])
    desk.quotes.candles["XYZ"], desk.quotes.quotes = bars(100), chain(100)
    run(NOON)
    assert not home(desk, 7)["open"]  # the analysis comes first
    run(NOON)
    row = home(desk, 7)["open"][0]
    assert "Analystick: A title" in row["thesis"]
    assert row["strategy"] == "Short Put" and row["quantity"] == 1


def test_analystick_stops_puts_on_a_weak_business_and_reports_a_low_price(world):
    desk, lists, chat, run = world  # noqa: F811
    Watch(desk, chat, lists).remember("long_term", ["XYZ"])
    desk.quotes.candles["XYZ"], desk.quotes.quotes = bars(100), chain(100)
    lists.answers = {"XYZ": "no", "AAA": "yes"}
    text = run(NOON)
    assert "AAA: $100.00" in text and "No puts will be sold on them" in text and lists.asked == ["XYZ", "AAA"]
    assert "Analystick" not in run(NOON) and len(lists.asked) == 2 and not home(desk, 7)["open"]
    lists.answers["XYZ"] = "error"  # the last answer stays
    assert "could not be read today" in run(datetime(2026, 12, 30, 12, 30, tzinfo=NEW_YORK))
    assert lists.asked == ["XYZ", "AAA", "XYZ"] and not home(desk, 7)["open"]


def test_summary_once_and_again_after_a_failed_message(world):
    desk, _, chat, run = world  # noqa: F811
    run(NOON)
    chat.works = False
    run(CLOSED)
    chat.works = True
    assert "Today in the Virtual Portfolios" in run(CLOSED)
    assert "Today in the Virtual Portfolios" not in run(CLOSED)
