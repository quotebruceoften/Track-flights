# Track flights ✈️

Tracks return flight prices from **Windhoek (WDH)** to the January 2027 destinations Bruce is considering, every day, for **5 → 15 January 2027**.

| Code | Destination |
|---|---|
| CMB | Colombo, Sri Lanka |
| ZNZ | Zanzibar, Tanzania |
| MLE | Malé, Maldives |
| SEZ | Mahé, Seychelles |
| HKT | Phuket, Thailand |
| HAN,SGN | Vietnam: Hanoi or Ho Chi Minh City, whichever is cheaper |
| TNR | Antananarivo, Madagascar |

**👉 Latest prices: [REPORT.md](REPORT.md)** (cheapest first, per person and for a group of 6)

## How it works

- A GitHub Action runs `tracker.py` every morning (~06:17 Namibian time, with backup times at ~07:43 and ~10:11 in case GitHub skips a run; only one check happens per day).
- It asks Google Flights (through [SerpApi](https://serpapi.com)) for the cheapest economy return on your dates.
- Each price is saved to `data/prices.csv`, and `REPORT.md` is rewritten with today's price, the change since the last check, the lowest seen so far, and whether Google thinks the price is low, typical or high.
- It emails you a summary every morning, cheapest first. The subject line says **Price drop** when a fare falls 5% or more or hits a new low.
- It can also send a Telegram message on drops (optional).

## Setup (about 5 minutes, from your phone works)

1. **Get a free SerpApi key:** sign up at serpapi.com and copy your API key from the dashboard. The free plan covers 7 destinations once a day.
2. **Add it to the repo:** on GitHub go to **Settings → Secrets and variables → Actions → New repository secret**. Name: `SERPAPI_KEY`, value: your key.
3. **Run it once:** go to **Actions → Track flight prices → Run workflow**. After a minute, `REPORT.md` appears.

### Email updates (Gmail)

Gmail needs an **app password** (a special 16-character password just for this). Your normal password won't work.

1. Turn on **2-Step Verification** for your Google account if it isn't on yet: myaccount.google.com → Security.
2. Go to **myaccount.google.com/apppasswords**, type a name like `Flight tracker` and tap **Create**. Copy the 16-character password.
3. Add two repo secrets (same place as `SERPAPI_KEY`):
   - `EMAIL_USER`: your Gmail address
   - `EMAIL_APP_PASSWORD`: the 16-character app password
4. Optional: add `EMAIL_TO` to send to a different address, or several separated by commas (for example, the rest of the group).

To get emails only when a price drops, set `"email_mode": "drops"` in `config.json` (`"off"` turns emails off).

### Optional: Telegram alerts

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Send your new bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the `chat.id` number.
3. Add two more repo secrets: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

## Advice, target prices, other dates

- **Advice:** each destination gets a tip: ✅ good time to book, 📈 rising (book soon), 📉 falling (could wait), ➖ steady, or ⚠️ pricey. It uses Google's low/typical/high rating for the route, plus the tracker's own price history (it compares with about a week ago, so it gets useful after a week). Google's 60-day price history is used too on the busier routes where it's published. In the last 3 weeks before departure it switches to ⏰ book soon.
- **Target prices:** set `target_prices` in `config.json` (per person, N$). When a fare hits a target, the email subject starts with 🎯. This works even with `email_mode: "drops"`.
- **Other dates:** `flexible_dates` checks extra departure dates (same trip length) for chosen destinations, shown in their own table. These use only *spare* searches: the daily checks are reserved first, and the rest is spread evenly through the month (about 1 extra date a day in December, all of them daily in January). Usage is logged in `data/usage.json`; set `monthly_search_budget` below 250 to keep a safety margin.
- **Countdown and auto-stop:** emails show days to go, and tracking stops by itself on the departure date.

## Flight preferences

Only flights that fit `preferences` in `config.json` are counted. The tracker reports the cheapest flight that matches them, not just the cheapest overall.

| Setting | Default | Meaning |
|---|---|---|
| `max_stops` | `2` | 0 = direct only, 1 = up to one stop, 2 = up to two stops |
| `earliest_departure` / `latest_departure` | `06:00` / `23:00` | Window for leaving Windhoek (local time) |
| `min_layover_minutes` | `75` | Shortest connection allowed, so bags and people make it |
| `max_layover_minutes` | `480` | Longest wait allowed at any airport (8h) |
| `avoid_overnight_layovers` | `false` | `true` skips flights with a layover through the night |
| `max_total_hours` | `30` | Longest door-to-door travel time |

Remove a setting to stop filtering on it.

To see every flight and why each one passes or fails, open **Actions → Track flight prices → Run workflow** and type destination codes (e.g. `ZNZ;CMB`, or `all`) in the explain box. Explain runs don't save anything or send email. The report and emails show each flight's departure and arrival times, every layover with its length, and how many of Google's options matched.

Times and layovers are for the **outbound** flight. The return leg would need an extra search per destination, which doesn't fit SerpApi's free plan.

## Changing what's tracked

Edit `config.json`:

- `depart_date` / `return_date`: trip dates (YYYY-MM-DD). Changing them starts a fresh price history for the new dates.
- `destinations`: add or remove airports (IATA codes). Several airports in one code, like `HAN,SGN`, count as one search and return the cheapest.
- `group_size`: how many people the group total is worked out for.
- `alert_drop_percent`: how big a drop triggers an alert.
- `email_mode`: `daily` (default), `drops` or `off`.
- `currency`: what Google Flights is asked for. Google doesn't support NAD, so it uses `ZAR` (same value, 1:1).
- `display_currency`: the label shown in the report and emails (`N$`).

## Run it on your own computer

```bash
python tracker.py --demo                 # fake prices, tests everything without a key
python tracker.py --demo --preview-email email.html   # see what the email looks like
SERPAPI_KEY=your_key python tracker.py   # real prices
```

Only the Python standard library is used (Python 3.9+), so there's nothing to install.

## One-off quotes

**Actions → Quote flights → Run workflow** looks up any route without touching the daily tracker, for example:

- `WDH-HAN:2026-12-31>SGN-WDH:2027-01-11` (into Hanoi, home from Ho Chi Minh City)
- `WDH-CMB:2027-01-05/2027-01-15` (return trip)
- `HAN-PQC:2027-01-05` (one-way)

Results are in the run log. Each search uses one SerpApi search.
