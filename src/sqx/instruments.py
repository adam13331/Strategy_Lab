"""Per-symbol contract economics.

The engine used to assume every symbol was a non-JPY FX pair: 100 000 units
per lot and a pip guessed from the symbol suffix.  That is wrong for JPY
quotes, metals, indices and crypto, and it made the exported EA's pip/contract
inputs heuristics as well.

An instrument record describes how a price move turns into money:

``contract_size``
    Units of the quote currency per 1.0 price move per lot (FX: 100 000;
    gold: 100 ounces; an index CFD: 1).
``conversion``
    How quote-currency P/L becomes account-currency P/L:

    * ``quote``          - quote currency *is* the account currency (EURUSD
      on a USD account, XAUUSD, indices), so no conversion.
    * ``inverse_price``  - P/L is in the quote currency and must be divided
      by the pair's price (USDJPY on a USD account).  This is the only mode
      that depends on the price, hence the kernel flag.
    * ``static``         - a user-supplied ``conversion_rate`` (for example
      an EUR-quoted pair on a USD account).

Records are inferred on import and editable from the Data page; nothing here
touches the network.
"""

from __future__ import annotations

import json
import re
from typing import Any

FX_CURRENCIES = {
    "AUD", "CAD", "CHF", "CNH", "CZK", "DKK", "EUR", "GBP", "HKD", "HUF",
    "JPY", "MXN", "NOK", "NZD", "PLN", "SEK", "SGD", "TRY", "USD", "ZAR",
}

# symbol prefix -> (contract size, pip size, digits)
CRYPTO = {
    "BTC": (1.0, 1.0, 2), "ETH": (1.0, 0.1, 2), "XRP": (1.0, 0.0001, 5),
    "LTC": (1.0, 0.01, 2), "SOL": (1.0, 0.01, 2), "DOGE": (1.0, 0.0001, 5),
}

INDEXES = {
    "US30": (1.0, 1.0, 1), "US500": (1.0, 0.1, 1), "US100": (1.0, 0.1, 1),
    "USATECHIDX": (10.0, 1.0, 2), "USATECH100": (10.0, 1.0, 2),
    "NAS100": (1.0, 0.1, 1), "NQ": (1.0, 0.25, 2), "ES": (1.0, 0.25, 2),
    "YM": (1.0, 1.0, 0), "RTY": (1.0, 0.1, 1), "GER40": (1.0, 1.0, 1),
    "DAX": (1.0, 1.0, 1), "UK100": (1.0, 1.0, 1), "JP225": (1.0, 1.0, 0),
    "HK50": (1.0, 1.0, 0), "AUS200": (1.0, 1.0, 1), "FRA40": (1.0, 0.1, 1),
    "EU50": (1.0, 0.1, 1), "SPX": (1.0, 0.1, 1),
}

COMMODITIES = {
    "XAU": (100.0, 0.01, 2), "GOLD": (100.0, 0.01, 2),
    "XAG": (5000.0, 0.001, 3), "SILVER": (5000.0, 0.001, 3),
    "WTI": (1000.0, 0.01, 2), "USOIL": (1000.0, 0.01, 2),
    "UKOIL": (1000.0, 0.01, 2), "BRENT": (1000.0, 0.01, 2),
    "NGAS": (1000.0, 0.001, 3),
}


def base_symbol(symbol: str) -> str:
    """Strip broker suffixes such as ``USDJPY.TICK`` or ``EURUSD#``."""
    return re.split(r"[.#]", str(symbol).upper().strip(), maxsplit=1)[0]


def _record(symbol: str, contract: float, pip: float, digits: int,
            quote: str, account: str, conversion: str,
            rate: float = 1.0) -> dict[str, Any]:
    tick_value = pip * contract * (rate if conversion == "static" else 1.0)
    return {
        "symbol": symbol,
        "contract_size": float(contract),
        "pip_size": float(pip),
        "tick_size": float(pip),
        "digits": int(digits),
        "min_lot": 0.01,
        "lot_step": 0.01,
        "commission_per_lot": 0.0,
        "spread_pips": 0.0,
        "slippage_pips": 0.0,
        "swap_long_per_lot": 0.0,
        "swap_short_per_lot": 0.0,
        "swap_triple_day": 2,
        "market_hours": None,
        "quote_currency": quote,
        "account_currency": account,
        "conversion": conversion,
        "conversion_rate": float(rate),
        # Account-currency value of one pip for one lot; 0 means the
        # conversion depends on price (inverse_price).
        "tick_value": 0.0 if conversion == "inverse_price" else tick_value,
        "source": "inferred",
    }


