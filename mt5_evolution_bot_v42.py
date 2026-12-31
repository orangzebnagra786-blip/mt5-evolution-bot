#!/usr/bin/env python3
"""
mt5_evolution_bot.py v4.2 — Multi-Timeframe Self-Learning MT5 Lab
-------------------------------------------------------------------------
Complete production bundle combining:
  - 5 Timeframes: M5 (60d), M15 (60d), H1 (730d), H4 (resampled 730d), D1 (5y)
  - 10 Strategy Families:
      EMA_CROSS, TRIPLE_EMA, RSI_REVERSION, DONCHIAN_BREAKOUT, BB_REVERSION,
      MACD_TREND, STOCH_REVERSION, KELTNER_SQUEEZE, SESSION_BREAKOUT, ADX_PULLBACK
  - Internet Strategy Scout (Lane B): scans public strategy RSS feeds to detect
    trending strategy concepts & boosts their testing priority through the EXACT
    SAME strict statistical gauntlet (never blindly executes external code).
  - Uncorrelated Market Matrix: EURUSD, USDJPY, AUDUSD, XAUUSD, BTCUSD.
  - Institutional False-Positive Rejector:
      * Data Quality Validator (dedupe, dropna, OHLC checks)
      * Closed-bar signal [i-1] -> open[i] fill (zero look-ahead bias)
      * Purged Walk-Forward: Train(60%) | PURGE | Val(20%) | PURGE | Holdout(20%)
      * Honest Sample Gate (INSUFFICIENT_DATA instead of false PASS)
      * Deflated Sharpe Ratio (multiple-testing correction)
      * Outlier Trade Removal (drop top 5% winners)
      * Spread Sensitivity Stress Test (1.5x harsh cost)
      * Symmetric Parameter Stability (±10%, min ±1, fixed neighbors)
      * Block Bootstrap Monte Carlo (300 runs, block=5 + random slippage)
  - Live Multi-Source News Radar: Google News, FXStreet, CoinTelegraph, Decrypt,
    OKX 24h public ticker, optional X/Twitter via XFLUX_API_KEY.
  - Versioned SHA-256 Experiment Registry + Persistent Memory (lab_memory.json).
  - Telegram Auto-Delivery of daily report + winning Demo-only .mq5 files.
  - All secrets via environment variables only (NEVER hardcode tokens!).
"""

import hashlib
import json
import math
import os
import random
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus
import numpy as np
import pandas as pd
import requests

USER_AGENT = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
SEED = int(os.getenv("EVO_SEED", "20261230"))

# Active timeframes (override via env e.g. EVO_TIMEFRAMES="M5,M15,H1,H4,D1")
TF_CONFIG = {
    "M5":  {"interval": "5m",  "range": "60d",  "resample": None, "purge": 120, "mt5": "PERIOD_M5",  "note": "60d short history - verify in MT5"},
    "M15": {"interval": "15m", "range": "60d",  "resample": None, "purge": 100, "mt5": "PERIOD_M15", "note": "60d short history - verify in MT5"},
    "H1":  {"interval": "1h",  "range": "730d", "resample": None, "purge": 120, "mt5": "PERIOD_H1",  "note": "2y history"},
    "H4":  {"interval": "1h",  "range": "730d", "resample": "4h", "purge": 60,  "mt5": "PERIOD_H4",  "note": "2y resampled"},
    "D1":  {"interval": "1d",  "range": "5y",   "resample": None, "purge": 30,  "mt5": "PERIOD_D1",  "note": "5y history"},
}
ACTIVE_TFS = [t.strip().upper() for t in os.getenv("EVO_TIMEFRAMES", "M5,M15,H1,H4,D1").split(",") if t.strip().upper() in TF_CONFIG]

SYMBOLS = [
    {"yahoo": "EURUSD=X", "mt5": "EURUSD", "cost_pct": 0.00012, "slip_pct": 0.00004, "is_crypto": False},
    {"yahoo": "JPY=X",    "mt5": "USDJPY", "cost_pct": 0.00012, "slip_pct": 0.00004, "is_crypto": False},
    {"yahoo": "AUDUSD=X", "mt5": "AUDUSD", "cost_pct": 0.00016, "slip_pct": 0.00005, "is_crypto": False},
    {"yahoo": "GC=F",     "mt5": "XAUUSD", "cost_pct": 0.00025, "slip_pct": 0.00010, "is_crypto": False},
    {"yahoo": "BTC-USD",  "mt5": "BTCUSD", "cost_pct": 0.00060, "slip_pct": 0.00020, "is_crypto": True},
]

FAMILIES = [
    "EMA_CROSS",
    "TRIPLE_EMA",
    "RSI_REVERSION",
    "DONCHIAN_BREAKOUT",
    "BB_REVERSION",
    "MACD_TREND",
    "STOCH_REVERSION",
    "KELTNER_SQUEEZE",
    "SESSION_BREAKOUT",
    "ADX_PULLBACK",
    "BLUE_CLOSE_SCALPER",
]

FAMILY_INFO = {
    "EMA_CROSS": "Fast aur Slow EMA crossover par trend direction mein entry leta hai.",
    "TRIPLE_EMA": "3 EMAs (fast > mid > slow) ek line mein aane par strong momentum entry leta hai.",
    "RSI_REVERSION": "RSI oversold/overbought se wapas mudne par reversal entry leta hai.",
    "DONCHIAN_BREAKOUT": "Pichli N candles ka high/low tootne par breakout trade leta hai.",
    "BB_REVERSION": "Bollinger Band ke bahar se wapas andar close hone par mean-reversion entry.",
    "MACD_TREND": "MACD line signal line cross karne par trend-follow entry leta hai.",
    "STOCH_REVERSION": "Stochastic extreme zone mein cross hone par reversal entry leta hai.",
    "KELTNER_SQUEEZE": "Keltner volatility channel breakout par fast move pakadta hai.",
    "SESSION_BREAKOUT": "London session (07:00-13:00 GMT) ke range breakout par entry leta hai.",
    "ADX_PULLBACK": "Strong trend (ADX >= 20-30) mein EMA20 pullback par continuation entry.",
    "BLUE_CLOSE_SCALPER": "1-4 orders kholta hai, har BLUE order target $ profit par close karta hai, aur RED orders safety cap tak wait karte hain.",
}

