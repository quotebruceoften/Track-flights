#!/usr/bin/env python3
"""Track return-flight prices from Windhoek to the destinations in config.json.

Prices come from Google Flights via SerpApi (https://serpapi.com, free plan).
Each run appends one row per destination to data/prices.csv, rewrites
REPORT.md with the latest prices and trends, and optionally sends a Telegram
message when a price drops.

Uses only the Python standard library.

Usage:
    SERPAPI_KEY=xxxx python tracker.py           # live run
    python tracker.py --demo                     # fake prices, to test the report
"""

import argparse
import csv
import json
import os
import random
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DATA_PATH = ROOT / "data" / "prices.csv"
REPORT_PATH = ROOT / "REPORT.md"

CSV_FIELDS = [
    "checked_at", "destination", "name", "depart_date", "return_date",
    "currency", "price", "airlines", "stops", "duration_min",
    "typical_low", "typical_high", "price_level",
]


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #

def fetch_serpapi(cfg, dest, api_key):
    """Return the cheapest round-trip option for one destination, or None."""
    params = {
        "engine": "google_flights",
        "departure_id": cfg["origin"],
        "arrival_id": dest["code"],
        "outbound_date": cfg["depart_date"],
        "return_date": cfg["return_date"],
        "type": "1",                 # 1 = round trip
        "adults": "1",               # per-person price; group total worked out later
        "currency": cfg["currency"],
        "hl": "en",
        "gl": "na",
        "api_key": api_key,
    }
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = json.load(resp)

    if "error" in data:
        raise RuntimeError(data["error"])

    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    options = [o for o in options if isinstance(o.get("price"), (int, float))]
    if not options:
        return None

    cheapest = min(options, key=lambda o: o["price"])
    legs = cheapest.get("flights") or []
    airlines = sorted({leg.get("airline", "?") for leg in legs})
    insights = data.get("price_insights") or {}
    typical = insights.get("typical_price_range") or [None, None]

    return {
        "price": round(cheapest["price"]),
        "airlines": " / ".join(airlines),
        "stops": max(len(legs) - 1, 0),
        "duration_min": cheapest.get("total_duration", ""),
        "typical_low": typical[0] if len(typical) > 0 else "",
        "typical_high": typical[1] if len(typical) > 1 else "",
        "price_level": insights.get("price_level", ""),
    }


def fetch_demo(cfg, dest):
    """Fake but plausible prices so the pipeline can be tested without a key."""
    base = {"CMB": 19000, "ZNZ": 11000, "MLE": 21000, "SEZ": 17000,
            "HKT": 18500, "SGN": 20000, "TNR": 12500}.get(dest["code"], 15000)
    price = round(base * random.uniform(0.9, 1.12))
    return {
        "price": price,
        "airlines": random.choice(["Ethiopian", "Qatar Airways", "Emirates", "Airlink / Kenya Airways"]),
        "stops": random.choice([1, 2]),
        "duration_min": random.randint(900, 1600),
        "typical_low": round(base * 0.85),
        "typical_high": round(base * 1.2),
        "price_level": random.choice(["low", "typical", "high"]),
    }


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

def load_history():
    if not DATA_PATH.exists():
        return []
    with DATA_PATH.open(newline="") as f:
        return list(csv.DictReader(f))


def append_rows(rows):
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    new_file = not DATA_PATH.exists()
    with DATA_PATH.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def history_for(history, code, cfg):
    """Prices for one destination on the currently configured dates, oldest first."""
    return [
        r for r in history
        if r["destination"] == code
        and r["depart_date"] == cfg["depart_date"]
        and r["return_date"] == cfg["return_date"]
        and r["price"]
    ]


# --------------------------------------------------------------------------- #
# Report + alerts
# --------------------------------------------------------------------------- #

def money(cur, value):
    return f"{cur} {int(float(value)):,}"


def hours(minutes):
    try:
        m = int(float(minutes))
    except (TypeError, ValueError):
        return "–"
    return f"{m // 60}h{m % 60:02d}"


