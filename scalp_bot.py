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
            if tk > kj:
                        add_vote("UP", 1.0 * w_trend, "Tenkan > Kijun", False)
            else:
                add_vote("DOWN", 1.0 * w_trend, "Tenkan < Kijun", False)
    except Exception:
        pass

    total_cnt = cnt_up + cnt_down
    if total_cnt == 0:
        return fail(diag, "нет голосов")

    if votes_up > votes_down:
        direction = "UP"
        margin = votes_up - votes_down
        dom_cnt = cnt_up
        dom_trig = trig_up
    elif votes_down > votes_up:
        direction = "DOWN"
        margin = votes_down - votes_up
        dom_cnt = cnt_down
        dom_trig = trig_down
    else:
        return fail(diag, "ничья голосов")

    if direction != main_dir:
        return fail(diag, "против EMA200")

    if dom_cnt < 3:
        return fail(diag, "мало стратегий ({})".format(dom_cnt))
    if dom_cnt / total_cnt < 0.60:
        return fail(diag, "слабый консенсус ({:.2f})".format(dom_cnt / total_cnt))
    if dom_trig < 1:
        return fail(diag, "нет триггера")
    if margin < 3.0:
        return fail(diag, "малый перевес ({:.1f})".format(margin))

    swing_high = float(high.iloc[-31:-1].max())
    swing_low = float(low.iloc[-31:-1].min())
    if direction == "UP" and (swing_high - last_close) < atr * 0.25:
        return fail(diag, "упор в свинг-хай")
    if direction == "DOWN" and (last_close - swing_low) < atr * 0.25:
        return fail(diag, "упор в свинг-лоу")

    if abs(last_close - e200) > atr * 6:
        return fail(diag, "далеко от EMA200")

    strength = int(min(99, round(35 + margin * 2 + dom_cnt * 2 + dom_trig * 3)))
    if strength < min_strength:
        return fail(diag, "слабая сила {}".format(strength))

    if strength >= 90:
        exp_sec, exp_text = 60, "1 минута"
    elif strength >= 84:
        exp_sec, exp_text = 120, "2 минуты"
    elif strength >= 78:
        exp_sec, exp_text = 180, "3 минуты"
    elif strength >= 72:
        exp_sec, exp_text = 300, "5 минут"
    elif strength >= 64:
        exp_sec, exp_text = 600, "10 минут"
    elif strength >= 56:
        exp_sec, exp_text = 900, "15 минут"
    elif strength >= 48:
        exp_sec, exp_text = 1200, "20 минут"
    else:
        exp_sec, exp_text = 1800, "30 минут"

    now = datetime.now(TZ)
    wait_sec = 60 - now.second
    if wait_sec < 3:
        wait_sec += 60
    entry_dt = now + timedelta(seconds=wait_sec)

    return {
        "direction": "НА ПОВЫШЕНИЕ" if direction == "UP" else "НА ПОНИЖЕНИЕ",
        "dir_code": direction,
        "strength": strength,
        "price": float(last_close),
        "wait_sec": wait_sec,
        "entry_time_str": entry_dt.strftime("%H:%M:%S"),
        "entry_ts": entry_dt.timestamp(),
        "exp_sec": exp_sec,
        "exp_text": exp_text,
        "reasons": reasons,
        "votes_up": round(votes_up, 1),
        "votes_down": round(votes_down, 1),
        "regime": regime,
        "adx": adx_val,
        "atr": float(atr),
    }


if "signals" not in st.session_state:
    st.session_state.signals = []
if "active_symbol" not in st.session_state:
    st.session_state.active_symbol = "EUR/USD"
if "tracked" not in st.session_state:
    st.session_state.tracked = []
if "cooldowns" not in st.session_state:
    st.session_state.cooldowns = {}
if "last_scan_time" not in st.session_state:
    st.session_state.last_scan_time = 0
if "last_found_cnt" not in st.session_state:
    st.session_state.last_found_cnt = 0
if "last_skipped" not in st.session_state:
    st.session_state.last_skipped = 0
if "diag_map" not in st.session_state:
    st.session_state.diag_map = {}
if "min_strength" not in st.session_state:
    st.session_state.min_strength = 45
if "strict_htf" not in st.session_state:
    st.session_state.strict_htf = False
if "auto_trade" not in st.session_state:
    st.session_state.auto_trade = False
if "auto_dry" not in st.session_state:
    st.session_state.auto_dry = True
if "auto_amount" not in st.session_state:
    st.session_state.auto_amount = 10
if "pending_fire" not in st.session_state:
    st.session_state.pending_fire = set()