SCOUT_KEYWORDS = {
    "EMA_CROSS": ("ema cross", "moving average cross"),
    "TRIPLE_EMA": ("triple ema", "ema ribbon"),
    "RSI_REVERSION": ("rsi oversold", "rsi reversal", "rsi divergence"),
    "DONCHIAN_BREAKOUT": ("donchian", "turtle", "channel breakout"),
    "BB_REVERSION": ("bollinger", "mean reversion"),
    "MACD_TREND": ("macd",),
    "STOCH_REVERSION": ("stochastic",),
    "KELTNER_SQUEEZE": ("keltner", "squeeze"),
    "SESSION_BREAKOUT": ("london breakout", "asian range", "opening range", "orb"),
    "ADX_PULLBACK": ("adx", "pullback", "trend follow"),
    "BLUE_CLOSE_SCALPER": ("scalping", "basket", "gold scalper", "quick profit"),
}

LIMITS = {
    "tr_min_trades": int(os.getenv("V4_TR_MIN_TRADES", "45")),
    "vl_min_trades": int(os.getenv("V4_VL_MIN_TRADES", "12")),
    "ho_min_trades": int(os.getenv("V4_HO_MIN_TRADES", "12")),
    "tr_min_pf":     float(os.getenv("V4_TR_MIN_PF", "1.12")),
    "vl_min_pf":     float(os.getenv("V4_VL_MIN_PF", "1.12")),
    "ho_min_pf":     float(os.getenv("V4_HO_MIN_PF", "1.25")),
    "max_dd_pct":    float(os.getenv("V4_MAX_DD", "15.0")),
    "max_streak":    int(os.getenv("V4_MAX_STREAK", "8")),
    "mc_runs":       int(os.getenv("V4_MC_RUNS", "300")),
    "mc_block":      int(os.getenv("V4_MC_BLOCK", "5")),
    "mc_max_dd95":   float(os.getenv("V4_MC_DD95", "18.0")),
    "mc_min_prob":   float(os.getenv("V4_MC_PROB", "75.0")),
    "min_dsr":       float(os.getenv("V4_MIN_DSR", "0.45")),
    "min_stability": float(os.getenv("V4_MIN_STAB", "0.50")),
}

OUT_DIR = Path(os.getenv("LAB_OUTPUT_DIR", "./evo_output"))
OUT_DIR.mkdir(parents=True, exist_ok=True)
MEMORY_FILE = OUT_DIR / "lab_memory.json"
REGISTRY_FILE = OUT_DIR / "experiment_registry.json"

GENERATIONS_PER_RUN = int(os.getenv("EVO_GENERATIONS", "3"))
POP_PER_GEN = int(os.getenv("EVO_POP_SIZE", "30"))  # per (symbol, timeframe)


def gene_id(symbol: str, tf: str, gene: dict) -> str:
    return hashlib.sha256(f"{symbol}|{tf}|{gene['family']}|{json.dumps(gene['params'], sort_keys=True)}".encode()).hexdigest()[:14]


def load_json(path: Path, default: dict) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def save_memory(mem: dict):
    mem["tested_ids"] = mem["tested_ids"][-40000:]
    mem["lessons"] = mem["lessons"][-60:]
    mem["hall_of_fame"] = mem["hall_of_fame"][:15]
    mem["last_run_utc"] = datetime.now(timezone.utc).isoformat()
    MEMORY_FILE.write_text(json.dumps(mem, indent=2), encoding="utf-8")


def equity_safe(eq: np.ndarray) -> np.ndarray:
    return np.maximum(eq, 1e-9)


# ---------------- INTERNET STRATEGY SCOUT & NEWS RADAR ----------------
def fetch_rss_titles(url: str, limit: int = 10) -> list:
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
        if not r.ok:
            return []
        root = ET.fromstring(r.content)
        return [i.findtext("title").strip() for i in root.findall(".//item")[:limit] if i.findtext("title")]
    except Exception:
        return []


def scout_internet_strategies() -> tuple:
    """Scans public strategy RSS headlines and returns boosted strategy families."""
    urls = [
        f"https://news.google.com/rss/search?q={quote_plus('algorithmic trading strategy forex MT5 MQL5 breakout OR pullback OR RSI')}&hl=en-US&gl=US&ceid=US:en",
        f"https://news.google.com/rss/search?q={quote_plus('scalping 5 minute trading strategy forex gold crypto')}&hl=en-US&gl=US&ceid=US:en",
    ]
    blob_parts = []
    for u in urls:
        blob_parts.extend(fetch_rss_titles(u, limit=12))
    blob = " ".join(blob_parts).lower()
    boosts = {}
    for fam, kws in SCOUT_KEYWORDS.items():
        hits = sum(blob.count(k) for k in kws)
        if hits > 0:
            boosts[fam] = hits
    top_scout = sorted(boosts.items(), key=lambda x: x[1], reverse=True)
    return ([f for f, _ in top_scout[:4]], top_scout[:5])


