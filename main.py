import yfinance as yf
import pandas as pd
import numpy as np
import requests
import time
import sys
import warnings

warnings.filterwarnings("ignore")

# ===================== CONFIG =====================
DISCORD_WEBHOOK = "https://discord.com/api/webhooks/1470514225431576621/o-m28ZcIuYEx_DKuCNRPFWktH3vhgTfys0Sex9dOKhSeKH_ET8vG5__kZ9rC6Bk6cIJk"
SCAN_DELAY = 0.25
MAX_ALERTS = 5

# ===================== DISCORD =====================
def send_alert(msg):
    payload = {"content": msg[:1900]}
    try:
        r = requests.post(DISCORD_WEBHOOK, json=payload, timeout=6)
        if r.status_code in [200, 204]:
            print("✅ Discord sent")
        else:
            print("⚠ Discord failed:", r.status_code)
    except Exception as e:
        print("❌ Discord error:", e)

# ===================== DATA =====================
def get_data(symbol, period="6mo", interval="15m"):
    try:
        df = yf.download(symbol, period=period, interval=interval,
                         progress=False, auto_adjust=True, threads=False)
        if df is None or df.empty:
            return None
        df = df.reset_index()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] for c in df.columns.values]
        df.columns = [c.lower() for c in df.columns]
        return df.dropna()
    except:
        return None

