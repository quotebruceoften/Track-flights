# Track flights ✈️

Tracks return flight prices from **Windhoek (WDH)** to the January 2027 destinations Bruce is considering, every day, for **5 → 15 January 2027**.

| Code | Destination |
|---|---|
| CMB | Colombo, Sri Lanka |
| ZNZ | Zanzibar, Tanzania |
| MLE | Malé, Maldives |
| SEZ | Mahé, Seychelles |
| HKT | Phuket, Thailand |
| SGN | Ho Chi Minh City, Vietnam |
| TNR | Antananarivo, Madagascar |

**👉 Latest prices: [REPORT.md](REPORT.md)** (cheapest first, per person and for a group of 6)

## How it works

- A GitHub Action runs `tracker.py` every morning (~06:17 Namibian time).
- It asks Google Flights (through [SerpApi](https://serpapi.com)) for the cheapest economy return on your dates.
- Each price is saved to `data/prices.csv`, and `REPORT.md` is rewritten with today's price, the change since the last check, the lowest seen so far, and whether Google thinks the price is low, typical or high.
- If a price drops by 5% or more, or hits a new low, it can send you a Telegram message.

## Setup (about 5 minutes, from your phone works)

1. **Get a free SerpApi key:** sign up at serpapi.com and copy your API key from the dashboard. The free plan covers 7 destinations once a day.
2. **Add it to the repo:** on GitHub go to **Settings → Secrets and variables → Actions → New repository secret**. Name: `SERPAPI_KEY`, value: your key.
3. **Run it once:** go to **Actions → Track flight prices → Run workflow**. After a minute, `REPORT.md` appears.

### Optional: Telegram alerts

1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Send your new bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the `chat.id` number.
3. Add two more repo secrets: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

## Changing what's tracked

Edit `config.json`:

- `depart_date` / `return_date`: trip dates (YYYY-MM-DD). Changing them starts a fresh price history for the new dates.
- `destinations`: add or remove airports (IATA codes).
- `group_size`: how many people the group total is worked out for.
- `alert_drop_percent`: how big a drop triggers an alert.
- `currency`: `NAD` by default; `ZAR` gives the same numbers.

## Run it on your own computer

```bash
python tracker.py --demo                 # fake prices, tests everything without a key
SERPAPI_KEY=your_key python tracker.py   # real prices
```

Only the Python standard library is used (Python 3.9+), so there's nothing to install.
