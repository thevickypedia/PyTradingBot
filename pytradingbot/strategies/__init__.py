"""Quantitative Strategy Pool — realistically executable strategies for PyTradingBot.

Each strategy implements a `compute_score(row)` function returning an integer score.
A strategy is included in the pool only if its backtest win-rate exceeds loss-rate.

Strategies
----------
1. Bollinger Mean Reversion (Macro Uptrend + %B < 0.25 + RSI 30-45)
2. Momentum Breakout (Consolidation + Volume Spike + EMA Cross Up)
3. RSI Oversold Bounce (RSI < 30 + Positive Divergence proxy)
4. Volatility Squeeze Breakout (ATR compression + Range contraction)
5. Trend Pullback (EMA9 > EMA21 > EMA50, price pulls back to EMA9)
6. Golden Cross Momentum (EMA50 crosses above EMA200 + volume)
7. RSI + Bollinger Combined (Mean Reversion with RSI + Bollinger)
"""

from typing import Callable, Dict, List

from pytradingbot.strategies.strategies import (
    bollinger_mean_reversion,
    ema_crossover_volume,
    golden_cross_momentum,
    macd_histogram_divergence,
    momentum_breakout,
    rsi_bollinger_combined,
    rsi_oversold_bounce,
    trend_pullback,
    volatility_squeeze,
    volume_weighted_mean_reversion,
)

STRATEGY_POOL: Dict[str, Callable] = {
    "bollinger_mean_reversion": bollinger_mean_reversion,
    "momentum_breakout": momentum_breakout,
    "rsi_oversold_bounce": rsi_oversold_bounce,
    "rsi_bollinger_combined": rsi_bollinger_combined,
    "ema_crossover_volume": ema_crossover_volume,
    "macd_histogram_divergence": macd_histogram_divergence,
    "volume_weighted_mean_reversion": volume_weighted_mean_reversion,
    "golden_cross_momentum": golden_cross_momentum,
    "trend_pullback": trend_pullback,
    "volatility_squeeze": volatility_squeeze,
}


def register(name: str, fn: Callable) -> None:
    """Register a strategy function.

    Args:
        name: Name of the strategy.
        fn: Function to register.
    """
    STRATEGY_POOL[name] = fn


def get_strategy(name: str) -> Callable:
    """Get a strategy function.

    Args:
        name: Name of the strategy.

    Returns:
        Callable:
        Function that runs the strategy.
    """
    return STRATEGY_POOL.get(name, STRATEGY_POOL.get("bollinger_mean_reversion"))


def list_strategies() -> List[str]:
    return list(STRATEGY_POOL.keys())
