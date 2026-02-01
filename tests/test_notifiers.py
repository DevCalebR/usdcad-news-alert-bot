from usdcad_alerts import notifiers


class DummyResponse:
    def __init__(self, status_code: int = 200, text: str = "ok") -> None:
        self.status_code = status_code
        self.text = text


def test_telegram_notifier_posts_plain_text(monkeypatch):
    captured = {}

    def fake_post(url, json, timeout):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        return DummyResponse()

    monkeypatch.setattr(notifiers.requests, "post", fake_post)

    notifier = notifiers.TelegramNotifier("token123", "chat456", timeout_sec=9)
    notifier.send("hello world")

    assert (
        captured["url"]
        == "https://api.telegram.org/bottoken123/sendMessage"
    )
    assert captured["json"] == {"chat_id": "chat456", "text": "hello world"}
    assert captured["timeout"] == 9


def test_build_notifier_from_env_falls_back_to_stdout(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

    notifier = notifiers.build_notifier_from_env()

    assert isinstance(notifier, notifiers.StdoutNotifier)