def infer(symbol: str, account: str = "USD") -> dict[str, Any]:
    """Best-effort economics for a symbol without a stored record."""
    sym = base_symbol(symbol)
    account = account.upper()

    for prefix, (contract, pip, digits) in CRYPTO.items():
        if sym.startswith(prefix):
            return _record(sym, contract, pip, digits, "USD", account, "quote")

    for prefix, (contract, pip, digits) in INDEXES.items():
        if sym.startswith(prefix):
            return _record(sym, contract, pip, digits, "USD", account, "quote")

    for prefix, (contract, pip, digits) in COMMODITIES.items():
        if sym.startswith(prefix):
            quote = "USD"
            conversion = "quote" if account == "USD" else "static"
            return _record(sym, contract, pip, digits, quote, account,
                           conversion, 1.0)

    if re.fullmatch(r"[A-Z]{6}", sym):
        base, quote = sym[:3], sym[3:]
        if base in FX_CURRENCIES and quote in FX_CURRENCIES:
            pip = 0.01 if quote == "JPY" else 0.0001
            digits = 3 if quote == "JPY" else 5
            if quote == account:
                conversion = "quote"
            elif quote == "JPY" and account == "USD":
                # 100 000 JPY per lot / USDJPY price = USD.
                conversion = "inverse_price"
            else:
                conversion = "static"
            return _record(sym, 100_000.0, pip, digits, quote, account,
                           conversion, 1.0)

    # Unknown instrument: one unit per price point, 5-digit FX-style pip.
    return _record(sym, 1.0, 0.0001, 5, account, account, "quote")


_DAY_ALIASES = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4,
                "sat": 5, "sun": 6}