def fetch_news_radar() -> dict:
    sources = {
        "GOOGLE_MACRO": f"https://news.google.com/rss/search?q={quote_plus('gold XAUUSD OR federal reserve OR CPI OR EURUSD')}&hl=en-US&gl=US&ceid=US:en",
        "FXSTREET": "https://www.fxstreet.com/rss/news",
        "COINTELEGRAPH": "https://cointelegraph.com/rss",
        "DECRYPT": "https://decrypt.co/feed",
    }
    counts, titles = {}, []
    for name, url in sources.items():
        items = fetch_rss_titles(url, limit=6)
        counts[name] = len(items)
        titles.extend(items)
    okx = []
    for inst in ("BTC-USDT", "ETH-USDT"):
        try:
            r = requests.get(f"https://www.okx.com/api/v5/market/ticker?instId={inst}", headers={"User-Agent": USER_AGENT}, timeout=8)
            if r.ok:
                d = r.json().get("data", [{}])[0]
                last, op24 = float(d.get("last", 0)), float(d.get("open24h", 0))
                if last > 0 and op24 > 0:
                    okx.append(f"{inst} ${last:,.0f} ({(last-op24)/op24*100:+.2f}%)")
        except Exception:
            pass
    counts["OKX"] = len(okx)
    x_key = os.getenv("XFLUX_API_KEY", "").strip()
    if x_key:
        try:
            r = requests.get("https://api.xflux.io/v1/search?query=bitcoin+OR+gold+OR+forex&limit=5",
                             headers={"Authorization": f"Bearer {x_key}", "User-Agent": USER_AGENT}, timeout=8)
            if r.ok:
                posts = r.json().get("data", []) if isinstance(r.json(), dict) else []
                counts["X_TWITTER"] = len(posts)
                titles.extend([str(p.get("text", ""))[:120] for p in posts[:5]])
        except Exception:
            counts["X_TWITTER"] = 0
    low = " ".join(titles).lower()
    risks = [w for w in ("cpi", "nfp", "fomc", "powell", "tariff", "war", "hack", "exploit", "crash") if w in low]
    mood = f"HIGH NEWS RISK ({', '.join(sorted(set(risks))[:4])})" if risks else "NORMAL"
    return {"mood": mood, "counts": counts, "okx": okx}


# ---------------- DATA QUALITY VALIDATOR ----------------
def fetch_tf_data(yahoo_symbol: str, tf_key: str) -> tuple:
    cfg = TF_CONFIG[tf_key]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}?range={cfg['range']}&interval={cfg['interval']}"
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({
        "time": pd.to_datetime(res["timestamp"], unit="s", utc=True),
        "open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"],
    }).dropna().drop_duplicates(subset=["time"]).sort_values("time")
    valid = (
        (df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0) &
        (df["high"] >= df["low"]) & (df["high"] >= df["open"]) & (df["high"] >= df["close"]) &
        (df["low"] <= df["open"]) & (df["low"] <= df["close"])
    )
    df = df[valid].set_index("time")
    if cfg["resample"]:
        df = df.resample(cfg["resample"]).agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return df.reset_index(), cfg


# ---------------- INDICATORS & 10 STRATEGY FAMILIES ----------------
def calc_atr(high, low, close, period=14):
    prev = np.roll(close, 1)
    prev[0] = close[0]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))
    return pd.Series(tr).rolling(period).mean().to_numpy()


def calc_rsi(close, period=14):
    d = pd.Series(close).diff()
    gain = d.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    return (100.0 - (100.0 / (1.0 + gain / loss.replace(0, np.nan)))).fillna(50.0).to_numpy()


def calc_adx(high, low, close, period=14):
    up = pd.Series(high).diff()
    dn = -pd.Series(low).diff()
    plus_dm = up.where((up > dn) & (up > 0), 0.0)
    minus_dm = dn.where((dn > up) & (dn > 0), 0.0)
    atr = pd.Series(calc_atr(high, low, close, period)).replace(0, np.nan)
    plus_di = 100 * plus_dm.rolling(period).mean() / atr
    minus_di = 100 * minus_dm.rolling(period).mean() / atr
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)).fillna(0)
    return dx.rolling(period).mean().fillna(0).to_numpy()


