#!/usr/bin/env python3
"""Track return-flight prices from Windhoek to the destinations in config.json.

Prices come from Google Flights via SerpApi (https://serpapi.com, free plan).
Each run appends one row per destination to data/prices.csv, rewrites
REPORT.md with the latest prices and trends, and optionally sends a Telegram
message when a price drops.
It can also email you a daily summary (or only price drops) through Gmail.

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
import smtplib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DATA_PATH = ROOT / "data" / "prices.csv"
REPORT_PATH = ROOT / "REPORT.md"

CSV_FIELDS = [
    "checked_at", "destination", "name", "depart_date", "return_date",
    "currency", "price", "airlines", "stops", "duration_min",
    "depart_time", "arrive_time", "layovers", "options_matching",
    "typical_low", "typical_high", "price_level",
]


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #

def clock(timestamp):
    """'2027-01-05 06:30' -> '06:30'."""
    return str(timestamp or "").split(" ")[-1]


def describe_option(option):
    """Pull departure/arrival times and layovers out of one SerpApi flight option."""
    legs = option.get("flights") or []
    layovers = option.get("layovers") or []
    first = legs[0] if legs else {}
    last = legs[-1] if legs else {}
    dep = (first.get("departure_airport") or {}).get("time", "")
    arr = (last.get("arrival_airport") or {}).get("time", "")
    lay_minutes = [l.get("duration") or 0 for l in layovers]
    lay_text = ", ".join(
        f"{l.get('id', '?')} {hours(l.get('duration'))}{' overnight' if l.get('overnight') else ''}"
        for l in layovers
    )
    return {
        "legs": legs,
        "stops": max(len(legs) - 1, 0),
        "depart_time": dep,
        "arrive_time": arr,
        "layovers": lay_text or "direct",
        "lay_minutes": lay_minutes,
        "overnight": any(l.get("overnight") for l in layovers),
        "duration": option.get("total_duration") or 0,
    }


def rejection(pref, info):
    """Why a flight option doesn't fit the preferences, or None if it does."""
    if info["stops"] > pref.get("max_stops", 9):
        return f"{info['stops']} stops"
    if info["depart_time"]:
        h, m = map(int, clock(info["depart_time"]).split(":"))
        mins = h * 60 + m
        lo = pref.get("earliest_departure")
        hi = pref.get("latest_departure")
        if lo and mins < int(lo[:2]) * 60 + int(lo[3:5]):
            return f"departs {clock(info['depart_time'])} (too early)"
        if hi and mins > int(hi[:2]) * 60 + int(hi[3:5]):
            return f"departs {clock(info['depart_time'])} (too late)"
    if info["lay_minutes"]:
        if min(info["lay_minutes"]) < pref.get("min_layover_minutes", 0):
            return f"layover only {hours(min(info['lay_minutes']))}"
        if max(info["lay_minutes"]) > pref.get("max_layover_minutes", 10**6):
            return f"layover {hours(max(info['lay_minutes']))}"
    if pref.get("avoid_overnight_layovers") and info["overnight"]:
        return "overnight layover"
    if pref.get("max_total_hours") and info["duration"] > pref["max_total_hours"] * 60:
        return f"takes {hours(info['duration'])}"
    return None


def passes(pref, info):
    return rejection(pref, info) is None