def fire_order_later(sig, amount, dry_run):
    key = (sig["ticker"], sig["dir_code"], int(sig["entry_ts"]))
    if key in st.session_state.pending_fire:
        return
    st.session_state.pending_fire.add(key)
    delay = max(0.0, sig["entry_ts"] - time.time())

    def worker():
        try:
            time.sleep(delay)
            minutes = max(1, int(round(sig["exp_sec"] / 60)))
            binrus_auto.place_order(
                sig["symbol"],
                sig["dir_code"],
                minutes,
                amount,
                dry_run=dry_run,
            )
        except Exception as e:
            print("auto fire error:", e)

    threading.Thread(target=worker, daemon=True).start()


def run_scan(force=False):
    found = []
    skipped = 0
    diag_map = {}

    min_strength = st.session_state.get("min_strength", 45)
    strict_htf = st.session_state.get("strict_htf", False)
    auto_trade = st.session_state.get("auto_trade", False)
    auto_dry = st.session_state.get("auto_dry", True)
    auto_amount = st.session_state.get("auto_amount", 10)

    for symbol, name in PAIRS.items():
        if not force and time.time() - st.session_state.cooldowns.get(symbol, 0) < 360:
            skipped += 1
            diag_map[name] = "кулдаун 6 мин"
            continue

        df = get_data(symbol, "1m")
        df15 = get_data(symbol, "15m")
        diag = []
        sig = evaluate_pair(df, df15, min_strength, strict_htf, diag)

        if sig:
            sig["symbol"] = name
            sig["ticker"] = symbol
            found.append(sig)
            diag_map[name] = "СИГНАЛ {} {}%".format(sig["dir_code"], sig["strength"])
        else:
            diag_map[name] = diag[0] if diag else "нет сигнала"

    if found:
        now = datetime.now(TZ)
        wait_sec = 60 - now.second
        if wait_sec < 3:
            wait_sec += 60
        entry_dt = now + timedelta(seconds=wait_sec)
        entry_ts = entry_dt.timestamp()

        for s in found:
            s["wait_sec"] = wait_sec
            s["entry_time_str"] = entry_dt.strftime("%H:%M:%S")
            s["entry_ts"] = entry_ts
            s["time"] = now.strftime("%H:%M:%S")
            st.session_state.cooldowns[s["ticker"]] = time.time()
            st.session_state.tracked.append(s)

            if auto_trade and AUTO_AVAILABLE:
                fire_order_later(s, auto_amount, auto_dry)

        found.sort(key=lambda x: -x["strength"])
        st.session_state.signals = found
        st.session_state.active_symbol = found[0]["symbol"]
        st.session_state.last_found_cnt = len(found)
    else:
        st.session_state.signals = []
        st.session_state.last_found_cnt = 0

    st.session_state.last_skipped = skipped
    st.session_state.diag_map = diag_map
    st.session_state.last_scan_time = time.time()


st.sidebar.title("⚡ OPTIONS SCALP PRO")
render_session_panel()

min_strength_ui = st.sidebar.slider("Мин. сила сигнала", 30, 85, 45)
strict_htf_ui = st.sidebar.checkbox("Строгий фильтр M15", value=False)
st.session_state.min_strength = min_strength_ui
st.session_state.strict_htf = strict_htf_ui

st.sidebar.divider()
st.sidebar.caption("Автоторговля Binrus")
st.sidebar.checkbox("Включить автоторговлю", key="auto_trade")
st.sidebar.checkbox("Только заполнять, не жать BUY/SELL", key="auto_dry")
st.sidebar.number_input("Ставка для авто", min_value=1, step=1, key="auto_amount")
if st.session_state.auto_trade and not AUTO_AVAILABLE:
    st.sidebar.error("binrus_auto.py не найден")

st.sidebar.divider()
st.sidebar.toggle("🤖 Авто-скан (5 мин)", key="auto_scan")

if st.sidebar.button("🔍 Сканировать рынок", use_container_width=True, type="primary"):
    st.session_state.cooldowns = {}
    run_scan(force=True)
    st.rerun()

st.sidebar.caption(
    "Найдено: {} | Кулдаун: {} | {}".format(
        st.session_state.get("last_found_cnt", 0),
        st.session_state.get("last_skipped", 0),
        datetime.now(TZ).strftime("%H:%M:%S"),
    )
)

with st.sidebar.expander("Диагностика последнего скана", expanded=False):
    dm = st.session_state.get("diag_map", {})
    if not dm:
        st.caption("Ещё не сканировали.")
    else:
        for k, v in dm.items():
            st.write("• {} — {}".format(k, v))

st.sidebar.divider()
st.sidebar.caption("Пары")
for symbol, name in PAIRS.items():
    if st.sidebar.button(name, key="btn_" + symbol, use_container_width=True):
        st.session_state.active_symbol = name
        st.rerun()


