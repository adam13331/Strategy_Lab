from types import SimpleNamespace

import httpx

from sqx import notifications


def _settings(**kw):
    data = {
        "notify_enabled": True,
        "notify_telegram_token": "token",
        "notify_telegram_chat_id": "123",
        "notify_generation": True,
        "notify_accept": False,
        "notify_stress": True,
        "notify_mt5": True,
    }
    data.update(kw)
    return SimpleNamespace(**data)


class _Response:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code
        self.is_success = 200 <= status_code < 300
        self.text = str(data)

    def json(self):
        return self._data


def test_generation_events_are_queued_only_when_enabled(monkeypatch):
    queued = []
    monkeypatch.setattr(notifications, "_enqueue", queued.append)
    monkeypatch.setattr(notifications, "_runtime", lambda: _settings())

    assert notifications.generation_started(
        "run1", "Test run",
        {"timeframe": "H1", "symbols": ["EURUSD"], "target_accepted": 50})
    assert queued and "Generation started" in queued[0]
    assert "EURUSD" in queued[0] and "target 50" in queued[0]

    # Accept alerts default off, so they are not queued.
    assert not notifications.strategy_accepted(
        "run1", "Test run", "sid", "EURUSD", "H1", 1, 50, 1.2)
    assert len(queued) == 1

    # Disabling notifications blocks everything.
    monkeypatch.setattr(notifications, "_runtime",
                        lambda: _settings(notify_enabled=False))
    assert not notifications.generation_finished(
        "run1", "Test run", "completed", 50, 50, 1000, 60.0)
    assert len(queued) == 1


def test_send_telegram_uses_bot_api_and_reports_errors(monkeypatch):
    calls = []

    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        return _Response({"ok": True, "result": {"message_id": 1}})

    monkeypatch.setattr(httpx, "post", fake_post)
    ok, err = notifications.send_telegram(
        "hello", token="tok", chat_id="42")
    assert ok and err == ""
    assert calls[0][0].endswith("/bottok/sendMessage")
    assert calls[0][1]["chat_id"] == "42"
    assert calls[0][1]["text"] == "hello"

    monkeypatch.setattr(
        httpx, "post",
        lambda *a, **k: _Response(
            {"ok": False, "description": "Bad Request: chat not found"}, 400))
    ok, err = notifications.send_telegram("hello", token="tok", chat_id="42")
    assert not ok and "chat not found" in err


def test_bot_commands_help_templates_and_unknown(monkeypatch):
    assert "/status" in notifications.handle_command("/help@SQXBot")
    assert "Unknown command" in notifications.handle_command("/nope")

    monkeypatch.setattr(notifications, "_templates", lambda: [])
    assert "No saved generation templates" in notifications.handle_command(
        "/generate")

    monkeypatch.setattr(notifications, "_templates", lambda: [{
        "name": "Alpha",
        "config": {"timeframe": "H1", "symbols": ["EURUSD"],
                   "target_accepted": 10},
    }])
    started = {}

    import sqx.runner as runner
    monkeypatch.setattr(
        runner.manager, "start",
        lambda cfg, name=None, clear_banks=False: (
            started.update({"cfg": cfg, "name": name,
                            "clear_banks": clear_banks})
            or {"run_id": "r1", "name": name}))
    reply = notifications.handle_command("/generate alpha")
    assert "Generation started" in reply
    assert started["clear_banks"] is False
    assert started["cfg"].timeframe == "H1"