def fetch_serpapi(cfg, dest, api_key, explain=False):
    """Return the cheapest round-trip option that fits the preferences, or None."""
    pref = cfg.get("preferences", {})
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
    # Filtering happens below, on our side. Google's own filter parameters were
    # tested and dropped good matches, so we fetch every option and check each one.

    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        # SerpApi explains the problem in a JSON body; show it instead of just "400"
        body = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(body).get("error", body)
        except ValueError:
            pass
        raise RuntimeError(f"SerpApi {exc.code}: {body[:300]}") from None

    if "error" in data:
        # Google returning nothing for strict filters is reported as an "error"
        if "hasn't returned any results" in str(data["error"]):
            return None
        raise RuntimeError(data["error"])

    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    options = [o for o in options if isinstance(o.get("price"), (int, float))]
    if explain:
        cur = cfg.get("display_currency", cfg["currency"])
        print(f"\n=== {dest['name']} ({dest['code']}): {len(options)} options ===")
        for o in sorted(options, key=lambda o: o["price"]):
            info = describe_option(o)
            why = rejection(pref, info)
            airlines = " / ".join(sorted({l.get("airline", "?") for l in info["legs"]}))
            print(f"{'REJECT ' + why if why else 'OK':<32} {money(cur, o['price']):>11}  "
                  f"{times(info)}  {hours(info['duration'])}  {info['layovers']}  [{airlines}]")
        return None

    # Keep only the options that fit the preferences.
    matching = [(o, info) for o in options if passes(pref, info := describe_option(o))]
    if not matching:
        return None

    cheapest, info = min(matching, key=lambda m: m[0]["price"])
    legs = info["legs"]
    airlines = " / ".join(sorted({leg.get("airline", "?") for leg in legs}))
    if "," in dest["code"] and legs:   # several airports searched: say which one won
        arrived = (legs[-1].get("arrival_airport") or {}).get("id")
        if arrived:
            airlines += f" (to {arrived})"
    insights = data.get("price_insights") or {}
    typical = insights.get("typical_price_range") or [None, None]

    return {
        "price": round(cheapest["price"]),
        "airlines": airlines,
        "stops": info["stops"],
        "duration_min": info["duration"],
        "depart_time": info["depart_time"],
        "arrive_time": info["arrive_time"],
        "layovers": info["layovers"],
        "options_matching": f"{len(matching)}/{len(options)}",
        "typical_low": typical[0] if len(typical) > 0 else "",
        "typical_high": typical[1] if len(typical) > 1 else "",
        "price_level": insights.get("price_level", ""),
    }