@st.fragment(run_every=10)
def auto_scan_tick():
    if st.session_state.get("auto_scan", False):
        last = st.session_state.get("last_scan_time", 0)
        if time.time() - last > 300:
            st.session_state.last_scan_time = time.time()
            run_scan(force=False)


auto_scan_tick()


@st.fragment(run_every=10)
def check_tracked():
    now_ts = time.time()
    for tr in list(st.session_state.tracked):
        if now_ts >= tr["entry_ts"] + tr["exp_sec"]:
            df = get_data(tr["ticker"], "1m")
            exit_price = None
            if df is not None and not df.empty:
                try:
                    expiry_sec = int(tr["entry_ts"] + tr["exp_sec"])
                    dts = pd.to_datetime(df["datetime"])
                    try:
                        dts_sec = dts.astype("int64") // 10**9
                    except Exception:
                        dts_sec = dts.view("int64") // 10**9
                    mask = dts_sec <= expiry_sec
                    if mask.any():
                        exit_price = float(df.loc[mask, "close"].iloc[-1])
                    else:
                        exit_price = float(df["close"].iloc[-1])
                except Exception:
                    exit_price = float(df["close"].iloc[-1])

            if exit_price is not None:
                if tr["dir_code"] == "UP":
                    if exit_price > tr["price"]:
                        res = "WIN"
                    elif exit_price == tr["price"]:
                        res = "DRAW"
                    else:
                        res = "LOSS"
                else:
                    if exit_price < tr["price"]:
                        res = "WIN"
                    elif exit_price == tr["price"]:
                        res = "DRAW"
                    else:
                        res = "LOSS"
                tr["exit_price"] = exit_price
                tr["result"] = res
                save_trade_db(tr)
            st.session_state.tracked.remove(tr)


check_tracked()


def render_stats():
    df = load_trades()
    if df is None or df.empty:
        st.info("Сделок пока нет. Сигналы проверяются автоматически после экспирации.")
        return

    total = len(df)
    wins = len(df[df["result"] == "WIN"])
    losses = len(df[df["result"] == "LOSS"])
    draws = len(df[df["result"] == "DRAW"])
    closed = wins + losses
    wr = (wins / closed * 100.0) if closed > 0 else 0.0

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Всего", total)
    c2.metric("WIN", wins)
    c3.metric("LOSS", losses)
    c4.metric("DRAW", draws)
    c5.metric("Винрейт", "{:.1f}%".format(wr))

    buckets = [(0, 50), (50, 60), (60, 70), (70, 80), (80, 100)]
    rows = []
    for lo, hi in buckets:
        part = df[(df["strength"] >= lo) & (df["strength"] < hi)]
        w = len(part[part["result"] == "WIN"])
        l = len(part[part["result"] == "LOSS"])
        d = len(part[part["result"] == "DRAW"])
        wrate = (w / (w + l) * 100.0) if (w + l) > 0 else 0.0
        rows.append({
            "Сила": "{}-{}".format(lo, hi),
            "Всего": len(part),
            "WIN": w,
            "LOSS": l,
            "DRAW": d,
            "Винрейт %": round(wrate, 1),
        })
    st.markdown("**Винрейт по силе сигнала**")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    cols = ["time", "symbol", "direction", "entry_price", "exit_price", "result", "strength", "expiration", "regime"]
    have = [c for c in cols if c in df.columns]
    df_show = df[have].copy()
    ren = {
        "time": "Время",
        "symbol": "Пара",
        "direction": "Направление",
        "entry_price": "Вход",
        "exit_price": "Выход",
        "result": "Результат",
        "strength": "Сила",
        "expiration": "Экспирация",
        "regime": "Режим",
    }
    df_show = df_show.rename(columns=ren)
    st.markdown("**История сделок**")
    st.dataframe(df_show, use_container_width=True, hide_index=True)

    if st.button("Очистить статистику"):
        clear_db()
        st.rerun()


