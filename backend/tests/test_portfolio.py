"""Prices here are made up and there is no network."""
from datetime import datetime

import pytest
from sqlalchemy import create_engine, insert, select
from sqlalchemy.pool import StaticPool

from virtualyst import db as t
from virtualyst import engine as e
from virtualyst.engine import Fill, Leg
from virtualyst.quotes import NEW_YORK
from virtualyst.service import Refused, Service

EXP = "2027-01-29"


class Prices:
    def __init__(self):
        self.moment = datetime(2026, 12, 29, 11, 0, tzinfo=NEW_YORK)
        self.price = {"SPY": 600.0, "XYZ": 100.0, "ABC": 50.0}
        self.closes, self.dividends, self.quotes = {}, {}, {}
        self.day = None

    def now(self):
        return self.moment

    def stocks(self, symbols):
        day = self.day or self.moment.date().isoformat()
        return {s: {"price": self.price[s], "previous": None, "day": day, "closes": self.closes.get(s, {}),
                    "dividends": self.dividends.get(s, {}), "splits": {}} for s in symbols if s in self.price}

    def expirations(self, symbol):
        return [EXP]

    def chain(self, symbol, expiration):
        return {k: {"bid": b, "ask": a, "last": b, "iv": 0.3, "interest": 100, "volume": 1}
                for k, (b, a) in self.quotes.items()}

    def facts(self, symbol):
        return {"name": symbol, "sector": "Technology", "earnings": None}


@pytest.fixture
def desk():
    base = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    t.meta.create_all(base)
    service = Service(base, Prices())
    service.seed()
    for number in range(1, 9):  # round numbers, whatever the owner starts with
        service.update(number, {"starting_cash": 100_000.0})
    return service


def leg(quantity, right=None, strike=None, price=None):
    return {"right": right, "strike": strike, "expiration": EXP if right else None, "quantity": quantity, "price": price}


def order(*legs, symbol="XYZ", **more):
    return {"symbol": symbol, "legs": list(legs), "thesis": "test", **more}


def home(desk, number=1):
    return next(p for p in desk.overview()["portfolios"] if p["id"] == number)


def test_average_cost_and_flip():
    stock = Leg()
    books = e.holdings([Fill(stock, 10, 10), Fill(stock, 10, 20), Fill(stock, -5, 25), Fill(stock, -20, 30)])
    assert books[stock].realized == 5 * 10 + 15 * 15
    assert (books[stock].quantity, books[stock].average) == (-5, 30)


@pytest.mark.parametrize("legs,name,profit,loss", [
    ([("P", 95, -1, 2.0), ("P", 90, 1, 0.8)], "Bull Put Spread", 120, 380),
    ([("C", 105, -1, 2.0), ("C", 110, 1, 0.8)], "Bear Call Spread", 120, 380),
    ([("P", 90, 1, .5), ("P", 95, -1, 1.5), ("C", 105, -1, 1.5), ("C", 110, 1, .5)], "Iron Condor", 200, 300),
    ([("P", 95, 1, .5), ("P", 100, -1, 2.5), ("C", 100, -1, 2.5), ("C", 105, 1, .5)], "Iron Butterfly", 400, 100),
    ([("C", 100, 1, 3.0)], "Long Call", None, 300),
    ([("P", 100, -1, 3.0)], "Short Put", 300, 9700),
    ([("C", 100, -1, 3.0)], "Short Call", 300, None),
])
def test_limits_of_option_trades(legs, name, profit, loss):
    fills = [Fill(Leg(right, strike, EXP), q, price) for right, strike, q, price in legs]
    assert e.shape({f.leg: f.quantity for f in fills}) == name
    high, low = e.result_range(fills)
    assert high == (pytest.approx(profit) if profit else None)
    assert low == (pytest.approx(loss) if loss else None)


def test_black_scholes_known_value_and_implied_vol():
    call, put = (e.model(r, 100, 100, 1, 0.2, 0.05) for r in "CP")
    assert call["price"] == pytest.approx(10.4506, abs=1e-3)
    assert put["price"] == pytest.approx(5.5735, abs=1e-3)
    assert call["theta"] == pytest.approx(-6.414 / 365, abs=1e-4)
    assert e.implied_vol("P", put["price"], 100, 100, 1, 0.05) == pytest.approx(0.2, abs=1e-6)


