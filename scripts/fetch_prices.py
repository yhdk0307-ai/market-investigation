"""Fetch public market prices and headlines (no API key) and write them only when they change.

Outputs (public data only, no personal data):
  data/<name>.csv   date,close   finished trading days (history, for symbols with csv=True)
  data/latest.json  one file for readers:
    {"prices":[{"name","value","time","source"}], "news":[{"title","time","source","symbols"}]}
To add a value or a news topic, add an entry to SYMBOLS. Do not add files.
"""
import csv, json, os, sys, urllib.parse, urllib.request
import xml.etree.ElementTree as ET_XML
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

# key: (display name, yahoo symbol, stooq symbol, keep csv history, google news query)
SYMBOLS = {
    "vt": ("VT", "VT", "vt.us", True, "Vanguard Total World Stock ETF VT"),
    "usdjpy": ("USD/JPY", "JPY=X", "usdjpy", True, "ドル円 為替"),
    "spx": ("S&P 500", "^GSPC", "^spx", False, "S&P 500 stocks"),
    "nikkei": ("日経平均", "^N225", "^nkx", False, "日経平均 株価"),
    # watch list: public tickers only (no amounts). A yahoo symbol may list alternatives with "|".
    "ant": ("ANT", "ANT", "anth.us", False, "Anthropic stock IPO"),
    "sanmarc": ("サンマルクHD", "3395.T", "3395.jp", False, "サンマルクホールディングス"),
    "nvda": ("NVDA", "NVDA", "nvda.us", False, "NVIDIA stock"),
    "mufg": ("三菱UFJ", "8306.T", "8306.jp", False, "三菱UFJフィナンシャル・グループ 株価"),
    "astroscale": ("アストロスケール", "186A.T", "186a.jp", False, "アストロスケール 株価"),
    "pltr": ("PLTR", "PLTR", "pltr.us", False, "Palantir stock"),
    "sbg": ("ソフトバンクG", "9984.T", "9984.jp", False, "ソフトバンクグループ 株価"),
    "kioxia": ("キオクシア", "285A.T", "285a.jp", False, "キオクシアホールディングス 株価"),
    "cbrs": ("Cerebras", "CBRS", "cbrs.us", False, "Cerebras stock CBRS"),
    "mhi": ("三菱重工", "7011.T", "7011.jp", False, "三菱重工業 株価"),
}
NEWS_MAX = 18
HIST = 22  # recent closes kept per symbol for the dashboard charts
ET = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (price-fetch; github-actions)"}
DATA = "data"


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode()


def from_yahoo(sym):
    last = None
    for one in sym.split("|"):
        try:
            return from_yahoo1(one)
        except Exception as e:
            last = e
    raise last


def from_yahoo1(sym):
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=1mo&interval=1d"))
    res = j["chart"]["result"][0]
    tz = ZoneInfo(res["meta"].get("exchangeTimezoneName", "America/New_York"))
    closes = res["indicators"]["quote"][0]["close"]
    bars = {}
    for t, c in zip(res["timestamp"], closes):
        if c is not None:
            bars[datetime.fromtimestamp(t, tz).date().isoformat()] = round(c, 4)
    m = res["meta"]
    latest = {"value": round(m["regularMarketPrice"], 4),
              "time": datetime.fromtimestamp(m["regularMarketTime"], timezone.utc).isoformat(),
              "source": "yahoo"}
    return bars, latest


def long_yahoo(sym):
    """5 years of weekly closes as 'YYYY-MM-DD:close;...' (one compact string per symbol)."""
    last = None
    for one in sym.split("|"):
        try:
            j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(one)}?range=5y&interval=1wk"))
            res = j["chart"]["result"][0]
            tz = ZoneInfo(res["meta"].get("exchangeTimezoneName", "America/New_York"))
            rows = []
            for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
                if c is not None:
                    rows.append(f"{datetime.fromtimestamp(t, tz).date().isoformat()}:{round(c, 2)}")
            if len(rows) > 10:
                return ";".join(rows)
        except Exception as e:
            last = e
    raise last or RuntimeError("no long history")


def long_is_fresh(prev):
    """Reuse the stored long history until it is 6 days old (weekly refresh keeps the 15-minute runs cheap)."""
    s = (prev or {}).get("long")
    if not s:
        return False
    try:
        newest = datetime.fromisoformat(s.rsplit(";", 1)[-1].split(":")[0]).date()
        return (datetime.now(timezone.utc).date() - newest).days < 6
    except Exception:
        return False


def from_stooq(sym):
    rows = list(csv.DictReader(get(f"https://stooq.com/q/d/l/?s={sym}&i=d").splitlines()))[-25:]
    bars = {r["Date"]: round(float(r["Close"]), 4) for r in rows if r.get("Close")}
    d = max(bars)
    return bars, {"value": bars[d], "time": d, "source": "stooq"}