@st.fragment(run_every=1)
def render_dashboard():
    col_main, col_feed = st.columns([2.5, 1])
    now_ts = time.time()

    active = []
    for s in st.session_state.signals:
        end_ts = s.get("entry_ts", 0) + s.get("exp_sec", 0)
        if now_ts <= end_ts + 2:
            active.append(s)

    with col_main:
        if active:
            s = active[0]
            is_up = s["direction"] == "НА ПОВЫШЕНИЕ"
            card_class = "signal-up" if is_up else "signal-down"
            color = "#089981" if is_up else "#f23645"
            entry_ts = s["entry_ts"]
            end_ts = entry_ts + s["exp_sec"]
            if now_ts < entry_ts:
                rem = int(entry_ts - now_ts)
                entry_status = "⏳ до входа: <b style='color:#facc15;'>{} сек</b>".format(rem)
            else:
                rem = int(max(0, end_ts - now_ts))
                entry_status = "<b style='color:#089981;'>ВХОДИТЬ СЕЙЧАС</b> (осталось {} сек)".format(rem)

            adx_txt = "{:.1f}".format(s["adx"]) if s.get("adx") is not None else "—"
            st.markdown(
                """
<div class="signal-card {card_class}">
<div style="color:#848e9c;font-size:14px;">{symbol} · {regime} · ADX {adx}</div>
<div class="signal-title" style="color:{color};">{direction}</div>
<div style="font-size:16px;margin-top:10px;color:#e2e8f0;">{entry_status} | Время входа: <b style="color:#facc15;">{entry_time}</b></div>
<div style="font-size:14px;color:#b7bdc6;margin-top:5px;">Экспирация: {exp_text}</div>
<div style="margin-top:15px;background:#2a2e39;border-radius:5px;height:8px;width:100%;">
<div style="background:{color};height:100%;border-radius:5px;width:{strength}%;"></div>
</div>
<div style="text-align:right;font-size:12px;margin-top:5px;color:{color};">Уверенность: {strength}%</div>
</div>
""".format(
                    card_class=card_class,
                    symbol=s["symbol"],
                    regime=s.get("regime", "?"),
                    adx=adx_txt,
                    color=color,
                    direction=s["direction"],
                    entry_status=entry_status,
                    entry_time=s["entry_time_str"],
                    exp_text=s["exp_text"],
                    strength=s["strength"],
                ),
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                '<div class="signal-card"><div style="color:#848e9c;font-size:18px;">Нет активных сигналов</div><div style="font-size:48px;margin:20px 0;">⏳</div></div>',
                unsafe_allow_html=True,
            )

        if st.session_state.tracked:
            st.caption("⏳ В проверке после экспирации: {}".format(len(st.session_state.tracked)))

    with col_feed:
        st.markdown("### 📡 Лента сигналов")
        if not active:
            st.caption("Здесь появятся найденные пары.")
        else:
            for s in active:
                is_up = s["direction"] == "НА ПОВЫШЕНИЕ"
                feed_class = "feed-up" if is_up else "feed-down"
                entry_ts = s["entry_ts"]
                end_ts = entry_ts + s["exp_sec"]
                if now_ts < entry_ts:
                    cnt = "⏳ {} сек".format(int(entry_ts - now_ts))
                else:
                    cnt = "✅ ВХОД ({} сек)".format(int(max(0, end_ts - now_ts)))
                col_dir = "#089981" if is_up else "#f23645"
                dir_short = s["direction"].replace("НА ", "")
                st.markdown(
                    """
<div class="feed-card {feed_class}">
<div style="display:flex;justify-content:space-between;font-weight:bold;margin-bottom:5px;">
<span>{symbol}</span>
<span style="color:{col_dir};">{dir_short}</span>
</div>
<div style="font-size:12px;color:#b7bdc6;">Вход: <b>{entry_time}</b> | {cnt}</div>
<div style="font-size:12px;color:#b7bdc6;">Экспирация: {exp_text}</div>
<div style="font-size:11px;color:#848e9c;margin-top:3px;">Сила: {strength}% | ↑{vu} ↓{vd} | {regime}</div>
</div>
""".format(
                        feed_class=feed_class,
                        symbol=s["symbol"],
                        col_dir=col_dir,
                        dir_short=dir_short,
                        entry_time=s["entry_time_str"],
                        cnt=cnt,
                        exp_text=s["exp_text"],
                        strength=s["strength"],
                        vu=s["votes_up"],
                        vd=s["votes_down"],
                        regime=s.get("regime", "?"),
                    ),
                    unsafe_allow_html=True,
                )


tab_terminal, tab_stats = st.tabs(["📈 Терминал", "📊 Статистика"])

with tab_terminal:
    render_dashboard()

    if st.session_state.signals:
        with st.expander("Стратегии и причины", expanded=False):
            for r in st.session_state.signals[0]["reasons"]:
                st.write("•", r)

    st.markdown("---")
    ticker = next((k for k, v in PAIRS.items() if v == st.session_state.active_symbol), "EURUSD=X")
    df_chart = get_data(ticker, "1m")
    if df_chart is not None and not df_chart.empty:
        fig = go.Figure(
            data=[
                go.Candlestick(
                    x=df_chart["datetime"],
                    open=df_chart["open"],
                    high=df_chart["high"],
                    low=df_chart["low"],
                    close=df_chart["close"],
                    increasing_line_color="#089981",
                    decreasing_line_color="#f23645",
                )
            ]
        )
        fig.update_layout(
            template="plotly_dark",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            xaxis_rangeslider_visible=False,
            margin=dict(l=10, r=10, t=10, b=10),
            height=400,
        )
        st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})

with tab_stats:
    render_stats()