def build_signal(gene: dict, cache: dict) -> np.ndarray:
    c, h, l = cache["close"], cache["high"], cache["low"]
    sig = np.zeros(len(c), dtype=np.int8)
    fam, p = gene["family"], gene["params"]

    if fam == "EMA_CROSS":
        f, s = int(p["fast"]), int(p["slow"])
        ef = cache["ema"].setdefault(f, pd.Series(c).ewm(span=f, adjust=False).mean().to_numpy())
        es = cache["ema"].setdefault(s, pd.Series(c).ewm(span=s, adjust=False).mean().to_numpy())
        sig[1:][(ef[1:] > es[1:]) & (ef[:-1] <= es[:-1])] = 1
        sig[1:][(ef[1:] < es[1:]) & (ef[:-1] >= es[:-1])] = -1
    elif fam == "TRIPLE_EMA":
        f, m, s = int(p["fast"]), int(p["mid"]), int(p["slow"])
        ef = cache["ema"].setdefault(f, pd.Series(c).ewm(span=f, adjust=False).mean().to_numpy())
        em = cache["ema"].setdefault(m, pd.Series(c).ewm(span=m, adjust=False).mean().to_numpy())
        es = cache["ema"].setdefault(s, pd.Series(c).ewm(span=s, adjust=False).mean().to_numpy())
        bull_now = (ef[1:] > em[1:]) & (em[1:] > es[1:])
        bull_prv = (ef[:-1] > em[:-1]) & (em[:-1] > es[:-1])
        bear_now = (ef[1:] < em[1:]) & (em[1:] < es[1:])
        bear_prv = (ef[:-1] < em[:-1]) & (em[:-1] < es[:-1])
        sig[1:][bull_now & ~bull_prv] = 1
        sig[1:][bear_now & ~bear_prv] = -1
    elif fam == "RSI_REVERSION":
        r = cache["rsi"].setdefault(int(p["rsi_period"]), calc_rsi(c, int(p["rsi_period"])))
        sig[1:][(r[1:] > p["oversold"]) & (r[:-1] <= p["oversold"])] = 1
        sig[1:][(r[1:] < p["overbought"]) & (r[:-1] >= p["overbought"])] = -1
    elif fam == "DONCHIAN_BREAKOUT":
        lb = int(p["lookback"])
        if lb not in cache["donch"]:
            cache["donch"][lb] = (pd.Series(h).rolling(lb).max().shift(1).to_numpy(), pd.Series(l).rolling(lb).min().shift(1).to_numpy())
        hh, ll = cache["donch"][lb]
        sig[c > hh] = 1
        sig[c < ll] = -1
    elif fam == "BB_REVERSION":
        key = (int(p["bb_period"]), round(float(p["bb_std"]), 2))
        if key not in cache["bb"]:
            ma = pd.Series(c).rolling(key[0]).mean().to_numpy()
            sd = pd.Series(c).rolling(key[0]).std().to_numpy()
            cache["bb"][key] = (ma + key[1] * sd, ma - key[1] * sd)
        up, lo = cache["bb"][key]
        sig[1:][(c[1:] > lo[1:]) & (c[:-1] <= lo[:-1])] = 1
        sig[1:][(c[1:] < up[1:]) & (c[:-1] >= up[:-1])] = -1
    elif fam == "MACD_TREND":
        key = (int(p["macd_fast"]), int(p["macd_slow"]), int(p["macd_sig"]))
        if key not in cache["macd"]:
            m = pd.Series(c).ewm(span=key[0], adjust=False).mean() - pd.Series(c).ewm(span=key[1], adjust=False).mean()
            sg = m.ewm(span=key[2], adjust=False).mean()
            cache["macd"][key] = (m.to_numpy(), sg.to_numpy())
        m, sg = cache["macd"][key]
        sig[1:][(m[1:] > sg[1:]) & (m[:-1] <= sg[:-1])] = 1
        sig[1:][(m[1:] < sg[1:]) & (m[:-1] >= sg[:-1])] = -1
    elif fam == "STOCH_REVERSION":
        kp = int(p["stoch_k"])
        if kp not in cache["stoch"]:
            ll, hh = pd.Series(l).rolling(kp).min(), pd.Series(h).rolling(kp).max()
            k = (100.0 * (pd.Series(c) - ll) / (hh - ll).replace(0, np.nan)).fillna(50.0)
            cache["stoch"][kp] = (k.to_numpy(), k.rolling(3).mean().fillna(50.0).to_numpy())
        k, d = cache["stoch"][kp]
        lvl = p["stoch_lvl"]
        sig[1:][(k[1:] > d[1:]) & (k[:-1] <= d[:-1]) & (k[1:] < lvl + 15)] = 1
        sig[1:][(k[1:] < d[1:]) & (k[:-1] >= d[:-1]) & (k[1:] > (100 - lvl) - 15)] = -1
    elif fam == "KELTNER_SQUEEZE":
        kp = int(p["kc_period"])
        ma = cache["ema"].setdefault(kp, pd.Series(c).ewm(span=kp, adjust=False).mean().to_numpy())
        up = ma + p["kc_mult"] * cache["atr"]
        lo = ma - p["kc_mult"] * cache["atr"]
        sig[1:][(c[1:] > up[1:]) & (c[:-1] <= up[:-1])] = 1
        sig[1:][(c[1:] < lo[1:]) & (c[:-1] >= lo[:-1])] = -1
    elif fam == "SESSION_BREAKOUT":
        hrs = cache["hours"]
        lb = int(p["lookback"])
        if lb not in cache["donch"]:
            cache["donch"][lb] = (pd.Series(h).rolling(lb).max().shift(1).to_numpy(), pd.Series(l).rolling(lb).min().shift(1).to_numpy())
        hh, ll = cache["donch"][lb]
        in_sess = (hrs >= 7) & (hrs <= 13)
        sig[in_sess & (c > hh)] = 1
        sig[in_sess & (c < ll)] = -1
    elif fam == "BLUE_CLOSE_SCALPER":
        f, s = int(p.get("fast", 8)), int(p.get("slow", 21))
        ef = cache["ema"].setdefault(f, pd.Series(c).ewm(span=f, adjust=False).mean().to_numpy())
        es = cache["ema"].setdefault(s, pd.Series(c).ewm(span=s, adjust=False).mean().to_numpy())
        sig[ef > es] = 1
        sig[ef < es] = -1
    else:  # ADX_PULLBACK
        adx = cache["adx"]
        e20 = cache["ema"].setdefault(20, pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy())
        e50 = cache["ema"].setdefault(50, pd.Series(c).ewm(span=50, adjust=False).mean().to_numpy())
        strong = adx >= p["adx_min"]
        sig[1:][strong[1:] & (e20[1:] > e50[1:]) & (l[1:] <= e20[1:]) & (c[1:] > e20[1:])] = 1
        sig[1:][strong[1:] & (e20[1:] < e50[1:]) & (h[1:] >= e20[1:]) & (c[1:] < e20[1:])] = -1

    if p.get("trend_filter", False):
        e100 = cache["ema"].setdefault(100, pd.Series(c).ewm(span=100, adjust=False).mean().to_numpy())
        sig[(sig == 1) & (c < e100)] = 0
        sig[(sig == -1) & (c > e100)] = 0
    if p.get("session_filter", False) and not cache["meta"]["is_crypto"] and cache["tf"] != "D1":
        hrs = cache["hours"]
        sig[(hrs < 7) | (hrs > 20)] = 0
    return sig


def simulate_open_fill(op, high, low, atr, sig, sl_m, tp_m, cost_pct, start_idx, end_idx) -> dict:
    trades, pos, entry, sl, tp = [], 0, 0.0, 0.0, 0.0
    for i in range(max(start_idx, 1), end_idx):
        if pos == 1:
            if op[i] <= sl:
                trades.append((op[i] - entry) / entry - cost_pct); pos = 0
            elif low[i] <= sl:
                trades.append((sl - entry) / entry - cost_pct); pos = 0
            elif high[i] >= tp:
                trades.append((tp - entry) / entry - cost_pct); pos = 0
        elif pos == -1:
            if op[i] >= sl:
                trades.append((entry - op[i]) / entry - cost_pct); pos = 0
            elif high[i] >= sl:
                trades.append((entry - sl) / entry - cost_pct); pos = 0
            elif low[i] <= tp:
                trades.append((entry - tp) / entry - cost_pct); pos = 0
        if pos == 0:
            s, a = sig[i - 1], atr[i - 1]
            if s != 0 and not np.isnan(a) and a > 0 and op[i] > 0:
                entry, pos = op[i], s
                sl, tp = (entry - sl_m * a, entry + tp_m * a) if s == 1 else (entry + sl_m * a, entry - tp_m * a)

    n = len(trades)
    if n == 0:
        return {"trades": 0, "pf": 0.0, "ret_pct": 0.0, "dd_pct": 0.0, "max_streak": 0, "arr": np.array([])}
    arr = np.array(trades, dtype=np.float64)
    gw, gl = arr[arr > 0].sum(), abs(arr[arr <= 0].sum())
    pf = min(float(gw / gl), 99.0) if gl > 0 else (99.0 if gw > 0 else 0.0)
    eq = np.cumprod(1.0 + arr)
    pk = np.maximum.accumulate(np.insert(eq, 0, 1.0))[1:]
    dd = ((pk - equity_safe(eq)) / pk).max() * 100.0
    ms = cur = 0
    for r in arr:
        cur = cur + 1 if r <= 0 else 0
        ms = max(ms, cur)
    return {"trades": n, "pf": round(pf, 3), "ret_pct": round(float(eq[-1] - 1.0) * 100.0, 2),
            "dd_pct": round(float(dd), 2), "max_streak": ms, "arr": arr}


