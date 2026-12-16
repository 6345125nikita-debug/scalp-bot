# -*- coding: utf-8 -*-
import os
import time
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import streamlit as st
import pandas as pd
try:
    import pandas_ta as ta
except ImportError:
    import pandas_ta_classic as ta
import yfinance as yf
import plotly.graph_objects as go

# ====================== ЧАСОВОЙ ПОЯС (МОСКВА, UTC+3) ======================
TZ_OFFSET_HOURS = int(os.getenv("TZ_OFFSET_HOURS", "3"))
TZ = timezone(timedelta(hours=TZ_OFFSET_HOURS))

try:
    import binrus_auto
    AUTO_AVAILABLE = True
except Exception:
    AUTO_AVAILABLE = False

st.set_page_config(
    page_title="Options Scalp PRO",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
.stApp { background-color: #0b0e14; color: #e2e8f0; }
[data-testid="stSidebar"] { background-color: #131722; border-right: 1px solid #2a2e39; }
.signal-card { background-color: #1e222d; border-radius: 12px; padding: 24px; text-align: center; border: 1px solid #2a2e39; margin-bottom: 20px; box-shadow: 0 4px 20px rgba(0,0,0,0.5); }
.signal-up { border-top: 4px solid #089981; }
.signal-down { border-top: 4px solid #f23645; }
.signal-title { font-size: 28px; font-weight: 700; letter-spacing: 1px; }
.feed-card { background-color: #1e222d; border-radius: 8px; padding: 10px; margin-bottom: 10px; border-left: 4px solid #848e9c; }
.feed-up { border-left-color: #089981; }
.feed-down { border-left-color: #f23645; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stSidebarCollapsedControl"] { visibility: visible !important; display: block !important; z-index: 999999 !important; }
</style>
""", unsafe_allow_html=True)

PAIRS = {
    "EURUSD=X": "EUR/USD",
    "GBPUSD=X": "GBP/USD",
    "USDJPY=X": "USD/JPY",
    "AUDUSD=X": "AUD/USD",
    "USDCAD=X": "USD/CAD",
    "EURJPY=X": "EUR/JPY",
    "GBPJPY=X": "GBP/JPY",
    "BTC-USD": "BTC/USD",
    "ETH-USD": "ETH/USD",
}

DB_FILE = "options_bot.db"


def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        time TEXT,
        symbol TEXT,
        direction TEXT,
        entry_price REAL,
        exit_price REAL,
        result TEXT,
        strength INTEGER,
        expiration TEXT,
        regime TEXT,
        votes_up REAL,
        votes_down REAL
    )""")
    conn.commit()
    conn.close()


def save_trade_db(tr):
    try:
        conn = sqlite3.connect(DB_FILE)
        conn.execute(
            """INSERT INTO trades (time, symbol, direction, entry_price, exit_price, result, strength, expiration, regime, votes_up, votes_down)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tr.get("time", ""),
                tr.get("symbol", ""),
                tr.get("direction", ""),
                tr.get("price", 0),
                tr.get("exit_price", 0),
                tr.get("result", ""),
                tr.get("strength", 0),
                tr.get("exp_text", ""),
                tr.get("regime", ""),
                tr.get("votes_up", 0),
                tr.get("votes_down", 0),
            ),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def load_trades():
    try:
        conn = sqlite3.connect(DB_FILE)
        df = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC", conn)
        conn.close()
        return df
    except Exception:
        return pd.DataFrame()


def clear_db():
    try:
        conn = sqlite3.connect(DB_FILE)
        conn.execute("DELETE FROM trades")
        conn.commit()
        conn.close()
    except Exception:
        pass


init_db()

# ====================== ТОРГОВОЕ ОКНО (UTC) ======================
SESSIONS = [
    (0, 420, "LOW", "Азия / ночь", "AUD/JPY, USD/JPY"),
    (420, 810, "GOOD", "Лондон", "EUR/GBP, GBP/JPY"),
    (810, 960, "BEST", "Лондон + Нью-Йорк", "EUR/USD, GBP/USD, USD/JPY"),
    (960, 1200, "GOOD", "Нью-Йорк", "EUR/USD, GBP/USD"),
    (1200, 1440, "LOW", "После США", "лучше не торговать"),
]


def _fmt_delta(td):
    total = int(max(0, td.total_seconds()))
    h = total // 3600
    m = (total % 3600) // 60
    if h > 0:
        return f"{h}ч {m}м"
    return f"{m}м"


def get_session_info():
    now_utc = datetime.now(timezone.utc)
    m = now_utc.hour * 60 + now_utc.minute

    current = None
    for start, end, quality, desc, pairs in SESSIONS:
        if start <= m < end:
            current = {
                "quality": quality,
                "desc": desc,
                "pairs": pairs,
                "start": start,
                "end": end,
            }
            break
    if current is None:
        current = {"quality": "LOW", "desc": "Ночь", "pairs": "—", "start": 0, "end": 0}

    today_utc = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    best_start_utc = today_utc + timedelta(minutes=810)
    best_end_utc = today_utc + timedelta(minutes=960)

    in_best = best_start_utc <= now_utc < best_end_utc

    if now_utc < best_start_utc:
        next_start_utc = best_start_utc
        next_end_utc = best_end_utc
    elif now_utc < best_end_utc:
        next_start_utc = best_start_utc
        next_end_utc = best_end_utc
    else:
        next_start_utc = best_start_utc + timedelta(days=1)
        next_end_utc = best_end_utc + timedelta(days=1)

    next_start_local = next_start_utc.astimezone(TZ)
    next_end_local = next_end_utc.astimezone(TZ)
    now_local = now_utc.astimezone(TZ)

    return {
        "now_local": now_local,
        "quality": current["quality"],
        "desc": current["desc"],
        "pairs": current["pairs"],
        "in_best": in_best,
        "best_start_local": next_start_local,
        "best_end_local": next_end_local,
        "until_best": next_start_utc - now_utc,
        "is_tomorrow": next_start_local.date() != now_local.date(),
    }


def render_session_panel():
    info = get_session_info()
    color_map = {"BEST": "#089981", "GOOD": "#facc15", "LOW": "#f23645"}
    color = color_map.get(info["quality"], "#848e9c")

    if info["in_best"]:
        status = "<b style='color:#089981;'>Сейчас лучшее время — можно торговать.</b>"
    else:
        when = "завтра" if info["is_tomorrow"] else "сегодня"
        status = f"До лучшего окна: <b style='color:#facc15;'>{_fmt_delta(info['until_best'])}</b> ({when})"

    st.sidebar.markdown(
        f"""
<div style="background:#131722;padding:12px;border-radius:10px;border:1px solid #2a2e39;margin-bottom:12px;">
<div style="color:#848e9c;font-size:12px;">Торговое окно</div>
<div style="font-size:16px;font-weight:700;color:{color};">{info['quality']} · {info['desc']}</div>
<div style="font-size:12px;color:#b7bdc6;margin-top:4px;">Пары: {info['pairs']}</div>
<hr style="border-color:#2a2e39;margin:8px 0;">
<div style="font-size:12px;color:#b7bdc6;">Лучшее окно (Лондон + НЙ):<br>
<b style="color:#facc15;">{info['best_start_local'].strftime('%H:%M')} – {info['best_end_local'].strftime('%H:%M')}</b>
</div>
<div style="font-size:12px;color:#b7bdc6;margin-top:6px;">{status}</div>
<div style="font-size:11px;color:#848e9c;margin-top:6px;">Сейчас: {info['now_local'].strftime('%H:%M')} (МСК)</div>
</div>
""",
        unsafe_allow_html=True,
    )


# ====================== ДАННЫЕ ======================
@st.cache_data(ttl=30)
def get_data(symbol, interval="1m"):
    try:
        period = "2d" if interval == "1m" else "5d"
        df = yf.download(symbol, interval=interval, period=period, progress=False)
        if df is None or df.empty:
            return None
        df = df.reset_index()
        cols = []
        for c in df.columns:
            if isinstance(c, tuple):
                cols.append(str(c[0]).lower())
            else:
                cols.append(str(c).lower())
        df.columns = cols
        for col in ["open", "high", "low", "close"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        need = [c for c in ["open", "high", "low", "close"] if c in df.columns]
        if len(need) == 4:
            df = df.dropna(subset=need)
        return df
    except Exception:
        return None


def find_col(df, part):
    if df is None:
        return None
    for c in df.columns:
        if part in str(c):
            return c
    return None


def last_val(series):
    if series is None or len(series) == 0:
        return None
    v = series.iloc[-1]
    if pd.isna(v):
        return None
    try:
        return float(v)
    except Exception:
        return None


def prev_val(series):
    if series is None or len(series) < 2:
        return None
    v = series.iloc[-2]
    if pd.isna(v):
        return None
    try:
        return float(v)
    except Exception:
        return None


def fail(diag, msg):
    if diag is not None:
        diag.append(msg)
    return None


def evaluate_pair(df, df15, min_strength=45, strict_htf=False, diag=None):
    if df is None or len(df) < 220:
        return fail(diag, "мало M1 данных")
    if df15 is None or len(df15) < 60:
        return fail(diag, "мало M15 данных")

    df = df.iloc[:-1].copy()
    df15 = df15.iloc[:-1].copy()
    if len(df) < 220 or len(df15) < 60:
        return fail(diag, "мало закрытых свечей")

    close = df["close"]
    high = df["high"]
    low = df["low"]
    open_ = df["open"]

    if "volume" in df.columns:
        vol = df["volume"].astype(float)
        if (vol <= 0).all():
            vol = pd.Series([1.0] * len(df), index=df.index)
        else:
            vol = vol.replace(0, 1.0)
    else:
        vol = pd.Series([1.0] * len(df), index=df.index)

    last_close = last_val(close)
    if last_close is None or last_close <= 0:
        return fail(diag, "нет цены")

    atr_s = ta.atr(high, low, close, length=14)
    atr = last_val(atr_s)
    if atr is None:
        return fail(diag, "нет ATR")
    if atr / last_close < 0.00004:
        return fail(diag, "низкая волатильность")

    e200_s = ta.ema(close, length=200)
    e200 = last_val(e200_s)
    if e200 is None:
        return fail(diag, "нет EMA200")

    main_dir = "UP" if last_close > e200 else "DOWN"

    adx_val = None
    di_plus = None
    di_minus = None
    try:
        adx_df = ta.adx(high, low, close, length=14)
        acol = find_col(adx_df, "ADX")
        pcol = find_col(adx_df, "DMP")
        mcol = find_col(adx_df, "DMN")
        if acol:
            adx_val = last_val(adx_df[acol])
        if pcol:
            di_plus = last_val(adx_df[pcol])
        if mcol:
            di_minus = last_val(adx_df[mcol])
    except Exception:
        pass

    if adx_val is not None and adx_val >= 25:
        regime = "TREND"
        w_trend, w_mr = 1.5, 0.7
    elif adx_val is not None and adx_val < 18:
        regime = "RANGE"
        w_trend, w_mr = 0.7, 1.5
    else:
        regime = "MIX"
        w_trend, w_mr = 1.0, 1.0

    mtf_dir = None
    try:
        e50_15 = ta.ema(df15["close"], length=50)
        mtf = last_val(e50_15)
        if mtf is not None:
            mtf_dir = "UP" if last_close > mtf else "DOWN"
    except Exception:
        mtf_dir = None

    if strict_htf and mtf_dir is not None and mtf_dir != main_dir:
        return fail(diag, "M15 против тренда")

    votes_up = 0.0
    votes_down = 0.0
    cnt_up = 0
    cnt_down = 0
    trig_up = 0
    trig_down = 0
    reasons = []

    def add_vote(dir_, weight, msg, trigger=False):
        nonlocal votes_up, votes_down, cnt_up, cnt_down, trig_up, trig_down
        if weight <= 0:
            return
        if dir_ == "UP":
            votes_up += weight
            cnt_up += 1
            if trigger:
                trig_up += 1
            reasons.append("↑ {} (w={:.1f})".format(msg, weight))
        else:
            votes_down += weight
            cnt_down += 1
            if trigger:
                trig_down += 1
            reasons.append("↓ {} (w={:.1f})".format(msg, weight))

    try:
        rsi_s = ta.rsi(close, length=14)
        r = last_val(rsi_s)
        rp = prev_val(rsi_s)
        if r is not None and rp is not None:
            if r < 35 and r > rp:
                add_vote("UP", 2.0 * w_mr, "RSI {:.1f} вверх".format(r), True)
            elif r > 65 and r < rp:
                add_vote("DOWN", 2.0 * w_mr, "RSI {:.1f} вниз".format(r), True)
    except Exception:
        pass

    try:
        bb = ta.bbands(close, length=20, std=2)
        lcol = find_col(bb, "BBL")
        ucol = find_col(bb, "BBU")
        if lcol and ucol:
            lower = last_val(bb[lcol])
            upper = last_val(bb[ucol])
            cp = prev_val(close)
            if lower is not None and upper is not None and cp is not None:
                if cp <= lower * 1.001 and last_close > lower:
                    add_vote("UP", 2.0 * w_mr, "Отбой от нижней ББ", True)
                elif cp >= upper * 0.999 and last_close < upper:
                    add_vote("DOWN", 2.0 * w_mr, "Отбой от верхней ББ", True)
    except Exception:
        pass

    try:
        e9 = ta.ema(close, length=9)
        e21 = ta.ema(close, length=21)
        a = last_val(e9)
        b = last_val(e21)
        ap = prev_val(e9)
        bp = prev_val(e21)
        if a is not None and b is not None and ap is not None and bp is not None:
            if ap <= bp and a > b:
                add_vote("UP", 2.0 * w_trend, "EMA 9/21 вверх", True)
            elif ap >= bp and a < b:
                add_vote("DOWN", 2.0 * w_trend, "EMA 9/21 вниз", True)
    except Exception:
        pass

    try:
        macd = ta.macd(close)
        hcol = find_col(macd, "MACDh")
        if hcol:
            h = last_val(macd[hcol])
            hp = prev_val(macd[hcol])
            if h is not None and hp is not None:
                if h > 0 and hp <= 0:
                    add_vote("UP", 2.0 * w_trend, "MACD вверх", True)
                elif h < 0 and hp >= 0:
                    add_vote("DOWN", 2.0 * w_trend, "MACD вниз", True)
    except Exception:
        pass

    try:
        stoch = ta.stoch(high, low, close)
        kcol = find_col(stoch, "STOCHk")
        dcol = find_col(stoch, "STOCHd")
        if kcol and dcol:
            k = last_val(stoch[kcol])
            d = last_val(stoch[dcol])
            kp = prev_val(stoch[kcol])
            dp = prev_val(stoch[dcol])
            if k is not None and d is not None and kp is not None and dp is not None:
                if kp < dp and k > d and k < 35:
                    add_vote("UP", 1.8 * w_mr, "Stoch вверх", True)
                elif kp > dp and k < d and k > 65:
                    add_vote("DOWN", 1.8 * w_mr, "Stoch вниз", True)
    except Exception:
        pass

    try:
        wr = ta.willr(high, low, close, length=14)
        w = last_val(wr)
        wp = prev_val(wr)
        if w is not None and wp is not None:
            if w < -80 and w > wp:
                add_vote("UP", 1.5 * w_mr, "Williams %R вверх", True)
            elif w > -20 and w < wp:
                add_vote("DOWN", 1.5 * w_mr, "Williams %R вниз", True)
    except Exception:
        pass

    try:
        cci = ta.cci(high, low, close, length=20)
        c = last_val(cci)
        cp = prev_val(cci)
        if c is not None and cp is not None:
            if c < -100 and c > cp:
                add_vote("UP", 1.5 * w_mr, "CCI вверх", True)
            elif c > 100 and c < cp:
                add_vote("DOWN", 1.5 * w_mr, "CCI вниз", True)
    except Exception:
        pass

    try:
        mfi = ta.mfi(high, low, close, volume=vol, length=14)
        m = last_val(mfi)
        mp = prev_val(mfi)
        if m is not None and mp is not None:
            if m < 20 and m > mp:
                add_vote("UP", 1.5 * w_mr, "MFI вверх", True)
            elif m > 80 and m < mp:
                add_vote("DOWN", 1.5 * w_mr, "MFI вниз", True)
    except Exception:
        pass

    try:
        st_df = ta.supertrend(high, low, close, length=10, multiplier=3)
        dcol = find_col(st_df, "SUPERTd")
        if dcol:
            d = last_val(st_df[dcol])
            dp = prev_val(st_df[dcol])
            if d is not None and dp is not None:
                if d == 1 and dp != 1:
                    add_vote("UP", 2.0 * w_trend, "Supertrend вверх", True)
                elif d == -1 and dp != -1:
                    add_vote("DOWN", 2.0 * w_trend, "Supertrend вниз", True)
    except Exception:
        pass

    if adx_val is not None and adx_val > 25 and di_plus is not None and di_minus is not None:
        if di_plus > di_minus:
            add_vote("UP", 1.5 * w_trend, "ADX +DI вверх", False)
        elif di_minus > di_plus:
            add_vote("DOWN", 1.5 * w_trend, "ADX -DI вниз", False)

    try:
        vwap = (close * vol).rolling(20).sum() / vol.rolling(20).sum()
        v = last_val(vwap)
        cp = prev_val(close)
        if v is not None and cp is not None:
            if last_close < v and last_close > cp:
                add_vote("UP", 1.5 * w_mr, "Отскок от VWAP вверх", True)
            elif last_close > v and last_close < cp:
                add_vote("DOWN", 1.5 * w_mr, "Отскок от VWAP вниз", True)
    except Exception:
        pass

    try:
        roc = ta.roc(close, length=10)
        r = last_val(roc)
        rp = prev_val(roc)
        if r is not None and rp is not None:
            if r > 0 and rp <= 0:
                add_vote("UP", 1.5 * w_trend, "ROC вверх", True)
            elif r < 0 and rp >= 0:
                add_vote("DOWN", 1.5 * w_trend, "ROC вниз", True)
    except Exception:
        pass

    try:
        if len(df) >= 3:
            o1 = float(open_.iloc[-2])
            c1 = float(close.iloc[-2])
            o2 = float(open_.iloc[-1])
            c2 = float(close.iloc[-1])
            if c2 > o2 and c1 < o1 and c2 > o1 and o2 < c1:
                add_vote("UP", 1.5, "Бычье поглощение", True)
            elif c2 < o2 and c1 > o1 and c2 < o1 and o2 > c1:
                add_vote("DOWN", 1.5, "Медвежье поглощение", True)
    except Exception:
        pass

    try:
        o2 = float(open_.iloc[-1])
        c2 = float(close.iloc[-1])
        h2 = float(high.iloc[-1])
        l2 = float(low.iloc[-1])
        body = abs(c2 - o2)
        upper = h2 - max(c2, o2)
        lower = min(c2, o2) - l2
        if body > 0:
            if lower > body * 2 and c2 > o2:
                add_vote("UP", 1.5, "Бычий пин-бар", True)
            elif upper > body * 2 and c2 < o2:
                add_vote("DOWN", 1.5, "Медвежий пин-бар", True)
    except Exception:
        pass

    try:
        hh = high.shift(1).rolling(20).max()
        ll = low.shift(1).rolling(20).min()
        hhv = last_val(hh)
        llv = last_val(ll)
        if hhv is not None and last_close > hhv:
            add_vote("UP", 2.0 * w_trend, "Пробой 20-го максимума", True)
        elif llv is not None and last_close < llv:
            add_vote("DOWN", 2.0 * w_trend, "Пробой 20-го минимума", True)
    except Exception:
        pass

    try:
        sma20 = close.rolling(20).mean()
        std20 = close.rolling(20).std()
        z = (close - sma20) / std20
        zz = last_val(z)
        if zz is not None:
            if zz < -1.5:
                add_vote("UP", 1.5 * w_mr, "Z-score {:.2f} вверх".format(zz), True)
            elif zz > 1.5:
                add_vote("DOWN", 1.5 * w_mr, "Z-score {:.2f} вниз".format(zz), True)
    except Exception:
        pass

    if mtf_dir is not None and mtf_dir == main_dir:
        add_vote(mtf_dir, 1.5 * w_trend, "M15 тренд {}".format(mtf_dir.lower()), False)

    if last_close > e200:
        add_vote("UP", 0.8 * w_trend, "Выше EMA200", False)
    else:
        add_vote("DOWN", 0.8 * w_trend, "Ниже EMA200", False)

    try:
        tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
        kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
        tk = last_val(tenkan)
        kj = last_val(kijun)
        if tk is not None and kj is not None:
            if tk > kj:active =
    for s in st.session_state.signals:
    end_ts = s.get("entry_ts", 0) + s.get("exp_sec", 0)
    if now_ts <= end_ts + 2:
        active.append(s)
