import json, math, urllib.request
from datetime import datetime, timezone

SYMS = {
    "SPYM": {"t": "eq"},
    "SCHG": {"t": "eq"},
    "SCHD": {"t": "eq"},
    "SGOV": {"t": "bd"},
    "VUSB": {"t": "bd"},
}

def r2(n):
    return round(float(n), 2)

def calc_cagr(ts, adj, end_p, yrs):
    pts = [(t, v) for t, v in zip(ts, adj) if t and v and v > 0]
    if len(pts) < 2:
        return None
    last_t = pts[-1][0]
    target = last_t - yrs * 31557600
    if pts[0][0] > target + 1296000:
        return None
    _, hit_v = min(pts, key=lambda x: abs(x[0] - target))
    return r2((math.pow(end_p / hit_v, 1.0 / yrs) - 1) * 100)

def fetch_yahoo(sym, is_bond):
    rng = "2y" if is_bond else "15y"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval=1d&events=div"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    r = data["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    closes = [v for v in q.get("close", []) if isinstance(v, (int, float)) and v > 0]
    highs = [v for v in q.get("high", []) if isinstance(v, (int, float)) and v > 0][-252:]
    lows = [v for v in q.get("low", []) if isinstance(v, (int, float)) and v > 0][-252:]
    meta = r.get("meta", {})
    p = meta.get("regularMarketPrice") or meta.get("previousClose") or closes[-1]
    ma250 = sum(closes[-250:]) / len(closes[-250:])
    ts = r.get("timestamp", [])

    out = {
        "p": r2(p),
        "h": r2(max(highs)) if highs else r2(p),
        "l": r2(min(lows)) if lows else r2(p),
        "ma": r2(ma250),
    }

    if is_bond:
        divs = [
            e for e in r.get("events", {}).get("dividends", {}).values()
            if e.get("amount", 0) > 0 and e.get("date", 0) > 0
        ]
        divs.sort(key=lambda e: e["date"])
        ref_ts = ts[-1] if ts else int(datetime.now(timezone.utc).timestamp())
        ttm = sum(e["amount"] for e in divs if e["date"] >= ref_ts - 365 * 86400)
        if divs and ttm > 0:
            out["r30"] = r2(divs[-1]["amount"] * 12 / p * 100)
            out["rt"] = r2(ttm / p * 100)
    else:
        adj = r.get("indicators", {}).get("adjclose", [{}])[0].get("adjclose", closes)
        out["r"] = {str(y): calc_cagr(ts, adj, p, y) for y in (1, 3, 5, 10, 15)}

    return out

def main():
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    payload = {"updated": now, "tickers": {}}
    for sym, cfg in SYMS.items():
        payload["tickers"][sym] = fetch_yahoo(sym, cfg["t"] == "bd")
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

if __name__ == "__main__":
    main()