def test_long_stock(desk):
    trade = desk.open(1, order(leg(100), stop=95, target=115))
    desk.quotes.price["XYZ"] = 110
    now = home(desk)
    assert now["equity"] == 100_000 + 1000 - 1 and now["open"][0]["pnl"] == 999
    desk.close(trade, 50)
    row = home(desk)["open"][0]
    assert (row["realized"], row["unrealized"]) == (498, 500)
    desk.close(trade)
    done = home(desk)
    assert done["cash"] == done["equity"] == 100_000 + 1000 - 3 and done["stats"]["win_rate"] == 100
    assert done["closed"][0]["strategy"] == "Long Stock"


def test_short_stock_earns_when_it_falls_and_keeps_margin(desk):
    trade = desk.open(1, order(leg(-100)))
    now = home(desk)
    assert now["cash"] == 109_999 and now["equity"] == 99_999
    assert now["free"] == 109_999 - 15_000
    desk.quotes.price["XYZ"] = 90
    assert home(desk)["open"][0]["pnl"] == 999
    desk.quotes.price["XYZ"] = 120
    assert home(desk)["equity"] == 100_000 - 2001
    desk.close(trade)
    assert home(desk)["closed"][0]["side"] == "Short"


def test_spread_trades_at_bid_and_ask(desk):
    desk.quotes.quotes = {("P", 95.0): (2.0, 2.2), ("P", 90.0): (0.8, 1.0)}
    desk.open(6, order(leg(-1, "P", 95.0), leg(1, "P", 90.0)))
    now = home(desk, 6)
    row = now["open"][0]
    assert now["cash"] == pytest.approx(100_000 + 100 - 1.3)
    assert now["free"] == pytest.approx(now["cash"] - 500)
    assert row["value"] == pytest.approx(-120) and row["pnl"] == pytest.approx(-21.3)
    assert row["max_profit"] == pytest.approx(98.7) and row["max_loss"] == pytest.approx(401.3)


def test_uncovered_call_is_refused_and_covered_call_is_not(desk):
    desk.quotes.quotes = {("C", 105.0): (2.0, 2.2)}
    with pytest.raises(Refused, match="not covered"):
        desk.open(6, order(leg(-1, "C", 105.0)))
    shares = desk.open(6, order(leg(100)))
    desk.open(6, order(leg(-1, "C", 105.0)))
    with pytest.raises(Refused, match="not covered"):
        desk.open(6, order(leg(-1, "C", 105.0)))
    with pytest.raises(Refused, match="without cover"):
        desk.close(shares)


def test_not_enough_cash(desk):
    with pytest.raises(Refused, match="Not enough"):
        desk.open(1, order(leg(1001)))
    desk.quotes.quotes = {("P", 95.0): (2.0, 2.2)}
    with pytest.raises(Refused, match="Not enough"):
        desk.open(7, order(leg(-11, "P", 95.0)))


def expire(desk, close):
    desk.quotes.moment = datetime(2027, 1, 29, 17, 0, tzinfo=NEW_YORK)
    desk.quotes.price["XYZ"] = close
    desk.quotes.closes = {"XYZ": {EXP: close}}


def test_sold_put_becomes_shares(desk):
    desk.quotes.quotes = {("P", 95.0): (2.0, 2.2)}
    desk.open(7, order(leg(-1, "P", 95.0)))
    expire(desk, 90)
    row = home(desk, 7)["open"][0]
    assert row["strategy"] == "Long Stock" and row["legs"][0]["quantity"] == 100 and row["legs"][0]["average"] == 95
    assert row["pnl"] == pytest.approx(200 - 0.65 - 500)


@pytest.mark.parametrize("close,result", [(100, 98.7), (92, -201.3), (80, -401.3)])
def test_spread_settles_in_cash(desk, close, result):
    desk.quotes.quotes = {("P", 95.0): (2.0, 2.2), ("P", 90.0): (0.8, 1.0)}
    desk.open(6, order(leg(-1, "P", 95.0), leg(1, "P", 90.0)))
    expire(desk, close)
    now = home(desk, 6)
    assert not now["open"] and now["closed"][0]["pnl"] == pytest.approx(result)
    assert now["closed"][0]["strategy"] == "Bull Put Spread"


def test_dividend_is_paid_once_and_charged_to_a_short(desk):
    desk.open(1, order(leg(100)))
    desk.open(5, order(leg(-100)))
    desk.quotes.moment = datetime(2026, 12, 31, 11, 0, tzinfo=NEW_YORK)
    desk.quotes.dividends = {"XYZ": {"2026-12-29": 9.0, "2026-12-31": 0.5}}
    desk.overview()
    assert home(desk, 1)["open"][0]["income"] == 50
    assert home(desk, 5)["open"][0]["income"] == -50