# ===================== INDICATORS =====================
def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def atr(df, period=14):
    tr = pd.concat([
        df["high"] - df["low"],
        abs(df["high"] - df["close"].shift()),
        abs(df["low"] - df["close"].shift())
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()

def bollinger(df, period=20):
    ma = df["close"].rolling(period).mean()
    std = df["close"].rolling(period).std()
    df["bb_upper"] = ma + 2 * std
    df["bb_lower"] = ma - 2 * std
    return df

def add_features(df):
    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean()
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["rsi"] = rsi(df["close"])
    df["atr"] = atr(df)
    df = bollinger(df)
    return df.dropna()

# ===================== CANDLE =====================
def candle_pattern(df):
    c = df.iloc[-1]
    p = df.iloc[-2]
    body = abs(c["close"] - c["open"])
    rng = c["high"] - c["low"]

    if body < rng * 0.3 and (c["close"] - c["low"]) > rng * 0.6:
        return "Hammer"
    if body < rng * 0.3 and (c["high"] - c["close"]) > rng * 0.6:
        return "Shooting Star"
    if c["close"] > c["open"] and p["close"] < p["open"] and c["close"] > p["open"]:
        return "Bullish Engulfing"
    if c["close"] < c["open"] and p["close"] > p["open"] and c["close"] < p["open"]:
        return "Bearish Engulfing"
    return "None"

# ===================== TREND =====================
def trend_regime(df):
    last = df.iloc[-1]
    if last["ema9"] > last["ema21"] > last["ema50"]:
        return "Strong Bullish"
    if last["ema9"] < last["ema21"] < last["ema50"]:
        return "Strong Bearish"
    if last["close"] > last["ema50"]:
        return "Bullish"
    if last["close"] < last["ema50"]:
        return "Bearish"
    return "Sideways"

# ===================== SCORING =====================
def score_stock(df):
    last = df.iloc[-1]
    score = 0

    if last["ema9"] > last["ema21"] > last["ema50"]:
        score += 3
    elif last["ema9"] > last["ema21"]:
        score += 2

    if 55 <= last["rsi"] <= 65:
        score += 2
    elif 40 <= last["rsi"] < 55:
        score += 1
    elif last["rsi"] < 30:
        score += 3

    if last["close"] < last["bb_lower"]:
        score += 3
    elif last["close"] > last["bb_upper"]:
        score -= 3

    return score

# ===================== ENTRY ENGINE =====================
def trade_setup(df, mode):
    last = df.iloc[-1]
    atr_val = last["atr"]

    # --- BUY CONDITIONS ---
    buy_score = 0
    if last["ema9"] > last["ema21"]: buy_score += 2
    if last["rsi"] > 45 and last["rsi"] < 65: buy_score += 2
    if last["close"] > last["ema50"]: buy_score += 1

    # --- SELL CONDITIONS ---
    sell_score = 0
    if last["ema9"] < last["ema21"]: sell_score += 2
    if last["rsi"] > 70 or last["rsi"] < 35: sell_score += 2
    if last["close"] < last["ema50"]: sell_score += 1

    if buy_score > sell_score:
        side = "BUY"
        entry = round(last["close"], 2)
        stop = round(entry - atr_val, 2)
        target = round(entry + atr_val * 2.2, 2)
    elif sell_score > buy_score:
        side = "SELL"
        entry = round(last["close"], 2)
        stop = round(entry + atr_val, 2)
        target = round(entry - atr_val * 2.2, 2)
    else:
        return None, None, None, None  # no trade zone

    return side, entry, stop, target

# ===================== ANALYSIS =====================
def analyze_stock(symbol, mode, send_to_discord=True):
    raw = get_data(symbol, "15d", "15m")
    if raw is None or len(raw) < 80:
        return None

    df = add_features(raw)
    last = df.iloc[-1]

    signal, entry, stop, target = trade_setup(df, mode)
    if signal is None:
        return None

    trend = trend_regime(df)
    candle = candle_pattern(df)
    score = score_stock(df)

    strength = (
        "🔥 STRONG " + signal if score >= 7 else
        "✅ " + signal if score >= 5 else
        "⚠️ WEAK " + signal
    )

    result = {
        "symbol": symbol,
        "price": round(last["close"], 2),
        "trend": trend,
        "rsi": round(last["rsi"], 1),
        "candle": candle,
        "signal": signal,
        "strength": strength,
        "entry": entry,
        "stop": stop,
        "target": target,
        "score": score
    }

    if send_to_discord:
        msg = f"""📊 {symbol} ({mode})
Price: ₹{result['price']}
Trend: {trend}
RSI: {result['rsi']}
Candle: {candle}
Signal: {strength}

🎯 Entry: ₹{entry}
🛑 Stop Loss: ₹{stop}
🏁 Target: ₹{target}
Score: {score}/10
"""
        send_alert(msg.strip())

    return result


# ===================== NSE UNIVERSE =====================
def get_full_nse_universe():
    try:
        url = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"
        df = pd.read_csv(url)
        return [s + ".NS" for s in df["Symbol"].tolist()]
    except:
        return ["RELIANCE.NS","TCS.NS","INFY.NS","ICICIBANK.NS","HDFCBANK.NS",
                "SBIN.NS","ITC.NS","LT.NS","AXISBANK.NS","KOTAKBANK.NS"]

# ===================== SINGLE STOCK =====================
def single_stock_ui():
    stock = input("Enter stock symbol (e.g. TCS.NS): ").upper()

    print("\nSelect Trading Style")
    print("1️⃣ Intraday")
    print("2️⃣ Swing")
    print("3️⃣ Futures & Options")
    m = input("Choose (1/2/3): ").strip()
    MODE = "INTRADAY" if m == "1" else "SWING" if m == "2" else "FNO"

    r = analyze_stock(stock, MODE, send_to_discord=True)
    if not r:
        print("⚠ No strong setup.")
        return

    print("\n" + "="*60)
    print(f"📊 STOCK ANALYSIS — {stock}")
    print("="*60)
    print(f"Price: ₹{r['price']}")
    print(f"Trend: {r['trend']}")
    print(f"RSI: {r['rsi']}")
    print(f"Candle Pattern: {r['candle']}")
    print(f"Signal Strength: {r['strength']}")
    print(f"🎯 Entry: ₹{r['entry']}")
    print(f"🛑 Stop Loss: ₹{r['stop']}")
    print(f"🏁 Target: ₹{r['target']}")
    print(f"Score: {r['score']}/10")
    print("="*60)

# ===================== FULL MARKET SCANNER =====================
import random

def full_market_scanner():
    MODE = input("Enter mode (INTRADAY/SWING/FNO): ").upper()
    universe = get_full_nse_universe()
    random.shuffle(universe)

    print(f"\n🚀 Scanning {len(universe)} stocks...\n")

    results = []

    for stock in universe:
        r = analyze_stock(stock, MODE, send_to_discord=False)
        if r:
            results.append(r)

        if len(results) >= 60:
            break

    if not results:
        print("⚠ No valid setups found.")
        return

    # Rank by strength score
    ranked = sorted(results, key=lambda x: x["score"], reverse=True)
    top = ranked[:5]

    for r in top:
        msg = f"""📊 {r['symbol']} ({MODE})
Price: ₹{r['price']}
Trend: {r['trend']}
RSI: {r['rsi']}
Candle: {r['candle']}
Signal: {r['strength']}

🎯 Entry: ₹{r['entry']}
🛑 Stop Loss: ₹{r['stop']}
🏁 Target: ₹{r['target']}
Score: {r['score']}/10
"""
        send_alert(msg.strip())
        print(f"✅ {r['symbol']} → {r['strength']}")

    print("\n🎯 Market opportunities delivered.")


# ===================== MAIN =====================
if __name__ == "__main__":
    while True:
        print("\n================= 🤖 AI TRADING ASSISTANT =================")
        print("1️⃣ Analyze any stock")
        print("2️⃣ Manage portfolio (coming soon)")
        print("3️⃣ Start portfolio auto-monitor (coming soon)")
        print("4️⃣ Start full NSE market scanner")
        print("5️⃣ Exit")
        print("==========================================================")

        choice = input("Choose option: ").strip()

        if choice == "1":
            single_stock_ui()
        elif choice == "4":
            full_market_scanner()
        elif choice == "5":
            print("👋 Exiting")
            sys.exit()
        else:
            print("⚠ Feature coming soon.")