def build_report(cfg, history, now):
    cur = cfg["currency"]
    group = cfg.get("group_size", 1)
    lines = [
        f"# Flight prices from {cfg['origin_name']} ({cfg['origin']})",
        "",
        f"Return trips **{cfg['depart_date']} → {cfg['return_date']}**, economy, per person. "
        f"Group total is for {group} people.",
        "",
        f"_Last checked: {now:%Y-%m-%d %H:%M} UTC_",
        "",
        "| Destination | Now (pp) | Change | Lowest seen | Group total | Google says | Airlines | Stops | Time |",
        "|---|---:|---:|---:|---:|---|---|---:|---:|",
    ]

    rows = []
    for dest in cfg["destinations"]:
        h = history_for(history, dest["code"], cfg)
        if not h:
            rows.append((float("inf"), f"| {dest['name']} | no data yet | | | | | | | |"))
            continue
        latest = h[-1]
        price = float(latest["price"])
        lowest = min(float(r["price"]) for r in h)
        if len(h) > 1:
            prev = float(h[-2]["price"])
            diff = price - prev
            arrow = "🔻" if diff < 0 else ("🔺" if diff > 0 else "–")
            change = f"{arrow} {int(abs(diff)):,}" if diff else "–"
        else:
            change = "new"
        level = latest.get("price_level") or ""
        if latest.get("typical_low") and latest.get("typical_high"):
            level = f"{level} (usual {int(float(latest['typical_low'])):,}–{int(float(latest['typical_high'])):,})"
        best = " ⭐" if price <= lowest else ""
        rows.append((price, (
            f"| {dest['name']} ({dest['code']}) | {money(cur, price)}{best} | {change} | "
            f"{money(cur, lowest)} | {money(cur, price * group)} | {level} | "
            f"{latest['airlines']} | {latest['stops']} | {hours(latest['duration_min'])} |"
        )))

    rows.sort(key=lambda r: r[0])           # cheapest first
    lines += [r[1] for r in rows]
    lines += [
        "",
        "⭐ = at or below the lowest price seen so far.",
        "",
        "Prices come from Google Flights through SerpApi and can change by the time you book. "
        "Always confirm on the airline or booking site.",
        "",
        "Full history: [`data/prices.csv`](data/prices.csv)",
        "",
    ]
    return "\n".join(lines)


def find_drops(cfg, history, new_rows):
    """Destinations whose new price fell by at least alert_drop_percent, or hit a new low."""
    threshold = cfg.get("alert_drop_percent", 5) / 100
    drops = []
    for row in new_rows:
        past = history_for(history, row["destination"], cfg)
        if not past:
            continue
        prev = float(past[-1]["price"])
        lowest = min(float(r["price"]) for r in past)
        price = float(row["price"])
        if price <= prev * (1 - threshold) or price < lowest:
            drops.append((row, prev, lowest))
    return drops


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return
    body = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", body, timeout=30)
    except Exception as exc:  # an alert failing should never break tracking
        print(f"Telegram alert failed: {exc}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--demo", action="store_true", help="use fake prices (no API key needed)")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text())
    api_key = os.environ.get("SERPAPI_KEY")
    if not args.demo and not api_key:
        sys.exit("Set SERPAPI_KEY (free at serpapi.com) or run with --demo.")

    now = datetime.now(timezone.utc)
    history = load_history()
    new_rows, failures = [], []

    for dest in cfg["destinations"]:
        try:
            result = fetch_demo(cfg, dest) if args.demo else fetch_serpapi(cfg, dest, api_key)
        except Exception as exc:
            failures.append(f"{dest['code']}: {exc}")
            continue
        if not result:
            failures.append(f"{dest['code']}: no flights returned")
            continue
        row = {
            "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "destination": dest["code"],
            "name": dest["name"],
            "depart_date": cfg["depart_date"],
            "return_date": cfg["return_date"],
            "currency": cfg["currency"],
            **result,
        }
        new_rows.append(row)
        print(f"{dest['code']}: {money(cfg['currency'], row['price'])}  {row['airlines']}")

    drops = find_drops(cfg, history, new_rows)
    append_rows(new_rows)
    REPORT_PATH.write_text(build_report(cfg, history + new_rows, now))

    if drops:
        cur = cfg["currency"]
        msg = ["✈️ Flight price drop!"]
        for row, prev, lowest in drops:
            tag = " (new low)" if float(row["price"]) < lowest else ""
            msg.append(f"{row['name']}: {money(cur, row['price'])} pp, was {money(cur, prev)}{tag}")
        msg.append(f"{cfg['origin_name']} {cfg['depart_date']} → {cfg['return_date']}")
        print("\n".join(msg))
        send_telegram("\n".join(msg))

    for f in failures:
        print(f"WARNING {f}", file=sys.stderr)
    if not new_rows:
        sys.exit("No prices fetched.")


if __name__ == "__main__":
    main()
