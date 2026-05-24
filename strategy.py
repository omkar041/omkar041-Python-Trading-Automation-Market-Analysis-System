# ─────────────────────────────────────────────────────────────────────────────
#  strategy.py  —  Fetch candle data + generate trade signal
#
#  This file is PURE logic. No orders, no API auth, no side effects.
#  Input  → stock security_id
#  Output → "LONG" / "SHORT" / "NO SIGNAL"
#
#  To change strategy → edit only this file. Nothing else breaks.
# ─────────────────────────────────────────────────────────────────────────────

import requests
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

import config
from login import HEADERS


# ─── CANDLE FETCH ─────────────────────────────────────────────────────────────

def get_candles(security_id: str) -> pd.DataFrame | None:
    """
    Fetches latest NUM_CANDLES candles for a stock at CANDLE_TIMEFRAME interval.

    Returns DataFrame: timestamp, open, high, low, close, volume
    Returns None on any failure.
    """
    valid_timeframes = [1, 5, 15, 25, 60]
    if config.CANDLE_TIMEFRAME not in valid_timeframes:
        print(f"❌ Invalid CANDLE_TIMEFRAME {config.CANDLE_TIMEFRAME}. Use: {valid_timeframes}")
        return None

    # Calculate date range to comfortably cover NUM_CANDLES candles
    candles_per_day = 375 // config.CANDLE_TIMEFRAME
    days_needed     = max(10, (config.NUM_CANDLES // candles_per_day) + 5)

    to_dt   = datetime.now()
    from_dt = to_dt - timedelta(days=days_needed)

    payload = {
        "securityId"      : str(security_id),
        "exchangeSegment" : "NSE_EQ",
        "instrument"      : "EQUITY",
        "interval"        : str(config.CANDLE_TIMEFRAME),
        "oi"              : False,
        "fromDate"        : from_dt.strftime("%Y-%m-%d 09:15:00"),
        "toDate"          : to_dt.strftime("%Y-%m-%d %H:%M:%S"),
    }

    try:
        r = requests.post(
            "https://api.dhan.co/v2/charts/intraday",
            json=payload,
            headers=HEADERS,
            timeout=15
        )
        if r.status_code != 200:
            print(f"❌ Candle fetch error {r.status_code}: {r.json().get('message', '')}")
            return None

        data = r.json()

        df = pd.DataFrame({
            "timestamp" : (
                pd.to_datetime(data["timestamp"], unit="s")
                  .tz_localize("UTC")
                  .tz_convert("Asia/Kolkata")
                  .tz_localize(None)
            ),
            "open"   : data["open"],
            "high"   : data["high"],
            "low"    : data["low"],
            "close"  : data["close"],
            "volume" : data["volume"],
        })

        df = df.sort_values("timestamp").tail(config.NUM_CANDLES).reset_index(drop=True)
        print(f"  📊 {len(df)} candles fetched | Security: {security_id} | {config.CANDLE_TIMEFRAME}m")
        return df

    except Exception as e:
        print(f"❌ Candle fetch exception: {e}")
        return None


# ─── INDICATOR 1: Volume Weighted Trend (VWT) ─────────────────────────────────
#
# A TradingView Pine Script indicator ported to Python. Logic:
#   - Compute VWMA (volume-weighted moving average) over VWT_VWMA_LENGTH candles.
#   - Build upper/lower bands = VWMA ± (ATR × multiplier).
#   - Trend flips BULLISH when close breaks ABOVE upper band.
#   - Trend flips BEARISH when close breaks BELOW lower band.
#   - Between bands → trend stays at its last value (stateful — matches Pine's
#     `var int` behaviour, which is why we walk forward in a for-loop instead
#     of using a vectorized comparison).

def _volume_weighted_trend(df: pd.DataFrame) -> int:
    """
    Returns trend of LATEST candle:  1 = green (bullish),  -1 = red (bearish)
    Needs at least VWT_VWMA_LENGTH candles to produce a value.
    """
    close  = df["close"]
    high   = df["high"]
    low    = df["low"]
    volume = df["volume"]
    length = config.VWT_VWMA_LENGTH
    mult   = config.VWT_ATR_MULTIPLIER

    # VWMA
    vwma = (close * volume).rolling(length).sum() / volume.rolling(length).sum()

    # IMPORTANT: This ATR uses Simple MA (rolling mean), matching Pine's
    # default ta.atr() inside this specific indicator. The Supertrend function
    # below uses RMA instead — do NOT unify them, the two indicators use
    # different ATR types in the original Pine source.
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low  - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(length).mean()

    upper_band = vwma + atr * mult
    lower_band = vwma - atr * mult

    # Walk forward maintaining state (matches Pine `var int` behaviour)
    trend_val = 0
    for i in range(len(df)):
        u = upper_band.iloc[i]
        l = lower_band.iloc[i]
        c = close.iloc[i]
        if pd.isna(u) or pd.isna(l):
            continue
        if c > u:
            trend_val = 1
        elif c < l:
            trend_val = -1

    return trend_val


# ─── INDICATOR 2: Supertrend ──────────────────────────────────────────────────

def _supertrend(df: pd.DataFrame) -> int:
    """
    Returns trend of LATEST candle:  1 = green (uptrend),  -1 = red (downtrend)
    Replicates TradingView ta.supertrend() exactly.
    """
    close  = df["close"]
    high   = df["high"]
    low    = df["low"]
    period = config.ST_ATR_PERIOD
    factor = config.ST_FACTOR

    # Pine's ta.supertrend() uses RMA (Wilder's smoothing) for ATR, not SMA.
    # RMA in Pine = EWM with alpha=1/period, adjust=False. Any deviation here
    # will produce subtly different flips vs TradingView and break backtests.
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low  - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()

    hl2         = (high + low) / 2
    basic_upper = hl2 + factor * atr
    basic_lower = hl2 - factor * atr

    final_upper = basic_upper.copy()
    final_lower = basic_lower.copy()

    # Pine starts with direction = 1 (downtrend) on first bar
    direction = 1

    for i in range(1, len(df)):
        prev_fu = final_upper.iloc[i - 1]
        prev_fl = final_lower.iloc[i - 1]
        prev_c  = close.iloc[i - 1]
        curr_c  = close.iloc[i]
        bu      = basic_upper.iloc[i]
        bl      = basic_lower.iloc[i]

        final_upper.iloc[i] = bu if (bu < prev_fu or prev_c > prev_fu) else prev_fu
        final_lower.iloc[i] = bl if (bl > prev_fl or prev_c < prev_fl) else prev_fl

        if direction == 1 and curr_c > final_upper.iloc[i]:
            direction = -1   # flip to uptrend (green)
        elif direction == -1 and curr_c < final_lower.iloc[i]:
            direction = 1    # flip to downtrend (red)

    # Pine: direction < 0 → uptrend → return 1
    #       direction > 0 → downtrend → return -1
    return 1 if direction == -1 else -1


# ─── MAIN PUBLIC FUNCTION ─────────────────────────────────────────────────────

def get_signal(security_id: str) -> tuple[str, float | None]:
    """
    Fetches candles for a stock and returns its trade signal.

    Returns:
        ("LONG",      entry_ltp)   — both indicators bullish
        ("SHORT",     entry_ltp)   — both indicators bearish
        ("NO SIGNAL", None)        — indicators disagree OR candle fetch failed
    """
    df = get_candles(security_id)

    if df is None or len(df) < config.VWT_VWMA_LENGTH:
        print(f"  ⚠️  Not enough candles for signal on {security_id}")
        return "NO SIGNAL", None

    vwt = _volume_weighted_trend(df)
    st  = _supertrend(df)

    entry_ltp = float(df["close"].iloc[-1])   # latest close as reference price

    # Both indicators MUST agree. When they disagree (one bullish + one
    # bearish) it usually means chop / transition — historically the worst
    # setups. Waiting for confluence filters out most false signals.
    if vwt == 1 and st == 1:
        return "LONG", entry_ltp
    elif vwt == -1 and st == -1:
        return "SHORT", entry_ltp
    else:
        return "NO SIGNAL", None


# ─── STANDALONE TEST ──────────────────────────────────────────────────────────

if __name__ == "__main__":
    test_id = "14255"   # replace with any valid security_id
    signal, ltp = get_signal(test_id)
    print(f"\nSignal: {signal}  |  LTP: {ltp}")