def finished(bars):
    """Keep today's bar only after the US close (16:00 ET, +15 min margin)."""
    now = datetime.now(ET)
    today = now.date().isoformat()
    done = now.hour * 60 + now.minute >= 16 * 60 + 15
    return {d: c for d, c in bars.items() if d < today or (d == today and done)}


def rss_items(url):
    root = ET_XML.fromstring(get(url))
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        pub = it.findtext("pubDate")
        if not title or not pub:
            continue
        src = it.find("source")
        try:
            t = parsedate_to_datetime(pub).astimezone(timezone.utc).isoformat()
        except Exception:
            continue
        out.append((title, t, (src.text.strip() if src is not None and src.text else None)))
    return out


def news_for(ysym, query):
    try:
        items = rss_items("https://feeds.finance.yahoo.com/rss/2.0/headline?"
                          + urllib.parse.urlencode({"s": ysym, "region": "US", "lang": "en-US"}))
        if items:
            return [(t, tm, s or "yahoo") for t, tm, s in items]
    except Exception as e:
        print("warn: news yahoo", ysym, e, file=sys.stderr)
    ja = any(ord(c) > 0x3000 for c in query)
    params = {"q": query + " when:2d", "hl": "ja" if ja else "en-US", "gl": "JP" if ja else "US",
              "ceid": "JP:ja" if ja else "US:en"}
    items = rss_items("https://news.google.com/rss/search?" + urllib.parse.urlencode(params))
    return [(t, tm, s or "google news") for t, tm, s in items]


def write_if_changed(path, text):
    old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
    if old == text:
        return False
    open(path, "w", encoding="utf-8").write(text)
    return True


def main():
    os.makedirs(DATA, exist_ok=True)
    changed, errors = [], []
    old = {}
    if os.path.exists(f"{DATA}/latest.json"):
        try:
            old = json.load(open(f"{DATA}/latest.json", encoding="utf-8"))
        except Exception:
            old = {}
    old_prices = {p["name"]: p for p in old.get("prices", [])}
    prices, news = [], {}
    for key, (name, ysym, ssym, keep_csv, query) in SYMBOLS.items():
        latest = None
        try:
            bars, latest = from_yahoo(ysym)
        except Exception as e:  # fall back to stooq
            errors.append(f"{key} yahoo: {e}")
            try:
                bars, latest = from_stooq(ssym)
            except Exception as e2:
                errors.append(f"{key} stooq: {e2}")
        if latest:
            hist = [[d, bars[d]] for d in sorted(bars)][-HIST:]
            entry = {"name": name, **latest, "hist": hist}
            prev = old_prices.get(name)
            if long_is_fresh(prev):
                entry["long"] = prev["long"]
            else:
                try:
                    entry["long"] = long_yahoo(ysym)
                except Exception as e:
                    errors.append(f"{key} long: {e}")
                    if prev and prev.get("long"):
                        entry["long"] = prev["long"]
            prices.append(entry)
            if keep_csv:
                path = f"{DATA}/{key}.csv"
                rows = {}
                if os.path.exists(path):
                    rows = {r["date"]: r["close"] for r in csv.DictReader(open(path))}
                for d, c in finished(bars).items():
                    rows[d] = f"{c}"
                text = "date,close\n" + "".join(f"{d},{rows[d]}\n" for d in sorted(rows))
                if write_if_changed(path, text):
                    changed.append(path)
        elif name in old_prices:  # keep the last known value
            prices.append(old_prices[name])
        try:
            for title, t, src in news_for(ysym.split("|")[0], query):
                n = news.setdefault(title, {"title": title, "time": t, "source": src, "symbols": []})
                if name not in n["symbols"]:
                    n["symbols"].append(name)
        except Exception as e:
            errors.append(f"{key} news: {e}")
    per = NEWS_MAX // len(SYMBOLS)  # balance: the newest few for each symbol
    pick = {}
    for name in [v[0] for v in SYMBOLS.values()]:
        mine = sorted((n for n in news.values() if name in n["symbols"]), key=lambda n: n["time"], reverse=True)
        for n in mine[:per]:
            pick[n["title"]] = n
    items = sorted(pick.values(), key=lambda n: n["time"], reverse=True)
    if not items:
        items = old.get("news", [])
    out = {"prices": prices, "news": items}
    if write_if_changed(f"{DATA}/latest.json", json.dumps(out, ensure_ascii=False, indent=1) + "\n"):
        changed.append(f"{DATA}/latest.json")
    for key in SYMBOLS:  # retired per-symbol files: latest.json replaces them
        p = f"{DATA}/{key}_latest.json"
        if os.path.exists(p):
            os.remove(p)
            changed.append(p)
    print("changed:", changed)
    for e in errors:
        print("warn:", e, file=sys.stderr)
    if not prices:
        sys.exit(1)


if __name__ == "__main__":
    main()
