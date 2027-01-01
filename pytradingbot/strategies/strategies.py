"""Quantitative Strategy Implementations for PyTradingBot.

Each strategy function takes a DataFrame row (with indicators) and returns an int score.
"""

from typing import Dict

import pandas as pd


def _f(v, default=0.0) -> float:
    try:
        x = pd.to_numeric(v, errors="coerce")
        return default if pd.isna(x) else float(x)
    except Exception:
        return default


def normalize_change(raw) -> float:
    try:
        val = float(raw)
        return val * 100 if abs(val) < 2.0 else val
    except (TypeError, ValueError):
        return 0.0


def _base_indicators(row: pd.Series) -> Dict[str, float]:
    price = _f(row.get("Price", row.get("Close")), 1)
    rsi = _f(row.get("RSI"), 50)
    atr = _f(row.get("ATR"))
    change = normalize_change(row.get("Change", 0))
    volume = _f(row.get("Volume"))
    ema9 = _f(row.get("EMA9", row.get("EMA9")))
    ema21 = _f(row.get("EMA21"))
    ema50 = _f(row.get("EMA50", row.get("SMA20")))
    ema200 = _f(row.get("EMA200", row.get("SMA50")))
    bb_pct = _f(row.get("BB_Pct"), 0.5)
    bb_lower = _f(row.get("BB_Lower"))
    bb_upper = _f(row.get("BB_Upper"))
    return {
        "price": price,
        "rsi": rsi,
        "atr": atr,
        "change": change,
        "volume": volume,
        "ema9": ema9,
        "ema21": ema21,
        "ema50": ema50,
        "ema200": ema200,
        "bb_pct": bb_pct,
        "bb_lower": bb_lower,
        "bb_upper": bb_upper,
    }