_RANGE_RE = re.compile(
    r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")


def _clock_minutes(hour: int, minute: int, *, allow_24: bool) -> int:
    if allow_24 and hour == 24 and minute == 0:
        return 1440
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError(f"Bad clock time {hour:02d}:{minute:02d}")
    return hour * 60 + minute


def normalise_market_hours(raw: Any) -> dict[str, str] | None:
    """Validate and canonicalise trading sessions per weekday.

    The schedule is an object keyed by weekday (``0`` = Monday ... ``6`` =
    Sunday) whose value is one or more ``HH:MM-HH:MM`` intervals separated by
    commas.  Missing days and blank values mean the market is closed that day.
    ``None`` means no restriction at all (all hours open).
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = json.loads(text)
        except ValueError as exc:
            raise ValueError("market_hours must be a JSON object") from exc
    if not isinstance(raw, dict):
        raise ValueError("market_hours must be an object keyed by weekday")
    out: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip().lower()
        if name in _DAY_ALIASES:
            day = _DAY_ALIASES[name]
        else:
            try:
                day = int(name)
            except ValueError as exc:
                raise ValueError(f"Bad market-hours day: {key!r}") from exc
            if not 0 <= day <= 6:
                raise ValueError(f"Bad market-hours day: {key!r}")
        if value is None:
            text = ""
        elif isinstance(value, str):
            text = value.strip()
        elif isinstance(value, (list, tuple)):
            text = ", ".join(str(v) for v in value).strip()
        else:
            raise ValueError(f"Bad market hours for day {day}: {value!r}")
        spans: list[str] = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            m = _RANGE_RE.match(part)
            if not m:
                raise ValueError(
                    f"Bad market hours {part!r}; use HH:MM-HH:MM")
            h1, m1, h2, m2 = (int(x) for x in m.groups())
            start = _clock_minutes(h1, m1, allow_24=False)
            end = _clock_minutes(h2, m2, allow_24=True)
            if end == 0:
                end = 1440
            if end < start:
                raise ValueError(
                    f"Market hours {part!r} end before they start")
            if end == start and start != 0:
                continue
            spans.append(f"{start // 60:02d}:{start % 60:02d}-"
                         f"{end // 60:02d}:{end % 60:02d}")
        out[str(day)] = ", ".join(spans)
    return out


def parse_market_hours(raw: Any) -> dict[int, list[tuple[int, int]]]:
    """Schedule -> ``{weekday: [(start_minute, end_minute), ...]}``.

    Minutes are inclusive, ``0`` = Monday, and ``1440`` is 24:00.  An empty
    result with a non-None schedule means every day is closed.
    """
    schedule = normalise_market_hours(raw)
    if schedule is None:
        return {}
    out: dict[int, list[tuple[int, int]]] = {}
    for key, text in schedule.items():
        day = int(key)
        spans: list[tuple[int, int]] = []
        for part in text.split(","):
            part = part.strip()
            if not part:
                continue
            m = _RANGE_RE.match(part)
            if not m:
                continue
            h1, m1, h2, m2 = (int(x) for x in m.groups())
            spans.append((_clock_minutes(h1, m1, allow_24=False),
                          _clock_minutes(h2, m2, allow_24=True)))
        if spans:
            out[day] = spans
    return out


def normalise(symbol: str, data: dict[str, Any],
              account: str = "USD") -> dict[str, Any]:
    """Fill missing/blank fields of an edited record from ``infer``."""
    defaults = infer(symbol, account)
    out = dict(defaults)
    for key, value in (data or {}).items():
        if key in out and value is not None and value != "":
            out[key] = value
    out["symbol"] = str(symbol).upper()
    out["source"] = "manual"
    out["contract_size"] = float(out["contract_size"])
    out["pip_size"] = float(out["pip_size"])
    out["tick_size"] = float(out["tick_size"])
    out["digits"] = int(out["digits"])
    out["market_hours"] = normalise_market_hours(out.get("market_hours"))
    out["commission_per_lot"] = float(out.get("commission_per_lot") or 0.0)
    out["spread_pips"] = float(out.get("spread_pips") or 0.0)
    out["slippage_pips"] = float(out.get("slippage_pips") or 0.0)
    out["swap_long_per_lot"] = float(out.get("swap_long_per_lot") or 0.0)
    out["swap_short_per_lot"] = float(out.get("swap_short_per_lot") or 0.0)
    raw_triple = out.get("swap_triple_day")
    out["swap_triple_day"] = int(2 if raw_triple in (None, "") else raw_triple)
    out["conversion_rate"] = float(out.get("conversion_rate") or 1.0)
    out["tick_value"] = (
        0.0 if out["conversion"] == "inverse_price"
        else float(out["pip_size"]) * float(out["contract_size"])
        * (out["conversion_rate"] if out["conversion"] == "static" else 1.0)
    )
    return out


def from_mt5_spec(symbol: str, spec: dict[str, Any],
                  account: str = "USD",
                  base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build an instrument record from a MetaTrader 5 symbol specification.

    ``spec`` is one entry of an MT5 ``ConfigSymbols`` export (or any dict with
    the same fields).  Only fields that describe the instrument's contract
    economics are taken over; ``pip_size`` is deliberately kept from inference
    because SQX measures pips in whole price units, not MT5 points.
    """
    account = account.upper()
    data: dict[str, Any] = {}
    if base:
        for key in ("commission_per_lot", "spread_pips", "slippage_pips",
                    "min_lot", "lot_step", "conversion_rate"):
            if base.get(key) is not None:
                data[key] = base[key]

    def _num(key: str) -> Any:
        value = spec.get(key)
        if value is None or value == "":
            return None
        return value

    if _num("ContractSize") is not None:
        data["contract_size"] = float(spec["ContractSize"])
    if _num("Digits") is not None:
        data["digits"] = int(float(spec["Digits"]))
    if _num("TickSize") is not None:
        data["tick_size"] = float(spec["TickSize"])
    if _num("SwapLong") is not None:
        data["swap_long_per_lot"] = float(spec["SwapLong"])
    if _num("SwapShort") is not None:
        data["swap_short_per_lot"] = float(spec["SwapShort"])
    if _num("Swap3Day") is not None:
        # MT5 day numbers: 0 = Sunday ... 6 = Saturday.
        # SQX day numbers: 0 = Monday ... 6 = Sunday.
        data["swap_triple_day"] = (int(float(spec["Swap3Day"])) - 1) % 7
    if _num("CurrencyProfit") is not None:
        data["quote_currency"] = str(spec["CurrencyProfit"]).upper()

    sessions = spec.get("SessionsTrades") or spec.get("SessionsQuotes")
    if isinstance(sessions, list) and len(sessions) == 7:
        market_hours: dict[str, str] = {}
        for mt5_day, day_sessions in enumerate(sessions):
            our_day = (mt5_day - 1) % 7
            spans: list[str] = []
            if isinstance(day_sessions, list):
                for session in day_sessions:
                    if not isinstance(session, dict):
                        continue
                    try:
                        open_min = int(float(session.get("Open", 0)))
                        close_min = int(float(session.get("Close", 0)))
                    except (TypeError, ValueError):
                        continue
                    if close_min == 0:
                        close_min = 1440
                    if close_min > open_min:
                        spans.append(
                            f"{open_min // 60:02d}:{open_min % 60:02d}-"
                            f"{close_min // 60:02d}:{close_min % 60:02d}")
            market_hours[str(our_day)] = ", ".join(spans)
        data["market_hours"] = market_hours

    return normalise(symbol, data, account)
