import os
import time

import requests


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, timeout_sec: int = 15) -> None:
        self._token = token
        self._chat_id = chat_id
        self._timeout_sec = timeout_sec

    def send(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        payload = {"chat_id": self._chat_id, "text": text}
        backoffs = [0.5, 1.0, 2.0]
        for attempt in range(len(backoffs) + 1):
            try:
                response = requests.post(url, json=payload, timeout=self._timeout_sec)
            except requests.RequestException as exc:
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                print(f"⚠️ USD/CAD Bot Health (WARN) Telegram delivery failed: {exc}")
                raise RuntimeError(
                    f"Failed to send Telegram alert after {attempt + 1} attempts: {exc}"
                ) from exc

            status = response.status_code
            if status == 429 or status >= 500:
                if attempt < len(backoffs):
                    time.sleep(backoffs[attempt])
                    continue
                print(
                    "⚠️ USD/CAD Bot Health (WARN) Telegram delivery failed: "
                    f"HTTP {status}"
                )
                raise RuntimeError(
                    f"Failed to send Telegram alert after {attempt + 1} attempts: "
                    f"Telegram API error {status}: {response.text}"
                )

            if status < 200 or status >= 300:
                raise RuntimeError(
                    f"Failed to send Telegram alert: HTTP {status}: {response.text}"
                )

            return


class StdoutNotifier:
    def send(self, text: str) -> None:
        print(text)


def build_notifier_from_env() -> object:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if token and chat_id:
        return TelegramNotifier(token=token, chat_id=chat_id)
    return StdoutNotifier()