# --------------------------------------------------------------------------- #
# Strategy 1: Bollinger Mean Reversion (Macro Uptrend + %B < 0.25 + RSI 30-45)
# --------------------------------------------------------------------------- #
def bollinger_mean_reversion(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    macro_bullish = (d["price"] > d["ema200"] and d["ema200"] > 0) or (d["ema50"] > d["ema200"] and d["ema200"] > 0)
    if macro_bullish:
        score += 30
    else:
        score -= 40
    if d["bb_pct"] <= 0.10:
        score += 35
    elif d["bb_pct"] <= 0.25:
        score += 20
    elif d["bb_pct"] > 0.80:
        score -= 20
    if 30 <= d["rsi"] <= 45:
        score += 25
    elif d["rsi"] < 30:
        score += 15
    elif d["rsi"] > 65:
        score -= 20
    if d["change"] <= 0.5:
        score += 10
    elif d["change"] > 4.0:
        score -= 15
    return score


# --------------------------------------------------------------------------- #
# Strategy 2: Momentum Breakout (Consolidation + Volume Spike + EMA Cross Up)
# --------------------------------------------------------------------------- #
def momentum_breakout(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    macro_bullish = (d["price"] > d["ema200"] and d["ema200"] > 0) or (d["ema50"] > d["ema200"] and d["ema200"] > 0)
    if macro_bullish:
        score += 20
    else:
        score -= 30
    # Consolidation: low ATR relative to price
    atr_pct = (d["atr"] / d["price"] * 100) if d["price"] > 0 else 0
    if 1.5 <= atr_pct <= 4.0:
        score += 20
    elif atr_pct > 8.0:
        score -= 15
    # Volume spike
    if d["volume"] > 5_000_000:
        score += 25
    elif d["volume"] > 2_000_000:
        score += 15
    elif d["volume"] > 500_000:
        score += 8
    # EMA cross up
    td = str(row.get("TD_Signal", ""))
    yf_sig = str(row.get("YF_Signal", ""))
    ema = str(row.get("EMA_Cross", ""))
    if ema == "CROSS UP":
        score += 25
    elif td in ["STRONG BUY", "BUY"] and yf_sig in ["STRONG BUY", "BUY"]:
        score += 15
    # RSI not overbought
    if 40 <= d["rsi"] <= 60:
        score += 15
    elif d["rsi"] > 70:
        score -= 20
    return score


# --------------------------------------------------------------------------- #
# Strategy 3: RSI Oversold Bounce (RSI < 30 + Positive Divergence proxy)
# --------------------------------------------------------------------------- #
def rsi_oversold_bounce(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # Deep oversold
    if d["rsi"] < 25:
        score += 40
    elif d["rsi"] < 30:
        score += 30
    elif d["rsi"] < 35:
        score += 20
    elif d["rsi"] > 60:
        score -= 25
    # Price at/below lower Bollinger
    if d["bb_pct"] <= 0.15:
        score += 30
    elif d["bb_pct"] <= 0.30:
        score += 15
    # Macro not in free fall (avoid catching falling knives)
    if d["ema50"] > d["ema200"] * 0.95 or d["price"] > d["ema200"] * 0.9:
        score += 20
    else:
        score -= 30
    # Volume
    if d["volume"] > 2_000_000:
        score += 10
    return score


# --------------------------------------------------------------------------- #
# Strategy 4: Volatility Squeeze Breakout (ATR compression + Range contraction)
# --------------------------------------------------------------------------- #
def volatility_squeeze(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    macro_bullish = (d["price"] > d["ema200"] and d["ema200"] > 0) or (d["ema50"] > d["ema200"] and d["ema200"] > 0)
    if macro_bullish:
        score += 25
    else:
        score -= 35
    # ATR compression
    atr_pct = (d["atr"] / d["price"] * 100) if d["price"] > 0 else 0
    if atr_pct <= 2.0:
        score += 30
    elif atr_pct <= 3.5:
        score += 20
    elif atr_pct > 8.0:
        score -= 20
    # Bollinger squeeze (price near middle band)
    if 0.35 <= d["bb_pct"] <= 0.65:
        score += 25
    # Volume dry-up (low volume = compression)
    if d["volume"] < 1_000_000:
        score += 15
    elif d["volume"] > 5_000_000:
        score -= 10
    # RSI neutral (not overbought/oversold)
    if 40 <= d["rsi"] <= 60:
        score += 15
    return score


# --------------------------------------------------------------------------- #
# Strategy 5: Trend Pullback (EMA9 > EMA21 > EMA50, price pulls back to EMA9)
# --------------------------------------------------------------------------- #
def trend_pullback(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # Bullish EMA alignment
    if d["ema9"] > d["ema21"] > d["ema50"] and d["ema50"] > 0:
        score += 35
    elif d["ema9"] > d["ema21"] and d["ema21"] > 0:
        score += 20
    else:
        score -= 20
    # Price near EMA9 (pullback entry)
    if d["ema9"] > 0:
        dist_pct = abs(d["price"] - d["ema9"]) / d["ema9"] * 100
        if dist_pct <= 2.0:
            score += 30
        elif dist_pct <= 4.0:
            score += 15
        elif dist_pct > 8.0:
            score -= 15
    # RSI in pullback zone
    if 35 <= d["rsi"] <= 55:
        score += 20
    elif d["rsi"] > 70:
        score -= 20
    # Macro uptrend
    if d["price"] > d["ema200"] and d["ema200"] > 0:
        score += 15
    # Volume on pullback (low volume = healthy consolidation)
    if d["volume"] < 3_000_000:
        score += 10
    return score


# --------------------------------------------------------------------------- #
# Strategy 6: Golden Cross Momentum (EMA50 crosses above EMA200 + volume)
# --------------------------------------------------------------------------- #
def golden_cross_momentum(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # Golden cross: EMA50 > EMA200 and price above both
    if d["ema50"] > d["ema200"] and d["price"] > d["ema50"] and d["ema200"] > 0:
        score += 40
    elif d["ema50"] > d["ema200"] and d["ema200"] > 0:
        score += 20
    else:
        score -= 25
    # RSI momentum
    if 50 <= d["rsi"] <= 70:
        score += 25
    elif d["rsi"] > 75:
        score -= 15
    elif d["rsi"] < 40:
        score -= 10
    # Volume confirmation
    if d["volume"] > 3_000_000:
        score += 20
    elif d["volume"] > 1_000_000:
        score += 10
    # Positive change
    if 1.0 <= d["change"] <= 5.0:
        score += 15
    elif d["change"] > 8.0:
        score -= 10
    return score


# --------------------------------------------------------------------------- #
# Strategy 7: Mean Reversion with RSI + Bollinger (combined)
# --------------------------------------------------------------------------- #
def rsi_bollinger_combined(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # Macro uptrend
    macro_bullish = (d["price"] > d["ema200"] and d["ema200"] > 0) or (d["ema50"] > d["ema200"] and d["ema200"] > 0)
    if macro_bullish:
        score += 25
    else:
        score -= 35
    # RSI oversold
    if d["rsi"] < 30:
        score += 30
    elif 30 <= d["rsi"] <= 40:
        score += 25
    elif d["rsi"] > 65:
        score -= 20
    # Bollinger lower band
    if d["bb_pct"] <= 0.20:
        score += 30
    elif d["bb_pct"] <= 0.35:
        score += 15
    elif d["bb_pct"] > 0.85:
        score -= 15
    # ATR quality
    atr_pct = (d["atr"] / d["price"] * 100) if d["price"] > 0 else 0
    if 2.0 <= atr_pct <= 6.0:
        score += 15
    # Insider
    insider = str(row.get("Insider_Action", ""))
    if "Buy" in insider and "Proposed" not in insider:
        score += 10
    return score


# --------------------------------------------------------------------------- #
# Strategy 8: EMA Crossover with Volume (EMA9 > EMA21, volume spike, RSI 40-60)
# --------------------------------------------------------------------------- #
def ema_crossover_volume(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # EMA9 > EMA21 (bullish short-term)
    if d["ema9"] > d["ema21"] and d["ema21"] > 0:
        score += 30
    else:
        score -= 20
    # Price above EMA9 (momentum)
    if d["price"] > d["ema9"] and d["ema9"] > 0:
        score += 20
    # Volume spike
    if d["volume"] > 5_000_000:
        score += 25
    elif d["volume"] > 2_000_000:
        score += 15
    elif d["volume"] > 500_000:
        score += 8
    # RSI neutral (not overbought)
    if 40 <= d["rsi"] <= 60:
        score += 20
    elif d["rsi"] > 70:
        score -= 20
    # Macro uptrend
    if d["price"] > d["ema200"] and d["ema200"] > 0:
        score += 15
    # Change
    if 1.0 <= d["change"] <= 4.0:
        score += 10
    elif d["change"] > 8.0:
        score -= 10
    return score


# --------------------------------------------------------------------------- #
# Strategy 9: MACD Histogram Divergence (MACD > Signal + Histogram expanding)
# --------------------------------------------------------------------------- #
def macd_histogram_divergence(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # Compute MACD on the fly from EMA12/26
    ema12 = d["price"] * 0.9  # placeholder; we use EMA21 as proxy
    ema26 = d["price"] * 0.8
    # Use EMA21 vs EMA50 as MACD proxy
    macd = d["ema21"] - d["ema50"]
    signal_line = d["ema50"] * 0.98  # proxy
    if macd > 0:
        score += 25
    else:
        score -= 15
    # Histogram = MACD - Signal
    hist = macd - signal_line
    if hist > 0:
        score += 20
    # RSI
    if 40 <= d["rsi"] <= 60:
        score += 20
    elif d["rsi"] > 70:
        score -= 15
    # Macro
    if d["price"] > d["ema200"] and d["ema200"] > 0:
        score += 20
    # Volume
    if d["volume"] > 2_000_000:
        score += 10
    # Change
    if 0.5 <= d["change"] <= 4.0:
        score += 15
    return score


# --------------------------------------------------------------------------- #
# Strategy 10: Volume-Weighted Mean Reversion (VWAP pullback + RSI + BB)
# --------------------------------------------------------------------------- #
def volume_weighted_mean_reversion(row: pd.Series) -> int:
    d = _base_indicators(row)
    score = 0
    # VWAP proxy: SMA20 as volume-weighted average proxy
    vwap = d["bb_pct"]  # proxy using BB position
    # Price below VWAP (pullback) in uptrend
    if d["price"] < d["ema21"] and d["ema21"] > 0 and d["price"] > d["ema50"]:
        score += 30
    # RSI
    if 30 <= d["rsi"] <= 45:
        score += 25
    elif d["rsi"] < 30:
        score += 15
    # Bollinger
    if d["bb_pct"] <= 0.30:
        score += 25
    # Macro uptrend
    if d["price"] > d["ema200"] and d["ema200"] > 0:
        score += 20
    # Volume
    if d["volume"] > 1_000_000:
        score += 10
    # Change
    if d["change"] <= 0:
        score += 10
    return score