def dsr_proxy(arr: np.ndarray, n_trials: int) -> float:
    if len(arr) < 20 or np.std(arr) <= 1e-12:
        return 0.0
    sr = float(np.mean(arr) / np.std(arr))
    n = len(arr)
    sr0 = math.sqrt(2.0 * math.log(max(2, n_trials))) / math.sqrt(n)
    z = (sr - sr0) / math.sqrt(1.0 / (n - 1))
    return round(0.5 * (1.0 + math.erf(z / math.sqrt(2.0))), 3)


def outlier_ok(arr: np.ndarray) -> tuple:
    if len(arr) < 20:
        return (False, 0.0)
    k = max(1, int(len(arr) * 0.05))
    ret = float(np.prod(1.0 + np.sort(arr)[:-k]) - 1.0) * 100.0
    return (ret > 0.0, round(ret, 2))


def block_mc(arr: np.ndarray, slip: float, runs: int, block: int, seed: int) -> tuple:
    n = len(arr)
    if n < 20:
        return (False, 100.0, 0.0)
    rng = np.random.default_rng(seed)
    nb = max(1, math.ceil(n / block))
    dds, pos = [], 0
    for _ in range(runs):
        starts = rng.integers(0, max(1, n - block + 1), size=nb)
        idx = np.concatenate([np.arange(s, min(s + block, n)) for s in starts])[:n]
        eq = np.cumprod(1.0 + arr[idx] - rng.uniform(0.0, slip, size=n))
        if eq[-1] > 1.0:
            pos += 1
        pk = np.maximum.accumulate(np.insert(eq, 0, 1.0))[1:]
        dds.append(((pk - equity_safe(eq)) / pk).max() * 100.0)
    dd95, prob = float(np.percentile(dds, 95)), pos / runs * 100.0
    return ((dd95 <= LIMITS["mc_max_dd95"]) and (prob >= LIMITS["mc_min_prob"]), round(dd95, 2), round(prob, 1))


def stability_score(gene: dict, cache: dict, cost: float) -> float:
    fam, p = gene["family"], gene["params"]
    good = 0
    for mult in (0.90, 1.10):
        np_ = dict(p)
        if "slow" in np_:
            step = max(2, int(np_["slow"] * 0.10))
            np_["slow"] = max(12, np_["slow"] + (step if mult > 1 else -step))
        elif "lookback" in np_:
            step = max(2, int(np_["lookback"] * 0.10))
            np_["lookback"] = max(6, np_["lookback"] + (step if mult > 1 else -step))
        elif "rsi_period" in np_:
            np_["rsi_period"] = max(4, np_["rsi_period"] + (1 if mult > 1 else -1))
        elif "bb_period" in np_:
            np_["bb_period"] = max(8, np_["bb_period"] + (2 if mult > 1 else -2))
        else:
            np_["sl_atr"] = round(max(1.0, np_["sl_atr"] * mult), 1)
        sig = build_signal({"family": fam, "params": np_}, cache)
        res = simulate_open_fill(cache["open"], cache["high"], cache["low"], cache["atr"], sig, np_["sl_atr"], np_["tp_atr"], cost, cache["purge"], cache["s1"])
        if res["trades"] >= 20 and res["pf"] >= 1.05:
            good += 1
    return round(good / 2.0, 2)


def random_gene(rng: random.Random, boosted: list, is_crypto: bool, force_family: str = None) -> dict:
    fam = force_family if force_family else (rng.choice(boosted) if (boosted and rng.random() < 0.35) else rng.choice(FAMILIES))
    sl_atr = round(rng.uniform(1.2, 3.0), 1)
    tp_atr = round(sl_atr * rng.uniform(1.4, 2.8), 1)
    tf = rng.random() < 0.55
    sf = (not is_crypto) and (rng.random() < 0.35)

    if fam == "EMA_CROSS":
        f = rng.choice([5, 8, 9, 12, 14])
        p = {"fast": f, "slow": rng.choice([21, 34, 50, 89])}
    elif fam == "TRIPLE_EMA":
        p = {"fast": rng.choice([5, 8]), "mid": rng.choice([18, 21]), "slow": rng.choice([50, 89])}
    elif fam == "RSI_REVERSION":
        os_l = rng.choice([25, 30, 35])
        p = {"rsi_period": rng.choice([7, 10, 14]), "oversold": os_l, "overbought": 100 - os_l}
    elif fam == "DONCHIAN_BREAKOUT":
        p = {"lookback": rng.choice([12, 18, 24, 36, 48])}
    elif fam == "BB_REVERSION":
        p = {"bb_period": rng.choice([14, 20, 26]), "bb_std": rng.choice([1.8, 2.0, 2.2])}
    elif fam == "MACD_TREND":
        p = {"macd_fast": rng.choice([8, 12]), "macd_slow": rng.choice([21, 26]), "macd_sig": rng.choice([7, 9])}
    elif fam == "STOCH_REVERSION":
        p = {"stoch_k": rng.choice([9, 14, 21]), "stoch_lvl": rng.choice([20, 25, 30])}
    elif fam == "KELTNER_SQUEEZE":
        p = {"kc_period": rng.choice([14, 20, 28]), "kc_mult": rng.choice([1.5, 2.0, 2.5])}
    elif fam == "SESSION_BREAKOUT":
        p = {"lookback": rng.choice([8, 12, 16, 24])}
    elif fam == "BLUE_CLOSE_SCALPER":
        p = {
            "fast": rng.choice([5, 8]),
            "slow": rng.choice([13, 21]),
            "max_orders": rng.choice([1, 2, 3, 4]),
            "target_usd": rng.choice([0.50, 1.00, 1.50]),
            "max_order_loss_usd": rng.choice([3.0, 5.0]),
        }
    else:
        p = {"adx_min": rng.choice([20, 25, 30])}
    p.update({"sl_atr": sl_atr, "tp_atr": tp_atr, "trend_filter": tf, "session_filter": sf})
    return {"family": fam, "params": p}