def test_closed_market_needs_a_price(desk):
    desk.quotes.moment = datetime(2026, 12, 29, 18, 0, tzinfo=NEW_YORK)
    with pytest.raises(Refused, match="closed"):
        desk.open(1, order(leg(10)))
    desk.open(1, order(leg(10, price=99.5)))
    with desk.database.connect() as db:
        assert db.execute(select(t.fills.c.source)).scalar() == "manual"
    desk.quotes.moment, desk.quotes.day = datetime(2026, 12, 25, 11, 0, tzinfo=NEW_YORK), "2026-12-24"
    with pytest.raises(Refused, match="closed"):  # a holiday
        desk.open(1, order(leg(10)))


def test_warnings_follow_the_rules_of_the_portfolio(desk):
    text = " ".join(desk.preview(1, order(leg(300), stop=95, target=104))["warnings"])
    assert "30.0% of the portfolio" in text and "only 4.0% away" in text and "0.8 times" in text
    assert desk.preview(1, order(leg(100), stop=95, target=115))["warnings"] == []
    assert "No stop is set." not in desk.preview(8, order(leg(100)))["warnings"]


def test_stop_and_gain_alerts(desk):
    desk.open(1, order(leg(100), stop=95, target=130))
    desk.quotes.price["XYZ"] = 112
    assert "about 109.00" in home(desk)["open"][0]["alerts"][0]
    desk.quotes.price["XYZ"] = 94
    assert "passed the stop" in home(desk)["open"][0]["alerts"][0]
    desk.open(5, order(leg(-100), stop=99, target=80))
    desk.quotes.price["XYZ"] = 99.5
    assert "passed the stop" in home(desk, 5)["open"][0]["alerts"][0]


def test_missing_prices_do_not_write_a_snapshot(desk):
    desk.open(1, order(leg(100)))
    desk.overview()
    del desk.quotes.price["XYZ"]
    desk.quotes.moment = datetime(2026, 12, 30, 11, 0, tzinfo=NEW_YORK)
    now = home(desk)
    assert [h["day"] for h in now["history"]] == ["2026-12-29"]
    assert "not up to date" in now["open"][0]["alerts"][0]


def test_void_and_starting_cash(desk):
    trade = desk.open(1, order(leg(100)))
    with pytest.raises(Refused, match="cannot change"):
        desk.update(1, {"starting_cash": 5000.0})
    with pytest.raises(Refused, match="open trades"):
        desk.update(1, {"archived": True})
    desk.void(trade, "typed by mistake")
    assert home(desk)["equity"] == 100_000 and not home(desk)["open"]


def test_api_needs_a_login(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'x.sqlite3').as_posix()}")
    monkeypatch.setenv("SECRET_KEY", "k" * 40)
    from fastapi.testclient import TestClient

    from virtualyst import auth, main
    t.database.cache_clear()
    main.service.cache_clear()
    main.service().quotes = Prices()
    with TestClient(main.app) as client:
        for method, path in [(r.methods, r.path) for r in main.api.routes]:
            answer = client.request(next(iter(method)), path.replace("{portfolio}", "1").replace("{trade}", "1"), json={})
            assert answer.status_code == 401, path
        with t.database().begin() as db:
            db.execute(insert(t.users).values(username="me@example.com", password_hash=auth.hash_password("test-password")))
        assert client.post("/auth/login", json={"username": "me@example.com", "password": "wrong"}).status_code == 401
        token = client.post("/auth/login", json={"username": "Me@example.com", "password": "test-password"}).json()["token"]
        head = {"Authorization": f"Bearer {token}"}
        assert len(client.get("/overview", headers=head).json()["portfolios"]) == 8
        bad = client.post("/portfolios/1/trades", headers=head, json={"symbol": "XYZ", "legs": [{"quantity": 0}]})
        assert bad.status_code == 422 and "zero" in bad.json()["detail"]
        with t.database().begin() as db:
            db.execute(t.users.update().values(password_hash=auth.hash_password("another-password")))
        assert client.get("/overview", headers=head).status_code == 401
    t.database().dispose()
    t.database.cache_clear()
    main.service.cache_clear()


