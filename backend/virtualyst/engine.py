"""The arithmetic of the portfolio. No network and no database here.

A trade is a list of fills. A fill has a signed quantity: positive buys, negative sells. So a long stock, a short
stock and an option spread all follow the same formula: money received, minus money paid, plus what is still held.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import erf, exp, inf, log, pi, sqrt


@dataclass(frozen=True)
class Leg:
    right: str | None = None        # None is the stock itself, "C" a call, "P" a put
    strike: float | None = None
    expiration: str | None = None   # YYYY-MM-DD

    @property
    def size(self) -> int:
        return 100 if self.right else 1


@dataclass(frozen=True)
class Fill:
    leg: Leg
    quantity: int
    price: float
    fee: float = 0.0
    at: str = ""


@dataclass
class Held:
    quantity: int = 0
    average: float = 0.0
    realized: float = 0.0           # before fees


def holdings(fills: list[Fill]) -> dict[Leg, Held]:
    """What is held of each leg, by average cost. Legs that were closed stay, with quantity 0."""
    found: dict[Leg, Held] = {}
    for fill in fills:
        held = found.setdefault(fill.leg, Held())
        left = fill.quantity
        if held.quantity * left < 0:
            closed = min(abs(left), abs(held.quantity)) * (1 if held.quantity > 0 else -1)
            held.realized += closed * (fill.price - held.average) * fill.leg.size
            held.quantity -= closed
            left += closed
        if left:
            total = held.quantity + left
            held.average = (held.average * held.quantity + fill.price * left) / total
            held.quantity = total
    return found


def cash_flow(fills: list[Fill]) -> float:
    return sum(-f.quantity * f.price * f.leg.size - f.fee for f in fills)


def fees(fills: list[Fill]) -> float:
    return sum(f.fee for f in fills)


Quantities = dict[Leg, int]


def payoff(held: Quantities, spot: float) -> float:
    """Worth of the legs at expiration, without the premium."""
    total = 0.0
    for leg, quantity in held.items():
        if leg.right == "C":
            each = max(spot - leg.strike, 0)
        elif leg.right == "P":
            each = max(leg.strike - spot, 0)
        else:
            each = spot
        total += quantity * leg.size * each
    return total


def slope(held: Quantities) -> int:
    """Shares gained or lost for each dollar when the stock rises without limit."""
    return sum(q * leg.size for leg, q in held.items() if leg.right != "P")


def extremes(held: Quantities) -> tuple[float, float]:
    """The least and the most that the legs can be worth at expiration."""
    points = [payoff(held, s) for s in {0.0, *(leg.strike for leg in held if leg.right)}]
    rise = slope(held)
    return (-inf if rise < 0 else min(points)), (inf if rise > 0 else max(points))


def result_range(fills: list[Fill]) -> tuple[float | None, float | None]:
    """Most profit and most loss of the whole trade at expiration, both as positive numbers. None: no limit.

    Only right when all the options have one expiration."""
    held = {leg: h.quantity for leg, h in holdings(fills).items() if h.quantity}
    low, high = extremes(held)
    cash = cash_flow(fills)
    return (None if high == inf else high + cash), (None if low == -inf else -(low + cash))


def breakevens(held: Quantities, cash: float) -> list[float]:
    """Stock prices at which the trade ends at zero, at expiration."""
    points = sorted({0.0, *(leg.strike for leg in held if leg.right)})
    results = [payoff(held, s) + cash for s in points]
    found = [a + (b - a) * x / (x - y) for a, b, x, y in zip(points, points[1:], results, results[1:], strict=False) if x * y < 0]
    found += [s for s, result in zip(points, results, strict=True) if s and abs(result) < 1e-9]
    if (rise := slope(held)) and results[-1] * rise < 0:
        found.append(points[-1] - results[-1] / rise)
    return sorted(round(s, 2) for s in found)


def one_expiration(held: Quantities) -> bool:
    return len({leg.expiration for leg in held if leg.right}) <= 1


def option_reserve(held: Quantities, cover: int = 0) -> float:
    """Cash to keep aside for the worst result at expiration. `cover` is shares held in other trades.

    A bought option protects a sold one only when it lives at least as long."""
    sold = [leg.expiration for leg, q in held.items() if leg.right and q < 0]
    if not sold:
        return 0.0
    counted = {leg: q for leg, q in held.items()
               if q < 0 or not leg.right or leg.expiration >= max(sold)}
    if cover:
        counted[Leg()] = counted.get(Leg(), 0) + cover
    low, _ = extremes(counted)
    return max(-low, 0.0)


def naked_calls(held: Quantities) -> int:
    """Shares that sold calls could demand and the trade itself does not have."""
    sold = [leg.expiration for leg, q in held.items() if leg.right and q < 0]
    if not sold:
        return 0
    counted = {leg: q for leg, q in held.items() if leg.right != "P" and (q < 0 or not leg.right or leg.expiration >= max(sold))}
    stock = counted.get(Leg(), 0)
    if stock < 0:
        counted.pop(Leg())          # a short stock has its own margin
    return max(-slope(counted), 0)


def shape(held: Quantities) -> str:
    """A plain name for the legs."""
    options = sorted((leg for leg, q in held.items() if leg.right and q), key=lambda leg: (leg.right, leg.strike))
    stock = held.get(Leg(), 0)
    signs = [(leg.right, 1 if held[leg] > 0 else -1) for leg in options]
    if not options:
        return "Long Stock" if stock > 0 else "Short Stock" if stock < 0 else "Closed"
    if stock > 0 and signs == [("C", -1)]:
        return "Covered Call"
    if stock:
        return "Stock and Options"
    if len(options) == 1:
        return {("C", 1): "Long Call", ("P", 1): "Long Put", ("C", -1): "Short Call", ("P", -1): "Short Put"}[signs[0]]
    even = len({abs(held[leg]) for leg in options}) == 1
    if not one_expiration(held):
        same = len(options) == 2 and even and len({leg.right for leg in options}) == 1
        return ("Calendar Spread" if options[0].strike == options[1].strike else "Diagonal Spread") if same else "Custom Options"
    if even:
        names = {(("P", 1), ("P", -1)): "Bull Put Spread", (("P", -1), ("P", 1)): "Bear Put Spread",
                 (("C", -1), ("C", 1)): "Bear Call Spread", (("C", 1), ("C", -1)): "Bull Call Spread",
                 (("C", 1), ("P", 1)): "Long Strangle", (("C", -1), ("P", -1)): "Short Strangle"}
        name = names.get(tuple(signs))
        if name:
            straddle = "Strangle" in name and options[0].strike == options[1].strike
            return name.replace("Strangle", "Straddle") if straddle else name
        if signs == [("C", -1), ("C", 1), ("P", 1), ("P", -1)]:
            return "Iron Butterfly" if options[0].strike == options[3].strike else "Iron Condor"
    return "Custom Options"


def side(held: Quantities) -> str:
    if any(leg.right for leg in held):
        return "Options"
    return "Short" if held.get(Leg(), 0) < 0 else "Long"


# Black-Scholes, only for the Greeks and a price when the market has none

def _cdf(x: float) -> float:
    return (1 + erf(x / sqrt(2))) / 2


def model(right: str, spot: float, strike: float, years: float, iv: float, rate: float) -> dict[str, float]:
    years, iv = max(years, 1e-6), max(iv, 1e-4)
    root = iv * sqrt(years)
    d1 = (log(spot / strike) + (rate + iv * iv / 2) * years) / root
    d2 = d1 - root
    paid = strike * exp(-rate * years)
    bell = exp(-d1 * d1 / 2) / sqrt(2 * pi)
    decay = -spot * bell * iv / (2 * sqrt(years))
    # gamma: change of delta for $1 in the stock. vega: for one point of IV. theta: for one day.
    both = {"gamma": bell / (spot * root), "vega": spot * bell * sqrt(years) / 100}
    if right == "C":
        return {"price": spot * _cdf(d1) - paid * _cdf(d2), "delta": _cdf(d1),
                "theta": (decay - rate * paid * _cdf(d2)) / 365, **both}
    return {"price": paid * _cdf(-d2) - spot * _cdf(-d1), "delta": _cdf(d1) - 1,
            "theta": (decay + rate * paid * _cdf(-d2)) / 365, **both}


def implied_vol(right: str, price: float, spot: float, strike: float, years: float, rate: float) -> float | None:
    low, high = 0.01, 5.0
    if not model(right, spot, strike, years, low, rate)["price"] < price < model(right, spot, strike, years, high, rate)["price"]:
        return None
    for _ in range(60):
        middle = (low + high) / 2
        if model(right, spot, strike, years, middle, rate)["price"] < price:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def years_left(expiration: str, today: date) -> float:
    return max((date.fromisoformat(expiration) - today).days, 0.5) / 365
