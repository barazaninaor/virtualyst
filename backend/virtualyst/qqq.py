"""The daily QQQ message: the summary of the QQQ Daily site, sent at 23:30 Israel time to the chat of the watch.

GitHub starts scheduled runs late or skips them, so many runs are planned. The first one waits for the hour,
and the date of the last message in the database keeps the others from sending it again."""
from __future__ import annotations

import json
import subprocess
import time as clock
from collections.abc import Callable
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, delete, insert, select

from virtualyst.db import memory
from virtualyst.quotes import NEW_YORK
from virtualyst.service import stamp
from virtualyst.telegram import Telegram

ISRAEL = ZoneInfo("Asia/Jerusalem")
SEND_AT = time(23, 30)
KEY = "qqq_message"


def written(folder: Path) -> dict[str, str]:
    """Downloads the candles and returns the date and the text of the last session."""
    for script in ("scripts/update.ts", "scripts/message.ts"):
        answer = subprocess.run(["node", script], cwd=folder, capture_output=True, encoding="utf-8", timeout=240)
        if answer.returncode:
            raise RuntimeError(f"{script} failed: {answer.stderr[-500:]}")
    return json.loads(answer.stdout)


def recall(database: Engine, key: str) -> object:
    with database.begin() as db:
        value = db.execute(select(memory.c.value).where(memory.c.key == key)).scalar()
    return json.loads(value) if value else None


def send(database: Engine, folder: Path, telegram: Telegram | None = None, write: Callable[[Path], dict[str, str]] = written,
         now: Callable[[], datetime] = lambda: datetime.now(NEW_YORK), sleep: Callable[[float], None] = clock.sleep) -> str:
    telegram = telegram or Telegram()
    # The day in New York is the day of the session, also when a late run starts after midnight in Israel.
    day = now().astimezone(NEW_YORK).date()
    if day.weekday() > 4:
        return "No session on a weekend"
    if recall(database, KEY) == day.isoformat():
        return "Already sent"
    chat = recall(database, "telegram")
    if not telegram.token or chat is None:
        raise RuntimeError("Telegram is not connected")
    database.dispose()  # no open connection during the wait
    sleep(max(0.0, (datetime.combine(day, SEND_AT, ISRAEL) - now()).total_seconds()))
    for attempt in range(3):
        if attempt:
            sleep(240)  # Yahoo can be late with the last candle
        try:
            found = write(folder)
        except (RuntimeError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            continue
        if found["date"] == day.isoformat():
            telegram.send(chat, found["text"])
            with database.begin() as db:
                db.execute(delete(memory).where(memory.c.key == KEY))
                db.execute(insert(memory).values(key=KEY, value=json.dumps(found["date"]), at=stamp(now())))
            return "Sent"
    return "No session today"
