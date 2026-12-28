"""The HTTP API. Everything except /health and /auth/login needs a login."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from virtualyst.auth import current_user, login
from virtualyst.config import cors_origins, secret_key
from virtualyst.db import database, meta
from virtualyst.quotes import Yahoo
from virtualyst.service import Refused, Service


@lru_cache
def service() -> Service:
    return Service(database(), Yahoo())


@asynccontextmanager
async def lifespan(_: FastAPI) -> Iterator[None]:
    secret_key()  # fail at the start and not at the first login
    meta.create_all(database())
    service().seed()
    yield


app = FastAPI(title="Virtualyst API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=cors_origins(), allow_methods=["GET", "POST"],
                   allow_headers=["Authorization", "Content-Type"])
app.add_middleware(GZipMiddleware, minimum_size=2000)
api = APIRouter(dependencies=[Depends(current_user)])

Price = Annotated[float, Field(gt=0, lt=1e7, allow_inf_nan=False)]
Day = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\d$")]
Rules = Literal["swing", "options", "long_term"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Body):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class LegOrder(Body):
    right: Literal["C", "P"] | None = None
    strike: Price | None = None
    expiration: Day | None = None
    quantity: int = Field(ge=-1_000_000, le=1_000_000)
    price: Annotated[float, Field(ge=0, lt=1e7, allow_inf_nan=False)] | None = None


class Order(Body):
    symbol: str = Field(min_length=1, max_length=10)
    legs: list[LegOrder] = Field(min_length=1, max_length=8)
    thesis: str = Field(default="", max_length=1000)
    stop: Price | None = None
    target: Price | None = None


class Legs(Body):
    legs: list[LegOrder] = Field(min_length=1, max_length=8)


class Close(Body):
    percent: float = Field(default=100, gt=0, le=100)
    prices: dict[str, Annotated[float, Field(ge=0, lt=1e7, allow_inf_nan=False)]] = {}


class Edit(Body):
    stop: Price | None = None
    target: Price | None = None
    thesis: str = Field(default="", max_length=1000)


class Reason(Body):
    reason: str = Field(min_length=3, max_length=300)


class NewPortfolio(Body):
    name: str = Field(min_length=1, max_length=60)
    goal: str = Field(default="", max_length=400)
    rules: Rules
    starting_cash: float = Field(ge=1000, le=1e9)


class PortfolioChanges(Body):
    name: str = Field(default="", min_length=1, max_length=60)
    goal: str = Field(default="", max_length=400)
    starting_cash: float = Field(default=0, ge=1000, le=1e9)
    archived: bool = False


@app.exception_handler(Refused)
def refused(_: Request, error: Refused) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 422)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/auth/login")
def auth_login(body: Credentials, request: Request) -> dict[str, str]:
    return {"token": login(request, body.username, body.password)}


@api.get("/overview")
def overview() -> dict[str, Any]:
    return service().overview()


@api.get("/options/{symbol}")
def options(symbol: str, expiration: str | None = None) -> dict[str, Any]:
    return service().options(symbol, expiration)


@api.post("/portfolios")
def create(body: NewPortfolio) -> dict[str, int]:
    return {"id": service().create(body.name.strip(), body.goal.strip(), body.rules, body.starting_cash)}


@api.post("/portfolios/{portfolio}")
def change_portfolio(portfolio: int, body: PortfolioChanges) -> dict[str, bool]:
    service().update(portfolio, body.model_dump(exclude_unset=True))
    return {"ok": True}


@api.post("/portfolios/{portfolio}/preview")
def preview(portfolio: int, body: Order) -> dict[str, Any]:
    return service().preview(portfolio, body.model_dump())


@api.post("/portfolios/{portfolio}/trades")
def open_trade(portfolio: int, body: Order) -> dict[str, int]:
    return {"id": service().open(portfolio, body.model_dump())}


@api.post("/trades/{trade}/legs")
def change_trade(trade: int, body: Legs) -> dict[str, bool]:
    service().change(trade, [leg.model_dump() for leg in body.legs])
    return {"ok": True}


@api.post("/trades/{trade}/close")
def close_trade(trade: int, body: Close) -> dict[str, bool]:
    service().close(trade, body.percent, body.prices)
    return {"ok": True}


@api.post("/trades/{trade}")
def edit_trade(trade: int, body: Edit) -> dict[str, bool]:
    service().edit(trade, body.model_dump(exclude_unset=True))
    return {"ok": True}


@api.post("/trades/{trade}/void")
def void_trade(trade: int, body: Reason) -> dict[str, bool]:
    service().void(trade, body.reason)
    return {"ok": True}


app.include_router(api)