@pytest.mark.skipif("sys.platform != 'win32'")
def test_password_shows_stars(monkeypatch, capsys):
    import msvcrt

    from virtualyst import cli
    keys = iter("abX\b\xe0Kc\r")
    monkeypatch.setattr(msvcrt, "getwch", lambda: next(keys))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    assert cli.read_password("Password: ") == "abc"
    assert capsys.readouterr().out == "Password: ***\b \b*\n"


def test_options_without_a_chain_need_prices_and_use_saved_ones(desk):
    legs = [leg(-1, "P", 95.0, 2.0), leg(1, "P", 90.0, 0.8)]
    desk.quotes.quotes = {}
    with pytest.raises(Refused, match="Enter the price"):
        desk.open(6, order(leg(-1, "P", 95.0), leg(1, "P", 90.0)))
    desk.open(6, order(*legs))
    row = home(desk, 6)["open"][0]
    assert {x["price_kind"] for x in row["legs"]} == {"cost"} and "not up to date" in " ".join(row["alerts"])
    desk.quotes.quotes = {("P", 95.0): (1.0, 1.2), ("P", 90.0): (0.3, 0.5)}  # another computer saves prices
    desk.overview()
    desk.quotes.quotes = {}
    row = home(desk, 6)["open"][0]
    assert {x["price_kind"] for x in row["legs"]} == {"saved"} and row["value"] == pytest.approx(-70)
    assert "not up to date" not in " ".join(row["alerts"])
    desk.quotes.moment = datetime(2026, 12, 30, 11, 0, tzinfo=NEW_YORK)
    assert {x["price_kind"] for x in home(desk, 6)["open"][0]["legs"]} == {"old"}


def test_a_strike_that_does_not_exist_is_refused_even_with_a_price(desk):
    desk.quotes.quotes = {("P", 95.0): (2.0, 2.2)}
    with pytest.raises(Refused, match="was not found"):
        desk.open(6, order(leg(1, "P", 94.0, 1.0)))


def test_trade_table_numbers(desk):
    desk.quotes.quotes = {("P", 95.0): (2.0, 2.2), ("P", 90.0): (0.6, 0.8)}
    desk.open(6, order(leg(-2, "P", 95.0, 2.0), leg(2, "P", 90.0, 0.8)))
    row = home(desk, 6)["open"][0]
    assert (row["quantity"], row["premium"], row["days_held"]) == (2, 240, 0)
    assert row["breakevens"] == [pytest.approx(93.81, abs=0.01)]  # 95 - 1.20, and the fees
    assert row["sold_distance"] == 5.0 and row["ended"] is None
    assert row["delta"] > 0 and row["theta"] > 0 and row["vega"] < 0 and row["gamma"] < 0
    assert row["at_entry"]["spot"] == 100 and row["at_entry"]["delta"] > 0
    desk.close(row["id"], prices={"XYZ 2027-01-29 95 Put": 1.0, "XYZ 2027-01-29 90 Put": 0.4})
    row = home(desk, 6)["closed"][0]
    assert row["pnl"] == pytest.approx(240 - 120 - 5.2)
    assert row["max_profit"] == pytest.approx(237.4) and row["of_max_profit"] == 48 and row["ended"] == "Closed"
    desk.open(1, order(leg(10, price=100.0), stop=95.0, target=120.0))
    trade = home(desk)["open"][0]
    desk.edit(trade["id"], {"stop": 105.0})  # R stays with the first stop
    desk.close(trade["id"], prices={"XYZ": 110.0})
    row = home(desk)["closed"][0]
    assert (row["entry_price"], row["exit_price"], row["quantity"], row["risk_multiple"]) == (100, 110, 10, 1.96)


def test_greeks_match_small_moves():
    base = e.model("C", 100, 105, 0.25, 0.3, 0.04)
    up, down = e.model("C", 100.01, 105, 0.25, 0.3, 0.04), e.model("C", 99.99, 105, 0.25, 0.3, 0.04)
    assert base["gamma"] == pytest.approx((up["delta"] - down["delta"]) / 0.02, rel=1e-4)
    more = e.model("C", 100, 105, 0.25, 0.301, 0.04)
    assert base["vega"] == pytest.approx((more["price"] - base["price"]) * 10, rel=1e-2)


def test_a_closed_trade_of_the_same_sector_needs_no_price(desk):
    trade = desk.open(1, order(leg(10, price=100.0)))
    desk.close(trade, prices={"XYZ": 101.0})
    desk.open(1, order(leg(10, price=50.0), symbol="ABC"))
    assert len(home(desk)["open"]) == 1
