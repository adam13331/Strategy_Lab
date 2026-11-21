#!/usr/bin/env python3
"""StrategyQuant X conformance oracle.

Drives the installed ``sqcli`` and compares its exports against this engine's
trades.  Nothing here decrypts or redistributes anything: it runs the licensed
desktop product on the user's own machine and reads what that product exports.

    # what projects exist and what they contain (no sqcli needed)
    uv run python tools/sqx_oracle.py projects

    # export a databank / a strategy's orders / generated source
    uv run python tools/sqx_oracle.py databank --project "GOLD BREAKOUT M30 - Dukascopy" \
        --name Results --out /tmp/gold-results.csv
    uv run python tools/sqx_oracle.py orders --file strategy.sq4 --out /tmp/orders.csv
    uv run python tools/sqx_oracle.py source --strategy strategy.sq4 --engine MT5 \
        --out /tmp/ea.mq5

    # align an export against one of our banks
    uv run python tools/sqx_oracle.py compare --orders /tmp/orders.csv \
        --bank bank_xxx --strategy sid --symbol XAUUSD --pip-size 0.1

``--dry-run`` prints the ``sqcli`` command instead of running it.  Set
``SQX_HOME`` (or pass ``--install``) to the folder that holds ``sqcli``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_INSTALL = Path("/home/andris/Downloads/Original SQX/SQX_145_3228_linux_20261102")


# ------------------------------------------------------------------ cfx / disk

def read_project(cfx: Path) -> dict[str, Any]:
    """Read a ``.cfx`` project archive (flavour A) into a plain summary."""
    summary: dict[str, Any] = {"file": str(cfx), "tasks": [], "databanks": []}
    with zipfile.ZipFile(cfx) as zf:
        names = zf.namelist()
        summary["entries"] = names
        if "config.xml" not in names:
            raise ValueError(f"{cfx}: no config.xml at the archive root")
        root = ET.fromstring(zf.read("config.xml"))
    summary["name"] = root.get("name") or cfx.parent.name
    summary["version"] = root.get("version") or ""
    summary["kind"] = root.tag
    if root.tag == "Project":
        for task in root.iter("Task"):
            summary["tasks"].append({
                "type": task.get("type") or "",
                "name": task.get("name") or "",
                "title": task.get("title") or "",
                "file": task.get("taskXMLFile") or "",
                "template": task.get("templateFile") or "",
                "active": (task.get("active") or "true") == "true",
            })
        for bank in root.iter("Databank"):
            summary["databanks"].append({
                "name": bank.get("name") or "",
                "view": bank.get("view") or "",
                "sync": bank.get("syncType") or "",
            })
    return summary


def list_projects(install: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    projects = install / "user" / "projects"
    if not projects.is_dir():
        return out
    for folder in sorted(projects.iterdir()):
        cfx = folder / "project.cfx"
        if not folder.is_dir() or not cfx.is_file():
            continue
        try:
            out.append(read_project(cfx))
        except (ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
            out.append({"file": str(cfx), "error": str(exc)})
    return out


# ---------------------------------------------------------------------- sqcli

def sqcli_path(install: Path) -> Path:
    candidate = install / "sqcli"
    if candidate.is_file():
        return candidate
    found = shutil.which("sqcli")
    if found:
        return Path(found)
    raise SystemExit(
        f"sqcli not found under {install}; pass --install or set SQX_HOME")


def run_cli(install: Path, args: list[str], *, dry_run: bool = False,
            timeout: int = 900) -> dict[str, Any]:
    """Run one sqcli command and return its exit status and output."""
    if dry_run:
        # A dry run must work without the licensed installation present.
        exe = str(sqcli_path(install)) if (install / "sqcli").is_file() else "sqcli"
        cmd = [exe, *args]
        print(" ".join(_quote(a) for a in cmd))
        return {"cmd": cmd, "dry_run": True, "code": 0, "out": ""}
    cmd = [str(sqcli_path(install)), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return {"cmd": cmd, "code": proc.returncode,
            "out": (proc.stdout or "") + (proc.stderr or "")}


def _quote(arg: str) -> str:
    return f'"{arg}"' if " " in arg else arg


def cmd_projects(args: argparse.Namespace) -> int:
    install = Path(args.install)
    projects = list_projects(install)
    if args.json:
        print(json.dumps(projects, indent=2))
        return 0
    for row in projects:
        if "error" in row:
            print(f"{row['file']}: ERROR {row['error']}")
            continue
        counts: dict[str, int] = {}
        for task in row["tasks"]:
            counts[task["type"]] = counts.get(task["type"], 0) + 1
        task_text = ", ".join(f"{k}x{v}" for k, v in sorted(counts.items())) or "none"
        print(f"{row['name']}  (version {row['version'] or '?'})")
        print(f"  tasks: {task_text}")
        print(f"  databanks: {', '.join(b['name'] for b in row['databanks']) or 'none'}")
    return 0


def cmd_databank(args: argparse.Namespace) -> int:
    install = Path(args.install)
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    result = run_cli(install, ["-databank", "action=export", f"project={args.project}",
                               f"name={args.name}", f"file={out}"],
                     dry_run=args.dry_run)
    return _finish(result, out, args)


def cmd_orders(args: argparse.Namespace) -> int:
    install = Path(args.install)
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    result = run_cli(install, ["-tools", "action=orderstocsv",
                               f"file={Path(args.file).expanduser().resolve()}",
                               f"output={out}"], dry_run=args.dry_run)
    return _finish(result, out, args)


def cmd_source(args: argparse.Namespace) -> int:
    install = Path(args.install)
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    result = run_cli(install, ["-sourcecode", "action=generate",
                               f"engine={args.engine}",
                               f"s={Path(args.strategy).expanduser().resolve()}",
                               f"o={out}"], dry_run=args.dry_run)
    return _finish(result, out, args)


def cmd_run(args: argparse.Namespace) -> int:
    install = Path(args.install)
    started = run_cli(install, ["-project", "action=start", f"name={args.project}"],
                      dry_run=args.dry_run)
    if args.dry_run:
        return 0
    print(started["out"].strip())
    if started["code"] != 0:
        return started["code"]
    deadline = time.time() + args.wait
    while time.time() < deadline:
        status = run_cli(install, ["-project", "action=status",
                                   f"name={args.project}"], timeout=120)
        text = status["out"].strip()
        print(text)
        lowered = text.lower()
        if any(word in lowered for word in ("finished", "stopped", "error", "not running")):
            break
        time.sleep(args.poll)
    return 0


def _finish(result: dict[str, Any], out: Path, args: argparse.Namespace) -> int:
    if result.get("dry_run"):
        return 0
    if result["out"].strip():
        print(result["out"].strip())
    if result["code"] != 0:
        print(f"sqcli exited {result['code']}", file=sys.stderr)
        return result["code"]
    if not out.exists():
        print(f"sqcli reported success but {out} is missing", file=sys.stderr)
        return 1
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from sqx import parity
    from sqx.engine import pip_size as symbol_pip_size

    orders_csv = Path(args.orders).expanduser()
    if not orders_csv.is_file():
        raise SystemExit(f"orders export not found: {orders_csv}")

    sqx = parity.load_sqx_orders(orders_csv)
    print(f"SQX orders: {len(sqx)} from {orders_csv}")

    if args.python_trades:
        py_path = Path(args.python_trades).expanduser()
    else:
        if not (args.bank and args.strategy):
            raise SystemExit("pass --python-trades, or --bank and --strategy")
        from sqx.settings import RESULTS_DIR
        candidates = [
            RESULTS_DIR / "banks" / args.bank / f"{args.strategy}_trades.parquet",
            RESULTS_DIR / f"{args.run_id or ''}" / f"{args.strategy}_trades.parquet",
        ]
        py_path = next((p for p in candidates if p.is_file()), None)
        if py_path is None:
            raise SystemExit("no Python trades parquet for that bank/strategy")
    py = parity.load_python_trades(py_path)
    print(f"Python trades: {len(py)} from {py_path}")

    pip = args.pip_size or symbol_pip_size(args.symbol or "")
    result = parity.relabel(parity.compare_trades(
        py, sqx, pip,
        time_tolerance_sec=args.time_tolerance,
        price_tolerance_pips=args.price_tolerance,
        match_window_sec=args.match_window,
    ))
    result["context"] = {
        "counterpart": "sqx",
        "orders": str(orders_csv),
        "python_trades": str(py_path),
        "symbol": args.symbol,
        "pip_size": pip,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    print()
    print(parity.format_report(result))

    if args.json_out:
        out = Path(args.json_out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, default=str))
        print(f"\nresult: {out}")
    return 0 if result["passed"] else 1


# ------------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install", default=os.environ.get("SQX_HOME", str(DEFAULT_INSTALL)),
                    help="folder holding sqcli (default: $SQX_HOME)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the sqcli command instead of running it")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("projects", help="summarise user/projects/*/project.cfx")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_projects)

    p = sub.add_parser("databank", help="export a databank to CSV/XLSX")
    p.add_argument("--project", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_databank)

    p = sub.add_parser("orders", help="export a strategy's orders to CSV")
    p.add_argument("--file", required=True, help="strategy file (.sq4/.sqx)")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_orders)

    p = sub.add_parser("source", help="generate platform source code")
    p.add_argument("--strategy", required=True)
    p.add_argument("--engine", default="MT5",
                   help="generator engine name (MT4, MT5, JForex, EasyLanguage, ...)")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_source)

    p = sub.add_parser("run", help="start a project and poll until it finishes")
    p.add_argument("--project", required=True)
    p.add_argument("--wait", type=int, default=3600)
    p.add_argument("--poll", type=int, default=15)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("compare", help="align an SQX export against our trades")
    p.add_argument("--orders", required=True)
    p.add_argument("--python-trades", default="")
    p.add_argument("--bank", default="")
    p.add_argument("--strategy", default="")
    p.add_argument("--run-id", default="")
    p.add_argument("--symbol", default="")
    p.add_argument("--pip-size", type=float, default=0.0)
    p.add_argument("--time-tolerance", type=int, default=0)
    p.add_argument("--match-window", type=int, default=300)
    p.add_argument("--price-tolerance", type=float, default=2.0)
    p.add_argument("--json-out", default="")
    p.set_defaults(func=cmd_compare)

    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
