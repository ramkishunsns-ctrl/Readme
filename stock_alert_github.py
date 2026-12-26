"""Stock news alert bot: NSE filings + Google News -> Telegram. Python 3.8+, nothing to install."""
import json, os, re, time, html, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

# ---- FILL THESE ----
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()  # GitHub Secret
TELEGRAM_CHAT_ID = "6073534626"

# All F&O stocks are loaded from NSE at start and refreshed daily.
FO_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
INDEXES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SYMBOL"}
STOCKS = {}  # symbol -> company name
MIN_MOVE = 3.0  # alert only if the share is up or down this % today
MOVES = {}

KEYWORDS = ["bonus", "split", "buyback", "buy-back", "dividend", "merger", "demerger",
    "amalgamation", "acquisition", "acquire", "stake", "open offer", "offer for sale",
    "rights issue", "fund raising", "qip", "delisting", "results", "order win", "bags order",
    "default", "fraud", "raid", "sebi order", "penalty", "downgrade", "upgrade", "resign",
    "pledge", "block deal", "usfda", "insolvency"]

NSE = "https://nsearchives.nseindia.com/content/RSS/"
NSE_FEEDS = [NSE + f for f in ("Online_announcements.xml", "Corporate_action.xml",
                               "Board_Meetings.xml", "Financial_Results.xml")]
SEEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen.json")

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        root = ET.fromstring(r.read().strip())
    return [{k: (i.findtext(k) or "").strip() for k in ("title", "description", "link", "pubDate")}
            for i in root.iter("item")]

def has(word, text):
    return re.search(r"(?<!\w)" + re.escape(word.lower()) + r"(?!\w)", text) is not None

def parse_stocks(text):
    out = {}
    for line in text.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) < 3 or not cols[0] or not cols[1] or cols[1].upper() in INDEXES:
            continue
        name = re.sub(r"\s+(limited|ltd\.?)$", "", cols[0], flags=re.I)
        out[cols[1]] = name
    return out

def load_stocks():
    req = urllib.request.Request(FO_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        found = parse_stocks(r.read().decode("utf-8", "ignore"))
    if len(found) < 100:
        raise ValueError(f"only {len(found)} stocks read from NSE file")
    STOCKS.clear()
    STOCKS.update(found)

def match(item):
    raw = html.unescape(item["title"] + " " + item["description"])
    text = raw.lower()
    stock = next((n for sym, n in STOCKS.items()
                  if has(n, text) or re.search(r"(?<!\w)" + re.escape(sym) + r"(?!\w)", raw)), None)
    words = [k for k in KEYWORDS if has(k, text)]
    return (stock, words) if stock and words else None

def day_move(name):
    """Today's % change (Yahoo Finance). None = market data not from today. 'unknown' = lookup failed."""
    if name not in MOVES:
        sym = next(k for k, v in STOCKS.items() if v == name)
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}.NS?range=1d&interval=1d"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                m = json.load(r)["chart"]["result"][0]["meta"]
            ist = lambda t: datetime.fromtimestamp(t + 19800, timezone.utc).date()
            if ist(m["regularMarketTime"]) != ist(time.time()):
                MOVES[name] = None
            else:
                MOVES[name] = (m["regularMarketPrice"] / m["chartPreviousClose"] - 1) * 100
        except Exception as e:
            print("Price check failed:", sym, e)
            MOVES[name] = "unknown"
    return MOVES[name]

def recent(item, hours=72):
    try:
        d = parsedate_to_datetime(item["pubDate"])
        if d.tzinfo is None:
            return True
        return (datetime.now(timezone.utc) - d).total_seconds() < hours * 3600
    except Exception:
        return True  # unknown date format: keep it

def send(msg):
    print(msg, "\n")
    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        data = urllib.parse.urlencode({"chat_id": TELEGRAM_CHAT_ID, "text": msg}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", data, timeout=20)

def check(seen):
    feeds = list(NSE_FEEDS)
    names = list(STOCKS.values())
    for i in range(0, len(names), 10):  # 10 stocks per search
        q = urllib.parse.quote("(" + " OR ".join(f'"{n}"' for n in names[i:i + 10]) + ") share when:3d")
        feeds.append(f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en")
    for url in feeds:
        try:
            for item in fetch(url):
                key = item["link"] + item["title"]
                hit = match(item)
                if key in seen or not hit or not recent(item):
                    continue
                move = day_move(hit[0])
                if move is None or (move != "unknown" and abs(move) < MIN_MOVE):
                    continue  # not marked seen, so it is checked again next run
                label = "price check failed" if move == "unknown" else f"{move:+.1f}% today"
                send(f"ALERT: {hit[0]} {label} ({', '.join(hit[1])})\n{item['title']}\n{item['link']}")
                seen[key] = time.time()
                time.sleep(1)  # Telegram limits message speed
        except Exception as e:
            print("Feed or alert failed:", url.split("?")[0], e)

def main():
    if not TELEGRAM_TOKEN:
        raise SystemExit("TELEGRAM_TOKEN secret is missing")
    try:
        with open(SEEN_FILE) as f:
            seen = json.load(f)
    except Exception:
        seen = {}
    try:
        load_stocks()
    except Exception as e:
        send(f"Stock bot could not load the NSE stock list: {e}")
        raise
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send(f"Test OK: watching {len(STOCKS)} F&O stocks")
    check(seen)
    seen = {k: t for k, t in seen.items() if time.time() - t < 7 * 86400}
    with open(SEEN_FILE, "w") as f:
        json.dump(seen, f)

if __name__ == "__main__":
    main()
