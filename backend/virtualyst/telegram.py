"""Messages to the owner by a Telegram bot. The token is a secret, so errors never show the address."""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

WORD = "virtualyst"  # the owner sends this word to the bot once, and the bot remembers the chat


class Telegram:
    def __init__(self) -> None:
        self.token = os.getenv("TELEGRAM_TOKEN", "").strip()

    def _ask(self, method: str, body: dict[str, Any]) -> Any:
        request = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/{method}", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as answer:
                return json.load(answer)["result"]
        except Exception as error:
            raise RuntimeError(f"Telegram did not accept {method}: {type(error).__name__}") from None

    def find_chat(self) -> int | None:
        """The first private chat that sent the word."""
        for item in self._ask("getUpdates", {"timeout": 0}):
            message = item.get("message") or {}
            if message.get("chat", {}).get("type") == "private" and WORD in message.get("text", "").lower():
                return message["chat"]["id"]
        return None

    def problem(self) -> str:
        """Why no chat was found, without the name of the bot, because logs are public."""
        name = self._ask("getMe", {}).get("username", "").lower()
        whose = "the Virtualyst bot" if WORD in name else "a different bot, not the Virtualyst one"
        return f"No chat is connected. The token is of {whose}, which has {len(self._ask('getUpdates', {'timeout': 0}))} new messages"

    def send(self, chat: int, text: str) -> None:
        for start in range(0, len(text), 4000):
            self._ask("sendMessage", {"chat_id": chat, "text": text[start:start + 4000], "disable_web_page_preview": True})
