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
    out["conversion_rate"] = float(out.get("conversion_rate") or 1.0)
    out["tick_value"] = (
        0.0 if out["conversion"] == "inverse_price"
        else float(out["pip_size"]) * float(out["contract_size"])
        * (out["conversion_rate"] if out["conversion"] == "static" else 1.0)
    )
    return out
