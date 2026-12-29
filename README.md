# Virtualyst

One virtual portfolio for each trading strategy, with long stocks, short stocks and options.
Site: https://barazaninaor.github.io/virtualyst/

The money is virtual. No broker is connected and no order is ever sent. It is a research tool, not investment advice.

## How it Works

- **Portfolios:** eight to start with, listed in `backend/config.toml`. Swing portfolios follow the rules of Proofit, options follow Nalpha and long-term ones follow Analystick.
- **Trades:** a trade is a list of fills. Every value and result is worked out from them, so nothing can drift apart.
- **Prices:** Yahoo Finance, up to 15 minutes late. In market hours a stock fills at its last price, and an option at the ask when bought and the bid when sold. When the market is closed, a price must be entered by hand, and the fill is marked `manual`.
- **Option prices on the live site:** Yahoo sends stock prices to Render but usually no options, so there the strike, the expiration and the prices are typed by hand. `python -m virtualyst.cli snapshot`, on a home computer or in the daily GitHub run, saves current option prices and the site uses them.
- **Fees, dividends and expiration** are applied automatically. A lone sold put that ends in the money becomes shares. Other options settle at their value on the last day.
- **Free cash:** a short stock keeps its sale money and half of its value aside. Sold options keep their worst result at expiration aside. A sold call without cover is refused.
- **Course rules** are shown as warnings before a trade and as alerts after it. They do not block a trade. Limits are in `backend/config.toml`, and `PROPOSED` marks the ones that are not from a course.

Known limits: a stock split shows an alert but the quantities are not changed, short stocks pay no borrowing cost, cash earns no interest, and early assignment is not simulated.

## Run it Locally

An empty `DATABASE_URL` uses a local SQLite file and not the real database.

```bash
cd backend
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
DATABASE_URL= .venv/Scripts/python -m uvicorn virtualyst.main:app --port 8095
```

```bash
cd frontend
npm install
npm run dev
```

Tests: `DATABASE_URL= python -m pytest` and `python -m ruff check .` in `backend`, `npm run build` in `frontend`.

## Publish

- **Site:** every push to `main` publishes it to GitHub Pages.
- **Server:** Render reads `render.yaml`. Set `DATABASE_URL` there by hand, to the Neon database of Virtualyst.
- **Login:** copy `.env.example` to `.env`, fill it, and run `python -m virtualyst.cli set-login EMAIL` in `backend`. There is one login. It lasts 30 days, and a new password ends all sessions.
- **Daily snapshot:** add `DATABASE_URL` to the repository secrets, so the chart also gets days when nobody opens the site.

## The Watch in the Cloud

`.github/workflows/watch.yml` runs `python -m virtualyst.cli watch` every 15 minutes in market hours, also when no computer is on. It closes virtual trades at their stop, target or option limits, opens new ones by the rules under `[watch]` in `backend/config.toml`, and sends a Telegram message about each. GitHub sometimes starts it a few minutes late.

From Analystick it reads whether a business is good and its price is low. A long-term stock with a weak business gets no sold put, a high price is written in the reason of the trade, and a new "yes" sends a message. It does not open a trade by itself.

It has no broker, reads no news, and does not manage the portfolio Quality at a Fair Price. To stop it, set `enabled = false`.

`.github/workflows/qqq-daily.yml` sends the summary of [QQQ Daily](https://github.com/barazaninaor/qqq) to the same chat at 23:30 Israel time after every US session. The text is written in that repository.

Secrets of the repository (Settings, Secrets and variables, Actions):

| Secret | For |
|---|---|
| `DATABASE_URL` | the portfolios |
| `TELEGRAM_TOKEN` | the bot, from @BotFather. Send it the word `virtualyst` once, so it learns where to write |
| `SITES_USERNAME`, `SITES_PASSWORD` | the login of Proofit, Nalpha and Analystick, to read them. Without them no swing trades and no credit spreads are opened |
