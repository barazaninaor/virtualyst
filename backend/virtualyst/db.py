"""The tables. Amounts of money are never stored for a trade: they are always worked out from its fills."""
from __future__ import annotations

from functools import lru_cache

from sqlalchemy import Boolean, Column, Float, ForeignKey, Integer, MetaData, String, Table, Text, UniqueConstraint, create_engine
from sqlalchemy.engine import Engine

from virtualyst.config import database_url

meta = MetaData()


def _id() -> Column:
    return Column("id", Integer, primary_key=True)


# Times are text in UTC (ISO format), and days are YYYY-MM-DD in New York.
users = Table("users", meta, _id(), Column("username", String(80), unique=True, nullable=False),
              Column("password_hash", String(100), nullable=False))

portfolios = Table("portfolios", meta, _id(), Column("name", String(60), unique=True, nullable=False),
                   Column("goal", String(400), nullable=False), Column("rules", String(12), nullable=False),
                   Column("starting_cash", Float, nullable=False), Column("created_at", String(32), nullable=False),
                   Column("archived", Boolean, nullable=False))

trades = Table("trades", meta, _id(), Column("portfolio_id", ForeignKey("portfolios.id"), nullable=False, index=True),
               Column("symbol", String(12), nullable=False), Column("thesis", String(1000), nullable=False),
               Column("stop", Float), Column("target", Float), Column("sector", String(60)),
               Column("opened_at", String(32), nullable=False), Column("voided", Boolean, nullable=False),
               Column("void_reason", String(300)))

fills = Table("fills", meta, _id(), Column("trade_id", ForeignKey("trades.id"), nullable=False, index=True),
              Column("option_right", String(1)), Column("strike", Float), Column("expiration", String(10)),
              Column("quantity", Integer, nullable=False), Column("price", Float, nullable=False),
              Column("fee", Float, nullable=False), Column("at", String(32), nullable=False),
              Column("source", String(12), nullable=False))  # market, manual, expiration or assignment

incomes = Table("incomes", meta, _id(), Column("trade_id", ForeignKey("trades.id"), nullable=False, index=True),
                Column("day", String(10), nullable=False), Column("amount", Float, nullable=False),
                Column("kind", String(12), nullable=False), UniqueConstraint("trade_id", "day", "kind"))

# What was known when the trade was opened. It cannot be found later, so it is kept.
entries = Table("entries", meta, Column("trade_id", ForeignKey("trades.id"), primary_key=True), Column("spot", Float),
                Column("stop", Float), Column("iv", Float), Column("delta", Float), Column("gamma", Float),
                Column("theta", Float), Column("vega", Float), Column("earnings", String(10)))

snapshots = Table("snapshots", meta, Column("portfolio_id", ForeignKey("portfolios.id"), primary_key=True),
                  Column("day", String(10), primary_key=True), Column("equity", Float, nullable=False),
                  Column("benchmark", Float, nullable=False))

marks = Table("marks", meta, Column("contract", String(60), primary_key=True), Column("price", Float, nullable=False),
              Column("at", String(32), nullable=False))


# What the cloud watch remembers between runs, as JSON: lists of the other sites, given alerts, the Telegram chat.
memory = Table("memory", meta, Column("key", String(40), primary_key=True), Column("value", Text, nullable=False),
               Column("at", String(32), nullable=False))


@lru_cache
def database() -> Engine:
    url = database_url()
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True, pool_size=3, max_overflow=2)