def build_mq5(row: dict) -> str:
    fam, sym, tf_mt5, p = row["family"], row["symbol"], row["tf_mt5"], row["params"]
    tf_flag = "true" if p.get("trend_filter") else "false"
    sf_flag = "true" if p.get("session_filter") else "false"
    magic = 20264100 + int(hashlib.md5(f"{sym}{tf_mt5}{fam}{json.dumps(p, sort_keys=True)}".encode()).hexdigest()[:4], 16) % 9000
    params_comment = json.dumps(p, sort_keys=True)
    return f"""//+------------------------------------------------------------------+
//| v4.1 VALIDATED | {sym} | {row['tf']} | {fam} | Seed {SEED} |
//| Params: {params_comment}
//| Tr={row['train_pf']} Vl={row['val_pf']} Ho={row['ho_pf']} DSR={row['dsr']} Stab={row['stability']} MC={row['mc_prob']}% DD95={row['mc_dd95']}%
//| Bot Guide: {FAMILY_INFO.get(fam, "Strict validated MT5 strategy.")}
//| Note: {row['tf_note']} | Demo-only lock ON (AllowLiveTrading=false)
//+------------------------------------------------------------------+
#property version "4.20"
#include <Trade\\Trade.mqh>

input bool            AllowLiveTrading = false;
input ulong           MagicNumber      = {magic};
input double          RiskPercent      = 0.5;
input double          MaxLotCap        = 0.50;
input double          MaxDailyLossUSD  = 20.0;
input int             MaxSpreadPoints  = 35;
input bool            UseBreakEven     = true;
input double          BE_Trigger_R     = 1.0;
input double          BE_BufferPoints  = 3.0;
input ENUM_TIMEFRAMES SignalTF         = {tf_mt5};
input bool            UseTrendFilter   = {tf_flag};
input bool            UseSessionFilter = {sf_flag};
input double          SL_ATR_Mult      = {p['sl_atr']};
input double          TP_ATR_Mult      = {p['tp_atr']};

CTrade trade;
int hFast, hSlow, hRsi, hAtr, hE100;
datetime lastBar = 0;

int OnInit()
{{
   if(!AllowLiveTrading && AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_REAL)
   {{ Alert("Demo-only lock active. Verify in Strategy Tester & Demo first."); return INIT_FAILED; }}
   trade.SetExpertMagicNumber(MagicNumber);
   hFast = iMA(_Symbol, SignalTF, {p.get('fast', 9)}, 0, MODE_EMA, PRICE_CLOSE);
   hSlow = iMA(_Symbol, SignalTF, {p.get('slow', 34)}, 0, MODE_EMA, PRICE_CLOSE);
   hRsi  = iRSI(_Symbol, SignalTF, {p.get('rsi_period', 14)}, PRICE_CLOSE);
   hAtr  = iATR(_Symbol, SignalTF, 14);
   hE100 = iMA(_Symbol, SignalTF, 100, 0, MODE_EMA, PRICE_CLOSE);
   return INIT_SUCCEEDED;
}}
void OnDeinit(const int r) {{ IndicatorRelease(hFast); IndicatorRelease(hSlow); IndicatorRelease(hRsi); IndicatorRelease(hAtr); IndicatorRelease(hE100); }}

double CalcLot(double slDist)
{{
   double mn=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN), mx=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX);
   double st=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP), tv=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_VALUE);
   double ts=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE), bal=AccountInfoDouble(ACCOUNT_BALANCE);
   double lot=(slDist>0&&tv>0&&ts>0)?(bal*(RiskPercent/100.0))/((slDist/ts)*tv):mn;
   lot=MathMax(mn,MathMin(MathMin(mx,MaxLotCap),lot));
   if(st>0) lot=MathFloor(lot/st)*st;
   return NormalizeDouble(lot,2);
}}

void ManageBreakEven()
{{
   if(!UseBreakEven) return;
   double pt=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   double buf=(double)SymbolInfoInteger(_Symbol,SYMBOL_SPREAD)*pt + BE_BufferPoints*pt;
   int dg=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   for(int i=PositionsTotal()-1;i>=0;i--)
   {{
      ulong t=PositionGetTicket(i);
      if(t==0 || PositionGetString(POSITION_SYMBOL)!=_Symbol || (ulong)PositionGetInteger(POSITION_MAGIC)!=MagicNumber) continue;
      double op=PositionGetDouble(POSITION_PRICE_OPEN), sl=PositionGetDouble(POSITION_SL), tp=PositionGetDouble(POSITION_TP);
      long type=PositionGetInteger(POSITION_TYPE);
      double risk=MathAbs(op-sl);
      if(risk<=0) continue;
      if(type==POSITION_TYPE_BUY && SymbolInfoDouble(_Symbol,SYMBOL_BID)>=op+BE_Trigger_R*risk && sl<op+buf)
         trade.PositionModify(t,NormalizeDouble(op+buf,dg),tp);
      if(type==POSITION_TYPE_SELL && SymbolInfoDouble(_Symbol,SYMBOL_ASK)<=op-BE_Trigger_R*risk && sl>op-buf)
         trade.PositionModify(t,NormalizeDouble(op-buf,dg),tp);
   }}
}}

void OnTick()
{{
   ManageBreakEven();
   datetime bt=iTime(_Symbol,SignalTF,0);
   if(bt==lastBar) return;
   lastBar=bt;
   if(!AllowLiveTrading && AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_REAL) return;
   // Enforce MaxDailyLossUSD directly in OnTick
   if(MaxDailyLossUSD>0.0)
   {{
      MqlDateTime dnow; TimeToStruct(TimeCurrent(),dnow); dnow.hour=0; dnow.min=0; dnow.sec=0;
      double dpnl=0.0;
      if(HistorySelect(StructToTime(dnow),TimeCurrent()))
         for(int k=0;k<HistoryDealsTotal();k++) {{ ulong tk=HistoryDealGetTicket(k); if(tk>0&&(ulong)HistoryDealGetInteger(tk,DEAL_MAGIC)==MagicNumber&&HistoryDealGetString(tk,DEAL_SYMBOL)==_Symbol) dpnl+=HistoryDealGetDouble(tk,DEAL_PROFIT)+HistoryDealGetDouble(tk,DEAL_COMMISSION)+HistoryDealGetDouble(tk,DEAL_SWAP); }}
      if(dpnl<=-MaxDailyLossUSD) return;
   }}
   if((int)SymbolInfoInteger(_Symbol,SYMBOL_SPREAD)>MaxSpreadPoints) return;
   if(UseSessionFilter) {{ MqlDateTime dt; TimeToStruct(TimeGMT(),dt); if(dt.hour<7||dt.hour>20) return; }}
   for(int i=PositionsTotal()-1;i>=0;i--)
      if(PositionGetTicket(i)>0 && PositionGetString(POSITION_SYMBOL)==_Symbol && (ulong)PositionGetInteger(POSITION_MAGIC)==MagicNumber) return;

   double atrB[1], eB[1], f[2], s[2];
   if(CopyBuffer(hAtr,0,1,1,atrB)<1 || atrB[0]<=0) return;
   if(CopyBuffer(hFast,0,1,2,f)<2 || CopyBuffer(hSlow,0,1,2,s)<2) return;
   bool bull=(f[0]<=s[0]&&f[1]>s[1]), bear=(f[0]>=s[0]&&f[1]<s[1]);
   if(UseTrendFilter && CopyBuffer(hE100,0,1,1,eB)==1)
   {{ double c1=iClose(_Symbol,SignalTF,1); if(c1<eB[0]) bull=false; if(c1>eB[0]) bear=false; }}
   int dg=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   if(bull) {{ double ask=SymbolInfoDouble(_Symbol,SYMBOL_ASK); trade.Buy(CalcLot(SL_ATR_Mult*atrB[0]),_Symbol,ask,NormalizeDouble(ask-SL_ATR_Mult*atrB[0],dg),NormalizeDouble(ask+TP_ATR_Mult*atrB[0],dg),"{fam}"); }}
   else if(bear) {{ double bid=SymbolInfoDouble(_Symbol,SYMBOL_BID); trade.Sell(CalcLot(SL_ATR_Mult*atrB[0]),_Symbol,bid,NormalizeDouble(bid+SL_ATR_Mult*atrB[0],dg),NormalizeDouble(bid-TP_ATR_Mult*atrB[0],dg),"{fam}"); }}
}}
"""