def fetch_demo(cfg, dest):
    """Fake but plausible prices so the pipeline can be tested without a key."""
    base = {"CMB": 19000, "ZNZ": 11000, "MLE": 21000, "SEZ": 17000,
            "HKT": 18500, "HAN,SGN": 22000, "TNR": 12500}.get(dest["code"], 15000)
    price = round(base * random.uniform(0.9, 1.12))
    dep_h = random.randint(6, 21)
    return {
        "price": price,
        "airlines": random.choice(["Ethiopian", "Qatar Airways", "Emirates", "Airlink / Kenya Airways"]),
        "stops": random.choice([1, 2]),
        "duration_min": random.randint(900, 1600),
        "depart_time": f"{cfg['depart_date']} {dep_h:02d}:{random.choice(['05', '30', '45'])}",
        "arrive_time": f"2027-01-06 {random.randint(5, 22):02d}:15",
        "layovers": random.choice(["JNB 2h10, ADD 3h05", "DOH 4h40", "JNB 1h50, NBO 6h20 overnight"]),
        "options_matching": f"{random.randint(5, 20)}/25",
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
    existing = load_history()
    if existing and list(existing[0].keys()) != CSV_FIELDS:
        rows = existing + rows          # columns changed: rewrite the file with the new header
        DATA_PATH.unlink()
    new_file = not DATA_PATH.exists()
    with DATA_PATH.open("a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, restval="", extrasaction="ignore")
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


def summarize(cfg, history):
    """One summary dict per destination, cheapest first."""
    out = []
    for dest in cfg["destinations"]:
        h = history_for(history, dest["code"], cfg)
        if not h:
            out.append({"dest": dest, "latest": None, "sort": float("inf")})
            continue
        latest = h[-1]
        price = float(latest["price"])
        lowest = min(float(r["price"]) for r in h)
        diff = price - float(h[-2]["price"]) if len(h) > 1 else None
        if diff is None:
            change = "new"
        elif diff:
            change = f"{'🔻' if diff < 0 else '🔺'} {int(abs(diff)):,}"
        else:
            change = "–"
        level = latest.get("price_level") or ""
        if latest.get("typical_low") and latest.get("typical_high"):
            level = f"{level} (usual {int(float(latest['typical_low'])):,}–{int(float(latest['typical_high'])):,})"
        out.append({
            "dest": dest, "latest": latest, "sort": price, "price": price,
            "lowest": lowest, "diff": diff, "change": change, "level": level.strip(),
            "is_low": price <= lowest,
        })
    out.sort(key=lambda r: r["sort"])
    return out


def google_flights_url(cfg, dest):
    """Link that opens Google Flights on the same route and dates."""
    to = " or ".join(dest["code"].split(","))
    q = f"Flights to {to} from {cfg['origin']} on {cfg['depart_date']} through {cfg['return_date']}"
    return ("https://www.google.com/travel/flights?" +
            urllib.parse.urlencode({"q": q, "curr": "NAD", "hl": "en", "gl": "NA"}))


def times(row):
    dep, arr = row.get("depart_time"), row.get("arrive_time")
    if not dep:
        return "–"
    day_note = ""
    if arr and arr.split(" ")[0] != dep.split(" ")[0]:
        day_note = f" ({arr.split(' ')[0][5:]})"   # arrival date if it's a later day
    return f"{clock(dep)} → {clock(arr)}{day_note}"


def pref_summary(cfg):
    p = cfg.get("preferences", {})
    bits = []
    if "max_stops" in p:
        bits.append("direct only" if p["max_stops"] == 0 else f"max {p['max_stops']} stop(s)")
    if p.get("earliest_departure") or p.get("latest_departure"):
        bits.append(f"departing {p.get('earliest_departure', '00:00')}–{p.get('latest_departure', '23:59')}")
    if p.get("min_layover_minutes") or p.get("max_layover_minutes"):
        bits.append(f"layovers {hours(p.get('min_layover_minutes', 0))}–{hours(p.get('max_layover_minutes', 1440))}")
    if p.get("avoid_overnight_layovers"):
        bits.append("no overnight layovers")
    if p.get("max_total_hours"):
        bits.append(f"max {p['max_total_hours']}h door to door")
    return ", ".join(bits) or "none"


def build_report(cfg, history, now):
    cur = cfg.get("display_currency", cfg["currency"])
    group = cfg.get("group_size", 1)
    lines = [
        f"# Flight prices from {cfg['origin_name']} ({cfg['origin']})",
        "",
        f"Return trips **{cfg['depart_date']} → {cfg['return_date']}**, economy, per person. "
        f"Group total is for {group} people.",
        "",
        f"_Last checked: {now:%Y-%m-%d %H:%M} UTC_",
        "",
        "| Destination | Now (pp) | Change | Lowest seen | Group total | Departs → arrives | Stops & layovers | Total time | Airlines | Google says |",
        "|---|---:|---:|---:|---:|---|---|---:|---|---|",
    ]
    for r in summarize(cfg, history):
        d, l = r["dest"], r["latest"]
        if not l:
            lines.append(f"| [{d['name']}]({google_flights_url(cfg, d)}) | no matching flights yet | | | | | | | | |")
            continue
        star = " ⭐" if r["is_low"] else ""
        lines.append(
            f"| [{d['name']}]({google_flights_url(cfg, d)}) | {money(cur, r['price'])}{star} | {r['change']} | "
            f"{money(cur, r['lowest'])} | {money(cur, r['price'] * group)} | {times(l)} | "
            f"{l['stops']}: {l.get('layovers') or '–'} | {hours(l['duration_min'])} | "
            f"{l['airlines']} | {r['level']} |"
        )
    lines += [
        "",
        "⭐ = at or below the lowest price seen so far. Times are the outbound flight (local time). "
        "Tap a destination to open it in Google Flights.",
        "",
        "Only flights matching your preferences count: " + pref_summary(cfg) + ".",
        "",
        "Prices come from Google Flights through SerpApi and can change by the time you book. "
        "Always confirm on the airline or booking site.",
        "",
        "Full history: [`data/prices.csv`](data/prices.csv)",
        "",
    ]
    return "\n".join(lines)


def build_email(cfg, history, drops, now):
    """Return (subject, plain_text, html) for the daily email."""
    cur = cfg.get("display_currency", cfg["currency"])
    group = cfg.get("group_size", 1)
    summary = [r for r in summarize(cfg, history) if r["latest"]]
    cheapest = summary[0] if summary else None

    if drops:
        names = ", ".join(row["name"].split(",")[0] for row, _, _ in drops)
        subject = f"✈️ Price drop: {names}"
    elif cheapest:
        subject = (f"✈️ Flights {cfg['depart_date']}: cheapest {cheapest['dest']['name'].split(',')[0]} "
                   f"{money(cur, cheapest['price'])}")
    else:
        subject = "✈️ Flight tracker: no prices today"

    intro = (f"Return flights from {cfg['origin_name']}, {cfg['depart_date']} → {cfg['return_date']}, "
             f"economy, per person (group total for {group}).")
    text = [intro, ""]
    if drops:
        text.append("PRICE DROPS:")
        for row, prev, lowest in drops:
            tag = " (new low)" if float(row["price"]) < lowest else ""
            text.append(f"  {row['name']}: {money(cur, row['price'])}, was {money(cur, prev)}{tag}")
        text.append("")
    for r in summary:
        star = " *lowest so far*" if r["is_low"] else ""
        text.append(f"{r['dest']['name']}: {money(cur, r['price'])} pp ({r['change']}), "
                    f"group {money(cur, r['price'] * group)}, {r['latest']['airlines']}{star}\n"
                    f"    {times(r['latest'])}, {r['latest']['stops']} stop(s): "
                    f"{r['latest'].get('layovers') or '–'}, {hours(r['latest']['duration_min'])} total\n"
                    f"    Check: {google_flights_url(cfg, r['dest'])}")
    text += ["", "Prices can change before you book. Always confirm on the airline or booking site."]

    td = 'style="padding:6px 10px;border-bottom:1px solid #ddd;text-align:{}"'
    rows_html = []
    for r in summary:
        bg = ' style="background:#eaf7ea"' if r["is_low"] else ""
        rows_html.append(
            f"<tr{bg}><td {td.format('left')}><b>{escape(r['dest']['name'])}</b> "
            f"<a href=\"{escape(google_flights_url(cfg, r['dest']))}\" style=\"font-size:12px\">Check on Google Flights →</a><br>"
            f"<small>{escape(r['latest']['airlines'])}<br>"
            f"🛫 {escape(times(r['latest']))} · {hours(r['latest']['duration_min'])}<br>"
            f"{r['latest']['stops']} stop(s): {escape(r['latest'].get('layovers') or '–')}</small></td>"
            f"<td {td.format('right')}><b>{money(cur, r['price'])}</b>{' ⭐' if r['is_low'] else ''}<br>"
            f"<small>{r['change']}</small></td>"
            f"<td {td.format('right')}>{money(cur, r['price'] * group)}<br>"
            f"<small>low {money(cur, r['lowest'])}</small></td></tr>"
        )
    drops_html = ""
    if drops:
        items = "".join(
            f"<li><b>{escape(row['name'])}</b>: {money(cur, row['price'])}, was {money(cur, prev)}"
            f"{' (new low)' if float(row['price']) < lowest else ''}</li>"
            for row, prev, lowest in drops)
        drops_html = f'<h3 style="color:#1a7f37">🔻 Price drops</h3><ul>{items}</ul>'
    html = f"""<div style="font-family:Arial,sans-serif;max-width:600px">
<h2>✈️ Flight prices</h2><p>{escape(intro)}</p>{drops_html}
<table style="border-collapse:collapse;width:100%;font-size:14px">
<tr><th {td.format('left')}>Destination</th><th {td.format('right')}>Per person</th>
<th {td.format('right')}>Group of {group}</th></tr>{''.join(rows_html)}</table>
<p style="color:#666;font-size:12px">⭐ = lowest seen so far. Times are the outbound flight.
Filters: {escape(pref_summary(cfg))}. Checked {now:%Y-%m-%d %H:%M} UTC.
Prices can change before you book, so always confirm on the airline or booking site.</p></div>"""
    return subject, "\n".join(text), html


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


def send_email(subject, text, html):
    """Send via Gmail (or any SMTP server). Needs EMAIL_USER and EMAIL_APP_PASSWORD."""
    user = os.environ.get("EMAIL_USER")
    password = os.environ.get("EMAIL_APP_PASSWORD")
    if not user or not password:
        print("Email not sent: EMAIL_USER / EMAIL_APP_PASSWORD not set.")
        return
    to = os.environ.get("EMAIL_TO") or user
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Flight Tracker <{user}>"
    msg["To"] = to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    password = password.replace(" ", "")
    errors = []
    # Gmail occasionally drops a connection, so try a few times and both ports.
    for attempt in range(1, 4):
        for port in (465, 587):
            step = "connect"
            try:
                if port == 465:
                    smtp = smtplib.SMTP_SSL(host, 465, timeout=30)
                else:
                    smtp = smtplib.SMTP(host, 587, timeout=30)
                    smtp.starttls()
                with smtp:
                    step = "login"
                    smtp.login(user, password)
                    step = "send"
                    smtp.send_message(msg)
                print(f"Email sent to {to}")
                return True
            except smtplib.SMTPAuthenticationError as exc:
                print(f"Email failed: Gmail rejected the login. Check EMAIL_USER and "
                      f"EMAIL_APP_PASSWORD (must be an app password). {exc}", file=sys.stderr)
                return False
            except Exception as exc:
                errors.append(f"try {attempt} port {port} at {step}: {type(exc).__name__} {exc}")
        time.sleep(10 * attempt)
    print("Email failed after retries: " + " | ".join(errors), file=sys.stderr)
    return False


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--demo", action="store_true", help="use fake prices (no API key needed)")
    parser.add_argument("--explain", metavar="CODES",
                        help="list all flights for these destinations (e.g. ZNZ,SEZ or 'all') "
                             "and say why each one passes or fails your preferences; saves nothing")
    parser.add_argument("--email-only", action="store_true",
                        help="resend the email from the saved prices without searching again")
    parser.add_argument("--preview-email", metavar="FILE",
                        help="write the email as HTML to FILE instead of sending it")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text())
    api_key = os.environ.get("SERPAPI_KEY")
    if not args.demo and not api_key and not args.email_only:
        sys.exit("Set SERPAPI_KEY (free at serpapi.com) or run with --demo.")

    if args.email_only:
        history = load_history()
        last = max((r["checked_at"] for r in history), default=None)
        if not last:
            sys.exit("No saved prices yet.")
        latest = [r for r in history if r["checked_at"] == last]
        earlier = [r for r in history if r["checked_at"] < last]
        drops = find_drops(cfg, earlier, latest)
        when = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        subject, text, html = build_email(cfg, history, drops, when)
        if args.preview_email:
            Path(args.preview_email).write_text(html)
            print(f"Preview written: {subject}")
        elif not send_email(subject, text, html):
            sys.exit(1)
        return

    if args.explain:
        wanted = None if args.explain == "all" else set(args.explain.replace(",", ";").split(";"))
        for dest in cfg["destinations"]:
            if wanted is None or dest["code"] in wanted or any(w in dest["code"].split(",") for w in wanted):
                try:
                    fetch_serpapi(cfg, dest, api_key, explain=True)
                except Exception as exc:
                    print(f"{dest['code']}: {exc}")
        return

    now = datetime.now(timezone.utc)
    history = load_history()

    # Scheduled runs fire at several times as a backup (GitHub sometimes skips
    # one). Only the first successful run of the day actually checks prices.
    if os.environ.get("ONCE_PER_DAY") == "true" and not args.demo:
        today = now.strftime("%Y-%m-%d")
        if any(r.get("checked_at", "").startswith(today) for r in history):
            print(f"Already checked prices today ({today}); skipping this backup run.")
            return
    new_rows, failures = [], []

    for dest in cfg["destinations"]:
        try:
            result = fetch_demo(cfg, dest) if args.demo else fetch_serpapi(cfg, dest, api_key)
        except Exception as exc:
            failures.append(f"{dest['code']}: {exc}")
            continue
        if not result:
            failures.append(f"{dest['code']}: no flights match your preferences")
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
        print(f"{dest['code']}: {money(cfg.get('display_currency', cfg['currency']), row['price'])}  {row['airlines']}")

    drops = find_drops(cfg, history, new_rows)
    append_rows(new_rows)
    all_rows = history + new_rows
    REPORT_PATH.write_text(build_report(cfg, all_rows, now))

    if drops:
        cur = cfg.get("display_currency", cfg["currency"])
        msg = ["✈️ Flight price drop!"]
        for row, prev, lowest in drops:
            tag = " (new low)" if float(row["price"]) < lowest else ""
            msg.append(f"{row['name']}: {money(cur, row['price'])} pp, was {money(cur, prev)}{tag}")
        msg.append(f"{cfg['origin_name']} {cfg['depart_date']} → {cfg['return_date']}")
        print("\n".join(msg))
        send_telegram("\n".join(msg))

    # email_mode: "daily" = every run, "drops" = only when a price drops, "off" = never
    mode = cfg.get("email_mode", "daily")
    if new_rows and (mode == "daily" or (mode == "drops" and drops)):
        subject, text, html = build_email(cfg, all_rows, drops, now)
        if args.preview_email:
            Path(args.preview_email).write_text(html)
            print(f"Email preview written to {args.preview_email}  |  Subject: {subject}")
        else:
            send_email(subject, text, html)

    for f in failures:
        print(f"WARNING {f}", file=sys.stderr)
    if not new_rows:
        sys.exit("No prices fetched.")


if __name__ == "__main__":
    main()
