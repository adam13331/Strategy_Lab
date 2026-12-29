"""Phone notifications and two-way control through a Telegram bot.

Outbound messages are queued so a slow or unreachable Telegram server never
slows down a generation, stress or MT5 run.  The bot polls for messages only
from the chat ID saved in Settings, so other Telegram users cannot send
commands to the server.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime
from typing import Any

_LOG = logging.getLogger(__name__)
_API = "https://api.telegram.org"

_send_queue: "queue.Queue[str]" = queue.Queue()
_worker_lock = threading.Lock()
_worker: threading.Thread | None = None


def _runtime():
    from .runtime import load_runtime
    return load_runtime()


def _telegram(token: str, method: str, payload: dict[str, Any] | None = None,
              timeout: float = 15.0) -> tuple[Any, str]:
    """Call one Bot API method. Returns (result, error text)."""
    token = str(token or "").strip()
    if not token:
        return None, "Telegram bot token is not set"
    try:
        import httpx
        response = httpx.post(
            f"{_API}/bot{token}/{method}",
            json=payload or {},
            timeout=timeout,
        )
        try:
            data = response.json()
        except Exception:  # noqa: BLE001 - non-JSON error page
            data = {}
        if not response.is_success or not data.get("ok"):
            detail = (data.get("description") or response.text[:300]
                      or f"HTTP {response.status_code}")
            return None, str(detail)
        return data.get("result"), ""
    except Exception as exc:  # noqa: BLE001 - network failure must not crash the app
        return None, f"{type(exc).__name__}: {exc}"


def send_telegram(text: str, *, token: str | None = None,
                  chat_id: str | int | None = None,
                  timeout: float = 15.0) -> tuple[bool, str]:
    """Send a Telegram message, splitting it below the 4096 character limit."""
    rt = _runtime()
    tok = str(token if token is not None else rt.notify_telegram_token).strip()
    chat = str(chat_id if chat_id is not None else rt.notify_telegram_chat_id).strip()
    if not tok:
        return False, "Telegram bot token is not set"
    if not chat:
        return False, "Telegram chat ID is not set"
    body = str(text or "").strip()
    if not body:
        return True, ""
    for start in range(0, len(body), 3900):
        chunk = body[start:start + 3900]
        _, err = _telegram(
            tok, "sendMessage",
            {
                "chat_id": chat,
                "text": chunk,
                "disable_web_page_preview": True,
            },
            timeout=timeout,
        )
        if err:
            return False, err
    return True, ""


def _ensure_worker() -> None:
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(
                target=_worker_loop, daemon=True, name="sqx-telegram-send")
            _worker.start()


def _worker_loop() -> None:
    while True:
        text = _send_queue.get()
        try:
            ok, err = send_telegram(text)
            if not ok:
                _LOG.warning("Telegram notification failed: %s", err)
        except Exception:  # noqa: BLE001
            _LOG.exception("Telegram notification worker failed")
        finally:
            _send_queue.task_done()


def _enqueue(text: str) -> None:
    _ensure_worker()
    _send_queue.put(text)


def _configured(flag: str) -> bool:
    rt = _runtime()
    if not rt.notify_enabled:
        return False
    if not str(rt.notify_telegram_token or "").strip():
        return False
    if not str(rt.notify_telegram_chat_id or "").strip():
        return False
    return bool(getattr(rt, flag, True))


def _notify(flag: str, title: str, lines: list[Any]) -> bool:
    if not _configured(flag):
        return False
    body = "\n".join(str(line) for line in lines if line is not None and line != "")
    _enqueue(f"SQX · {title}\n{body}")
    return True


def _secs(value: float | None) -> str:
    if value is None:
        return "?"
    total = max(0, int(round(float(value))))
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m {total % 60}s"
    return f"{total // 3600}h {(total % 3600) // 60}m"


# ------------------------------------------------------------- event alerts
def generation_started(run_id: str, name: str, cfg: Any,
                       resumed: bool = False) -> bool:
    data = cfg if isinstance(cfg, dict) else getattr(cfg, "model_dump", lambda: {})()
    symbols = ", ".join(str(s) for s in data.get("symbols") or [])
    title = "Generation resumed" if resumed else "Generation started"
    return _notify("notify_generation", title, [
        f"Run: {name} ({run_id})",
        f"{data.get('timeframe', '?')} · {symbols} · target {data.get('target_accepted', '?')}",
    ])


def generation_finished(run_id: str, name: str, status: str,
                        accepted: int, target: int, attempts: int,
                        elapsed: float | None, error: str | None = None) -> bool:
    lines = [
        f"Run: {name} ({run_id})",
        f"Status: {status} · accepted {accepted}/{target} · attempts {attempts} · {_secs(elapsed)}",
    ]
    if error:
        lines.append(f"Error: {error}")
    return _notify("notify_generation", "Generation finished", lines)


def strategy_accepted(run_id: str, name: str, strategy_id: str,
                      symbol: str, timeframe: str, accepted: int,
                      target: int, oos_sharpe: Any = None) -> bool:
    sharp = (f" · OOS Sharpe {float(oos_sharpe):.2f}"
             if isinstance(oos_sharpe, (int, float)) else "")
    return _notify("notify_accept", f"Strategy accepted ({accepted}/{target})", [
        f"{strategy_id} · {symbol} {timeframe}{sharp}",
        f"Run: {name} ({run_id})",
    ])


def stress_started(stress_id: str, name: str, strategies: int,
                   tests_requested: int) -> bool:
    return _notify("notify_stress", "Stress pipeline started", [
        f"Stress: {name} ({stress_id})",
        f"Strategies: {strategies} · tests requested: {tests_requested}",
    ])


def stress_finished(stress_id: str, name: str, status: str,
                    strategies_done: int, strategies_total: int,
                    survivors: int, tests_run: int,
                    error: str | None = None) -> bool:
    lines = [
        f"Stress: {name} ({stress_id})",
        f"Status: {status} · strategies {strategies_done}/{strategies_total} "
        f"· survivors {survivors} · tests {tests_run}",
    ]
    if error:
        lines.append(f"Error: {error}")
    return _notify("notify_stress", "Stress pipeline finished", lines)


def mt5_started(mt5_run_id: str, name: str, strategies_total: int) -> bool:
    return _notify("notify_mt5", "MT5 parity run started", [
        f"Run: {name} ({mt5_run_id})",
        f"Strategies: {strategies_total}",
    ])


def mt5_finished(mt5_run_id: str, name: str, status: str,
                 done: int, total: int, passed: int,
                 elapsed: float | None, error: str | None = None) -> bool:
    lines = [
        f"Run: {name} ({mt5_run_id})",
        f"Status: {status} · strategies {done}/{total} · passed {passed} · {_secs(elapsed)}",
    ]
    if error:
        lines.append(f"Error: {error}")
    return _notify("notify_mt5", "MT5 parity run finished", lines)


# --------------------------------------------------------------- bot commands
HELP_TEXT = (
    "Commands:\n"
    "/status — active generation, stress and MT5 runs\n"
    "/runs — recent generation runs\n"
    "/templates — saved generation templates\n"
    "/generate [template] — start a generation from a saved template\n"
    "/stop [all|stress|mt5] — stop the active generation or all jobs\n"
    "/resume [run_id] — resume the latest stopped or failed generation\n"
    "/help — show this list\n"
)

HELP_TEXT = HELP_TEXT.replace("—", "-")


def _status_text() -> str:
    lines = [f"Time: {datetime.now():%Y-%m-%d %H:%M:%S}"]
    try:
        from .runner import manager as run_manager
        live = run_manager.live_run()
        if live:
            snap = live.snapshot()
            rec = _run_name(snap["run_id"])
            lines.append(
                f"Generation: {snap['status']} · {snap['accepted']}/{snap['target']} "
                f"accepted · {snap['attempts']} attempts · {_secs(snap['elapsed'])}"
            )
            lines.append(f"  {rec} ({snap['run_id']})")
        else:
            rows = _recent_runs(1)
            if rows:
                r = rows[0]
                stats = r.get("stats") or {}
                lines.append(
                    f"Generation: idle · last {r.get('status')} "
                    f"({r.get('run_id')}) · {stats.get('accepted', 0)}/"
                    f"{stats.get('target', 0)} accepted"
                )
            else:
                lines.append("Generation: idle")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"Generation: status error: {exc}")

    try:
        from .stress_runner import stress_manager
        active = []
        for st in list(stress_manager.active.values()):
            if st.status in ("queued", "running", "stopping"):
                snap = st.snapshot()
                active.append(
                    f"Stress {snap['stress_id']}: {snap['status']} · "
                    f"{snap['strategies_done']}/{snap['strategies_total']} strategies · "
                    f"survivors {snap['survivors']} · {_secs(snap['elapsed'])}"
                )
        lines.append("Stress: " + ("; ".join(active) if active else "idle"))
    except Exception as exc:  # noqa: BLE001
        lines.append(f"Stress: status error: {exc}")

    try:
        from .mt5_backtest import manager as mt5_manager
        with mt5_manager._lock:  # noqa: SLF001 - same package, read-only list
            jobs = list(mt5_manager._jobs.values())  # noqa: SLF001
        active = []
        for job in jobs:
            if job.status in ("queued", "running", "stopping"):
                snap = job.snapshot()
                active.append(
                    f"MT5 {snap['mt5_run_id']}: {snap['status']} · "
                    f"{snap['strategies_done']}/{snap['strategies_total']} · "
                    f"{_secs(snap['elapsed'])}"
                )
        lines.append("MT5 parity: " + ("; ".join(active) if active else "idle"))
    except Exception as exc:  # noqa: BLE001
        lines.append(f"MT5 parity: status error: {exc}")
    return "\n".join(lines)


def _run_name(run_id: str) -> str:
    try:
        from .store import store
        rec = store.get_run(run_id) or {}
        return str(rec.get("name") or run_id)
    except Exception:  # noqa: BLE001
        return run_id


def _recent_runs(limit: int = 8) -> list[dict[str, Any]]:
    try:
        from .store import store
        return store.list_runs(limit)
    except Exception:  # noqa: BLE001
        return []


def _runs_text() -> str:
    rows = _recent_runs(8)
    if not rows:
        return "No generation runs yet."
    lines = ["Recent generation runs:"]
    for row in rows:
        stats = row.get("stats") or {}
        acc = stats.get("accepted")
        target = stats.get("target")
        attempts = stats.get("attempts")
        extra = ""
        if acc is not None:
            extra = f" · {acc}/{target or '?'} accepted · {attempts or 0} attempts"
        lines.append(
            f"{row.get('run_id')} · {row.get('status')}{extra}\n"
            f"  {row.get('name') or '(unnamed)'}"
        )
    return "\n".join(lines)


def _templates() -> list[dict[str, Any]]:
    try:
        from .templates import list_templates
        return list_templates()
    except Exception:  # noqa: BLE001
        return []


def _templates_text() -> str:
    items = _templates()
    if not items:
        return ("No saved generation templates. Save one on the Generate page, "
                "then use /generate <name>.")
    lines = ["Saved generation templates:"]
    for t in items:
        cfg = t.get("config") or {}
        syms = ", ".join(str(s) for s in cfg.get("symbols") or [])
        lines.append(
            f"- {t.get('name')}: {cfg.get('timeframe', '?')} {syms} · "
            f"target {cfg.get('target_accepted', '?')}"
        )
    lines.append("Start one with: /generate <name>")
    return "\n".join(lines)


def _generate_text(args: str) -> str:
    items = _templates()
    if not items:
        return ("No saved generation templates. Save a setup on the Generate page first.")
    name = args.strip()
    if not name:
        if len(items) == 1:
            template = items[0]
        else:
            return _templates_text() + "\nUse: /generate <name>"
    else:
        template = next(
            (t for t in items
             if str(t.get("name", "")).strip().lower() == name.lower()), None)
        if template is None:
            return f"Template not found: {name}\n\n" + _templates_text()
    try:
        from .runner import manager as run_manager
        from .strategy import GenerateConfig
        cfg = GenerateConfig.model_validate(template.get("config") or {})
        info = run_manager.start(
            cfg, name=f"Telegram: {template['name']}", clear_banks=False)
        return (
            f"Generation started: {info.get('name')}\n"
            f"Run: {info.get('run_id')}\n"
            f"Use /status to follow it."
        )
    except Exception as exc:  # noqa: BLE001
        return f"Could not start generation: {exc}"


def _stop_text(args: str) -> str:
    from .mt5_backtest import manager as mt5_manager
    from .runner import manager as run_manager
    from .stress_runner import stress_manager

    target = (args.strip().lower() or "generation")
    stopped: list[str] = []

    if target in ("generation", "gen", "run", "all"):
        live = run_manager.live_run()
        if live and run_manager.stop(live.run_id):
            stopped.append(f"generation {live.run_id}")

    if target in ("stress", "all"):
        for st in list(stress_manager.active.values()):
            if st.status in ("queued", "running", "stopping"):
                if stress_manager.stop(st.stress_id):
                    stopped.append(f"stress {st.stress_id}")

    if target in ("mt5", "all"):
        with mt5_manager._lock:  # noqa: SLF001
            jobs = list(mt5_manager._jobs.values())  # noqa: SLF001
        for job in jobs:
            if job.status in ("queued", "running", "stopping"):
                if mt5_manager.stop(job.mt5_run_id):
                    stopped.append(f"MT5 {job.mt5_run_id}")

    if target not in ("generation", "gen", "run", "stress", "mt5", "all"):
        return "Usage: /stop [all|stress|mt5]"
    if not stopped:
        return "Nothing was running to stop."
    return "Stopping: " + ", ".join(stopped)


def _resume_text(args: str) -> str:
    from .runner import manager as run_manager
    from .store import store

    run_id = args.strip()
    if not run_id:
        row = next((r for r in store.list_runs(30)
                    if r.get("status") in run_manager.RESUMABLE), None)
        if not row:
            return "No stopped or failed generation run to resume."
        run_id = str(row["run_id"])
    try:
        info = run_manager.resume(run_id)
        return f"Generation resumed: {info.get('name')} ({run_id})"
    except Exception as exc:  # noqa: BLE001
        return f"Could not resume: {exc}"


def handle_command(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    head, _, args = text.partition(" ")
    cmd = head.split("@", 1)[0].lower()
    if cmd in ("/start", "/help", "help"):
        return HELP_TEXT
    if cmd in ("/status", "status"):
        return _status_text()
    if cmd in ("/runs", "runs"):
        return _runs_text()
    if cmd in ("/templates", "templates"):
        return _templates_text()
    if cmd == "/generate":
        return _generate_text(args)
    if cmd == "/stop":
        return _stop_text(args)
    if cmd == "/resume":
        return _resume_text(args)
    return "Unknown command. /help shows the command list."


# ---------------------------------------------------------- Telegram polling
_poller_lock = threading.Lock()
_poller: threading.Thread | None = None
_poller_stop = threading.Event()
_seen_lock = threading.Lock()
_seen_chats: dict[str, dict[str, str]] = {}


def _remember_chat(chat: dict[str, Any], text: str) -> None:
    cid = chat.get("id")
    if cid is None:
        return
    label = (chat.get("username") or chat.get("title")
             or " ".join(x for x in (chat.get("first_name"),
                                     chat.get("last_name")) if x)
             or str(cid))
    with _seen_lock:
        _seen_chats[str(cid)] = {
            "id": str(cid),
            "label": str(label),
            "text": str(text or "")[:80],
        }


def _poller_loop() -> None:
    offset = 0
    last_error = ""
    while not _poller_stop.is_set():
        rt = _runtime()
        token = str(rt.notify_telegram_token or "").strip()
        chat_id = str(rt.notify_telegram_chat_id or "").strip()
        if not (rt.notify_enabled and token and chat_id):
            _poller_stop.wait(3.0)
            continue
        result, err = _telegram(
            token, "getUpdates",
            {"offset": offset, "timeout": 20, "allowed_updates": ["message"]},
            timeout=30.0,
        )
        if err:
            if err != last_error:
                _LOG.warning("Telegram polling failed: %s", err)
                last_error = err
            _poller_stop.wait(5.0)
            continue
        last_error = ""
        for update in result or []:
            try:
                update_id = int(update.get("update_id") or 0)
                offset = max(offset, update_id + 1)
                message = update.get("message") or {}
                _remember_chat(message.get("chat") or {},
                               str(message.get("text") or ""))
                chat = str((message.get("chat") or {}).get("id") or "")
                if chat != chat_id:
                    continue
                reply = handle_command(str(message.get("text") or ""))
                if reply:
                    send_telegram(reply, token=token, chat_id=chat_id)
            except Exception:  # noqa: BLE001
                _LOG.exception("Telegram command handling failed")


def start_poller() -> None:
    global _poller
    with _poller_lock:
        if _poller is not None and _poller.is_alive():
            return
        _poller_stop.clear()
        _poller = threading.Thread(
            target=_poller_loop, daemon=True, name="sqx-telegram-poller")
        _poller.start()


def detect_chats(token: str | None = None) -> dict[str, Any]:
    """List chats that sent updates to the bot. Useful before chat ID is saved."""
    rt = _runtime()
    tok = str(token if token is not None else rt.notify_telegram_token).strip()
    if not tok:
        return {"ok": False, "error": "Save a Telegram bot token first."}
    result, err = _telegram(
        tok, "getUpdates",
        {"timeout": 0, "limit": 100, "allowed_updates": ["message"]},
        timeout=10.0,
    )
    if err:
        if "terminated by other getUpdates" in err:
            with _seen_lock:
                seen = list(_seen_chats.values())
            if seen:
                return {"ok": True, "chats": seen}
            return {"ok": False, "error":
                    "The server is polling Telegram right now. Send /start to the "
                    "bot again, wait 3 seconds, then press Detect chat ID."}
        return {"ok": False, "error": err}
    chats: dict[str, dict[str, str]] = {}
    with _seen_lock:
        chats.update(_seen_chats)
    for update in result or []:
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        _remember_chat(chat, str(message.get("text") or ""))
        cid = chat.get("id")
        if cid is None:
            continue
        with _seen_lock:
            chats[str(cid)] = dict(_seen_chats.get(str(cid)) or {})
    bot_id = ""
    me, me_err = _telegram(tok, "getMe", timeout=10.0)
    if not me_err and isinstance(me, dict):
        bot_id = str(me.get("id") or "")
    if bot_id:
        chats.pop(bot_id, None)
    return {"ok": True, "chats": list(chats.values())}


def test_notification() -> dict[str, Any]:
    rt = _runtime()
    if not str(rt.notify_telegram_token or "").strip():
        return {"ok": False, "error": "Add and save a Telegram bot token first."}
    if not str(rt.notify_telegram_chat_id or "").strip():
        return {"ok": False, "error": "Add and save a chat ID first."}
    tok = str(rt.notify_telegram_token or "").strip()
    chat = str(rt.notify_telegram_chat_id or "").strip()
    me, me_err = _telegram(tok, "getMe", timeout=10.0)
    if not me_err and isinstance(me, dict) and str(me.get("id") or "") == chat:
        return {"ok": False, "error":
                "This is the bot's own ID, not your chat ID. Send /start to "
                "the bot, then click Detect chat ID and save again."}
    ok, err = send_telegram(
        "SQX test notification - phone notifications work.", timeout=15.0)
    if not ok:
        return {"ok": False, "error": err}
    return {"ok": True}