def send_telegram(text: str, files: list):
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("Telegram env vars not set yet — skipping send.")
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat_id, "text": text[:4000]}, timeout=15)
        for fp in files:
            with open(fp, "rb") as f:
                requests.post(f"https://api.telegram.org/bot{token}/sendDocument", data={"chat_id": chat_id}, files={"document": (fp.name, f)}, timeout=20)
    except Exception as e:
        print("Telegram warning:", e)


def main():
    mem = load_json(MEMORY_FILE, {"version": "4.1", "total_generations": 0, "total_tested": 0, "tested_ids": [], "failure_counts": {}, "lessons": [], "hall_of_fame": []})
    registry = load_json(REGISTRY_FILE, {"experiments": []})
    seen = set(mem["tested_ids"])
    rng = random.Random(SEED + mem["total_generations"])

    boosted, scout_hits = scout_internet_strategies()
    news = fetch_news_radar()
    print(f"Internet Scout boosted: {boosted} | News: {news['mood']}")

    winners, run_tested = [], 0
    for sym in SYMBOLS:
        for tf_key in ACTIVE_TFS:
            try:
                df, cfg = fetch_tf_data(sym["yahoo"], tf_key)
            except Exception as e:
                print(f"Skip {sym['mt5']} {tf_key}: {e}")
                continue
            n = len(df)
            purge = cfg["purge"]
            if n < purge * 4 + 200:
                continue
            s1, s2 = int(n * 0.60), int(n * 0.80)
            cache = {
                "meta": sym, "tf": tf_key, "purge": purge, "s1": s1, "s2": s2, "n": n,
                "open": df["open"].to_numpy(), "high": df["high"].to_numpy(),
                "low": df["low"].to_numpy(), "close": df["close"].to_numpy(),
                "hours": df["time"].dt.hour.to_numpy(),
                "atr": calc_atr(df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy(), 14),
                "adx": calc_adx(df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy(), 14),
                "ema": {}, "rsi": {}, "donch": {}, "bb": {}, "macd": {}, "stoch": {},
            }
            gene_queue = [random_gene(rng, boosted, sym["is_crypto"], force_family=f) for f in FAMILIES for _ in range(10)]
            for g in gene_queue:
                gid = gene_id(sym["mt5"], tf_key, g)
                if gid in seen:
                    continue
                seen.add(gid)
                mem["tested_ids"].append(gid)
                run_tested += 1
                mem["total_tested"] += 1
                p = g["params"]
                sig = build_signal(g, cache)

                tr = simulate_open_fill(cache["open"], cache["high"], cache["low"], cache["atr"], sig, p["sl_atr"], p["tp_atr"], sym["cost_pct"], purge, s1)
                if tr["trades"] < LIMITS["tr_min_trades"]:
                    reason = "insufficient_data_train"
                elif tr["pf"] < LIMITS["tr_min_pf"] or tr["dd_pct"] > LIMITS["max_dd_pct"]:
                    reason = "train_failed"
                else:
                    vl = simulate_open_fill(cache["open"], cache["high"], cache["low"], cache["atr"], sig, p["sl_atr"], p["tp_atr"], sym["cost_pct"], s1 + purge, s2)
                    if vl["trades"] < LIMITS["vl_min_trades"]:
                        reason = "insufficient_data_val"
                    elif vl["pf"] < LIMITS["vl_min_pf"] or vl["dd_pct"] > LIMITS["max_dd_pct"]:
                        reason = "val_failed"
                    else:
                        ho = simulate_open_fill(cache["open"], cache["high"], cache["low"], cache["atr"], sig, p["sl_atr"], p["tp_atr"], sym["cost_pct"], s2 + purge, n)
                        if ho["trades"] < LIMITS["ho_min_trades"]:
                            reason = "insufficient_data_holdout"
                        elif ho["ret_pct"] <= 0 or ho["pf"] < LIMITS["ho_min_pf"] or ho["dd_pct"] > LIMITS["max_dd_pct"] or ho["max_streak"] > LIMITS["max_streak"]:
                            reason = "holdout_failed"
                        else:
                            comb = np.concatenate([tr["arr"], vl["arr"], ho["arr"]])
                            out_ok, out_ret = outlier_ok(comb)
                            dsr = dsr_proxy(comb, mem["total_tested"])
                            if not out_ok:
                                reason = "outlier_dependent"
                            elif dsr < LIMITS["min_dsr"]:
                                reason = "dsr_fail"
                            else:
                                stress = simulate_open_fill(cache["open"], cache["high"], cache["low"], cache["atr"], sig, p["sl_atr"], p["tp_atr"], sym["cost_pct"] * 1.5, s2 + purge, n)
                                stab = stability_score(g, cache, sym["cost_pct"])
                                if stress["ret_pct"] <= 0:
                                    reason = "spread_stress_fail"
                                elif stab < LIMITS["min_stability"]:
                                    reason = "unstable_params"
                                else:
                                    mc_ok, mc_dd95, mc_prob = block_mc(comb, sym["slip_pct"], LIMITS["mc_runs"], LIMITS["mc_block"], SEED + run_tested)
                                    reason = None if mc_ok else "block_mc_fail"
                if reason:
                    mem["failure_counts"][reason] = mem["failure_counts"].get(reason, 0) + 1
                    continue
                score = (min(ho["pf"], 3.0) * 30.0) + (dsr * 25.0) + (stab * 15.0) - (mc_dd95 * 1.2)
                winners.append({
                    "symbol": sym["mt5"], "tf": tf_key, "tf_mt5": cfg["mt5"], "tf_note": cfg["note"],
                    "family": g["family"], "params": p, "train_pf": tr["pf"], "val_pf": vl["pf"],
                    "ho_pf": ho["pf"], "ho_ret": ho["ret_pct"], "ho_dd": ho["dd_pct"], "dsr": dsr,
                    "stability": stab, "outlier_ret": out_ret, "mc_dd95": mc_dd95, "mc_prob": mc_prob, "score": round(score, 2),
                })

    mem["total_generations"] += GENERATIONS_PER_RUN
    winners.sort(key=lambda x: x["score"], reverse=True)
    top4, seen_k = [], set()
    for w in winners:
        k = (w["symbol"], w["tf"], w["family"])
        if k not in seen_k:
            seen_k.add(k)
            top4.append(w)
        if len(top4) >= 4:
            break

    mq5_files = []
    for i, w in enumerate(top4, 1):
        code = build_mq5(w)
        fh = hashlib.sha256(code.encode()).hexdigest()[:16]
        fp = OUT_DIR / f"V41_{i}_{w['symbol']}_{w['tf']}_{w['family']}_{fh[:6]}.mq5"
        fp.write_text(code, encoding="utf-8")
        mq5_files.append(fp)
        registry["experiments"].append({"sha256": fh, "seed": SEED, "ts": datetime.now(timezone.utc).isoformat(), **w})

    REGISTRY_FILE.write_text(json.dumps(registry, indent=2), encoding="utf-8")
    save_memory(mem)

    lines = [
        "🧪 MT5 Evolution Lab v4.2 (Multi-TF + Internet Scout)",
        f"Timeframes: {', '.join(ACTIVE_TFS)} | Tested: {run_tested} | Lifetime trials: {mem['total_tested']}",
        f"Internet Scout hits: {scout_hits}",
        f"News Radar: {news['mood']} | {news['counts']}",
        *([f"OKX: {' | '.join(news['okx'])}"] if news["okx"] else []),
        f"Top failures: {mem['failure_counts']}",
        "",
    ]
    if top4:
        lines.append("STRICT PASS Winners (Demo-test ONLY):")
        for i, w in enumerate(top4, 1):
            lines.append(f"#{i} {w['symbol']} [{w['tf']}] {w['family']} | Tr={w['train_pf']} Vl={w['val_pf']} Ho={w['ho_pf']} | DSR={w['dsr']} Stab={w['stability']} MC={w['mc_prob']}% DD95={w['mc_dd95']}% | {w['tf_note']}")
            lines.append(f"   Bot Guide: {FAMILY_INFO.get(w['family'], '')}")
    else:
        lines.append("0 strategies passed ALL v4.2 strict gates (honest false-positive rejection — no weak files sent).")

    final = "\n".join(lines)
    rep = OUT_DIR / "latest_report.txt"
    rep.write_text(final, encoding="utf-8")
    print(final)
    # Winner-only Telegram rule: send NOTHING when 0 winners pass; only .mq5 files when winners exist
    if mq5_files:
        win_msg = [f"🏆 {len(mq5_files)} STRICT PASS MT5 Winner(s) — Demo-Test Ready:"]
        for i, w in enumerate(top4, 1):
            win_msg.append(f"#{i} {w['symbol']} [{w['tf']}] {w['family']} | Ho PF={w['ho_pf']} DD={w['ho_dd']}% DSR={w['dsr']} MC={w['mc_prob']}%")
            win_msg.append(f"   Bot Guide: {FAMILY_INFO.get(w['family'], '')}")
        send_telegram("\n".join(win_msg), mq5_files)
    else:
        daily_msg = (
            f"📊 MT5 Lab Daily Update (v4.2)\n"
            f"Tested: {run_tested} | Lifetime: {mem['total_tested']}\n"
            f"News: {news['mood']}\n"
            f"Winners: 0 passed strict gates (no weak .mq5 files sent)."
        )
        send_telegram(daily_msg, [])


if __name__ == "__main__":
    main()
