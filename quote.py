#!/usr/bin/env python3
"""One-off flight quotes from Google Flights (via SerpApi), separate from the daily tracker.

Each argument is one search:
    WDH-HAN:2026-12-31>SGN-WDH:2027-01-11   open-jaw / multi-city (legs joined by >)
    WDH-HAN:2026-12-31/2027-01-11            return trip
    HAN-PQC:2027-01-05                       one-way

Optional: --adults N (default 1, so prices are per person).
Prints the cheapest options with times, stops and layovers. Uses the same
SERPAPI_KEY and search counter (data/usage.json) as tracker.py.
"""

import argparse
import json
import os
import sys
import urllib.parse

import tracker


def parse(spec):
    legs = []
    for part in spec.split(">"):
        route, dates = part.split(":")
        a, b = route.split("-")
        legs.append((a, b, dates))
    return legs


def search(spec, adults, cfg, key):
    legs = parse(spec)
    params = {"engine": "google_flights", "currency": cfg["currency"], "hl": "en", "gl": "na",
              "adults": str(adults), "api_key": key}
    if len(legs) > 1:
        params["type"] = "3"
        params["multi_city_json"] = json.dumps(
            [{"departure_id": a, "arrival_id": b, "date": d} for a, b, d in legs])
    else:
        a, b, d = legs[0]
        params["departure_id"], params["arrival_id"] = a, b
        if "/" in d:
            params["type"], (params["outbound_date"], params["return_date"]) = "1", d.split("/")
        else:
            params["type"], params["outbound_date"] = "2", d
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    tracker.count_search()
    with tracker.urllib.request.urlopen(url, timeout=60) as resp:
        data = json.load(resp)
    if "error" in data:
        print(f"\n=== {spec}: {data['error']}")
        return
    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    options = sorted((o for o in options if o.get("price")), key=lambda o: o["price"])
    pi = data.get("price_insights") or {}
    print(f"\n=== {spec}  ({len(options)} options; Google: {pi.get('price_level', '?')}, "
          f"usual {pi.get('typical_price_range', '?')}, adults={adults}) ===")
    for o in options[:8]:
        info = tracker.describe_option(o)
        airlines = " / ".join(sorted({l.get("airline", "?") for l in info["legs"]}))
        print(f"{tracker.money('N$', o['price']):>11}  {tracker.times(info)}  "
              f"{tracker.hours(info['duration'])}  {info['stops']} stop(s): {info['layovers']}  [{airlines}]")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("searches", nargs="+")
    ap.add_argument("--adults", type=int, default=1)
    args = ap.parse_args()
    key = os.environ.get("SERPAPI_KEY") or sys.exit("Set SERPAPI_KEY.")
    cfg = json.loads(tracker.CONFIG_PATH.read_text())
    tracker.load_usage()
    for spec in args.searches:
        try:
            search(spec, args.adults, cfg, key)
        except Exception as exc:
            print(f"\n=== {spec}: failed: {exc}")
    tracker.save_usage()
    print(f"\nSearches used this month: {tracker.searches_used()}")


if __name__ == "__main__":
    main()
