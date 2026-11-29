"""Fetch public market prices (no API key) and write them only when they change.

Outputs (public prices only, no personal data):
  data/<name>.csv          date,close   finished trading days
  data/<name>_latest.json  {"price":..,"time":..,"source":..}  latest quote (15-min delayed)
"""
import csv, json, os, sys, time, urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

SYMBOLS = {"vt": ("VT", "vt.us"), "usdjpy": ("JPY=X", "usdjpy")}
ET = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (price-fetch; github-actions)"}
DATA = "data"


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode()


def from_yahoo(sym):
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=1d"))
    res = j["chart"]["result"][0]
    tz = ZoneInfo(res["meta"].get("exchangeTimezoneName", "America/New_York"))
    closes = res["indicators"]["quote"][0]["close"]
    bars = {}
    for t, c in zip(res["timestamp"], closes):
        if c is not None:
            bars[datetime.fromtimestamp(t, tz).date().isoformat()] = round(c, 4)
    m = res["meta"]
    latest = {"price": round(m["regularMarketPrice"], 4),
              "time": datetime.fromtimestamp(m["regularMarketTime"], timezone.utc).isoformat(),
              "source": "yahoo"}
    return bars, latest


def from_stooq(sym):
    rows = list(csv.DictReader(get(f"https://stooq.com/q/d/l/?s={sym}&i=d").splitlines()))[-25:]
    bars = {r["Date"]: round(float(r["Close"]), 4) for r in rows if r.get("Close")}
    d = max(bars)
    return bars, {"price": bars[d], "time": d, "source": "stooq"}


def finished(bars):
    """Keep today's bar only after the US close (16:00 ET, +15 min margin)."""
    now = datetime.now(ET)
    today = now.date().isoformat()
    done = now.hour * 60 + now.minute >= 16 * 60 + 15
    return {d: c for d, c in bars.items() if d < today or (d == today and done)}


def write_if_changed(path, text):
    old = open(path).read() if os.path.exists(path) else None
    if old == text:
        return False
    open(path, "w").write(text)
    return True


def main():
    os.makedirs(DATA, exist_ok=True)
    changed, errors = [], []
    for name, (ysym, ssym) in SYMBOLS.items():
        try:
            bars, latest = from_yahoo(ysym)
        except Exception as e:  # fall back to stooq
            errors.append(f"{name} yahoo: {e}")
            try:
                bars, latest = from_stooq(ssym)
            except Exception as e2:
                errors.append(f"{name} stooq: {e2}")
                continue
        path = f"{DATA}/{name}.csv"
        rows = {}
        if os.path.exists(path):
            rows = {r["date"]: r["close"] for r in csv.DictReader(open(path))}
        for d, c in finished(bars).items():
            rows[d] = f"{c}"
        text = "date,close\n" + "".join(f"{d},{rows[d]}\n" for d in sorted(rows))
        if write_if_changed(path, text):
            changed.append(path)
        lp = f"{DATA}/{name}_latest.json"
        if write_if_changed(lp, json.dumps(latest, ensure_ascii=False) + "\n"):
            changed.append(lp)
    print("changed:", changed)
    for e in errors:
        print("warn:", e, file=sys.stderr)
    if errors and not changed and len(errors) >= 2 * len(SYMBOLS):
        sys.exit(1)


if __name__ == "__main__":
    main()
