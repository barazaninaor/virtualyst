"""The daily QQQ message with a made-up clock, chat and text. There is no network."""
import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, insert

from virtualyst.db import memory, meta
from virtualyst.qqq import ISRAEL, send


class Chat:
    token = "test"

    def __init__(self):
        self.sent = []

    def send(self, chat, text):
        self.sent.append((chat, text))


class Clock:
    def __init__(self, *moment):
        self.moment = datetime(*moment, tzinfo=ISRAEL)

    def now(self):
        return self.moment

    def sleep(self, seconds):
        self.moment += timedelta(seconds=seconds)


@pytest.fixture
def database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    meta.create_all(engine)
    with engine.begin() as db:
        db.execute(insert(memory).values(key="telegram", value=json.dumps(7), at="2026-12-28T00:00:00+00:00"))
    return engine


def run(database, chat, clock, date="2026-12-29"):
    return send(database, None, chat, lambda _: {"date": date, "text": "Hello"}, clock.now, clock.sleep)


def test_waits_for_the_hour_and_sends_once(database):
    chat, clock = Chat(), Clock(2026, 12, 29, 20, 7)
    assert run(database, chat, clock) == "Sent"
    assert (clock.now().hour, clock.now().minute) == (23, 30)
    assert run(database, chat, clock) == "Already sent"
    assert chat.sent == [(7, "Hello")]


def test_the_hour_is_right_in_summer(database):
    clock = Clock(2026, 7, 14, 20, 7)
    assert run(database, Chat(), clock, "2026-07-14") == "Sent"
    assert (clock.now().hour, clock.now().minute) == (23, 30)


def test_a_late_run_after_midnight_sends_the_same_session_at_once(database):
    chat, clock = Chat(), Clock(2026, 12, 30, 1, 10)
    assert run(database, chat, clock) == "Sent"
    assert clock.now().hour == 1 and len(chat.sent) == 1


def test_nothing_on_a_holiday_or_a_weekend(database):
    chat = Chat()
    assert run(database, chat, Clock(2026, 12, 25, 22, 0), "2026-12-24") == "No session today"
    assert run(database, chat, Clock(2026, 12, 26, 22, 0)) == "No session on a weekend"
    assert chat.sent == []


def test_a_failure_of_yahoo_is_tried_again(database):
    chat, clock, answers = Chat(), Clock(2026, 12, 29, 23, 0), iter([RuntimeError("no"), {"date": "2026-12-29", "text": "Hello"}])

    def write(_):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert send(database, None, chat, write, clock.now, clock.sleep) == "Sent"
