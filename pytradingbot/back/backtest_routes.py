"""FastAPI route handlers for the backtest feature."""

import asyncio
from datetime import datetime
from typing import Any, Dict, List, Optional, Literal

import pandas as pd
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from pytradingbot.api import main
from pytradingbot.back import backtest
from pytradingbot.back.backtest import DEFAULT_STRATEGY
from pytradingbot.constants import LOGGER, env
from pytradingbot.pool import storage
from pytradingbot.strategies import STRATEGY_POOL

from typing import Union

# Build StrategyName from the registered pool so it never drifts from STRATEGY_POOL.
_StrategyLiterals = Literal[tuple(STRATEGY_POOL.keys())]  # type: ignore
StrategyName = Union[Literal["all"], _StrategyLiterals]


class BacktestRequest(BaseModel):
    """Request for running a backtest.

    >>> BacktestRequest

    """

    tickers: str
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    # "all" runs every strategy in the pool and returns a per-strategy summary
    # so the caller can pick the best performer (e.g. for paper trading).
    strategy: StrategyName = DEFAULT_STRATEGY


def _single_backtest(tickers: List[str], start_date: str, end_date: str, strategy: str) -> Dict[str, Any]:
    """Run backtest for ONE strategy and return a serialisable result dict."""
    df = backtest.run_backtest(tickers, start_date, end_date, strategy)
    if df.empty:
        return {
            "error": "No results found. Check tickers and date range.",
            "stats": {},
            "correlation": {},
            "bucket_perf": [],
            "signals": [],
        }

    total = len(df)
    wins, losses, still_open, win_rate = backtest.analyze_with_levels(df)
    wl_ratio = round(wins / losses, 2) if losses > 0 else None

    correlation = {}
    for d in backtest.FORWARD_DAYS:
        col = f"FWD_{d}D"
        if col in df.columns:
            corr = df["Score"].corr(df[col])
            correlation[f"{d}D"] = round(float(corr), 3) if not pd.isna(corr) else None

    bucket_perf = []
    try:
        df["ScoreBucket"] = pd.qcut(df["Score"], 5, duplicates="drop")
        for k, v in df.groupby("ScoreBucket", observed=True)["FWD_5D"].mean().items():
            label = f"{k.left:.1f} to {k.right:.1f}" if hasattr(k, "left") else str(k)
            bucket_perf.append({"bucket": label, "avg_5d_return": round(float(v), 3)})
    except Exception as error:
        LOGGER.warning(error)

    wanted_cols = [
        "Date",
        "Ticker",
        "Score",
        "TD_Signal",
        "TD_Trend",
        "YF_Signal",
        "EMA_Cross",
        "RSI",
        "Change",
        "ATR",
        "Volume",
        "Entry",
        "Stop_Loss",
        "Take_Profit",
        "Risk_Reward",
        "FWD_1D",
        "FWD_3D",
        "FWD_5D",
    ]
    available = [c for c in wanted_cols if c in df.columns]
    signals_list = []
    for _, row in df.sort_values("Score", ascending=False)[available].iterrows():
        d = {c: backtest._safe(row[c]) for c in available}
        fwd5 = d.get("FWD_5D")
        d["Result"] = "WIN" if (fwd5 is not None and fwd5 > 0) else "LOSS"
        signals_list.append(d)

    mean_change_raw = df["Change"].apply(main.normalize_change).mean()

    # Per-ticker breakdown so the UI can show which ticker scored what %
    ticker_breakdown: Dict[str, Any] = {}
    if "Ticker" in df.columns:
        grouped = df.groupby("Ticker", observed=True)
        for ticker, grp in grouped:
            top = grp.sort_values("Score", ascending=False)
            if "FWD_5D" in top.columns:
                top_row = top.iloc[0]
                ticker_breakdown[str(ticker)] = {
                    "best_score": round(float(top_row.get("Score", 0)), 1),
                    "avg_score": round(float(grp.get("Score", pd.Series([0])).mean()), 1),
                    "fwd_5d": round(float(top_row.get("FWD_5D", 0)), 3) if top_row.get("FWD_5D") is not None else None,
                    "best_date": str(top_row.get("Date", "")),
                }

    return {
        "error": None,
        "strategy": strategy,
        "stats": {
            "total_signals": total,
            "score_min": round(float(df["Score"].min()), 1),
            "score_max": round(float(df["Score"].max()), 1),
            "mean_score": round(float(df["Score"].mean()), 1),
            "mean_rsi": round(float(df["RSI"].mean()), 1),
            "mean_change": round(float(mean_change_raw), 2),
            "wins": wins,
            "losses": losses,
            "open": still_open,
            "win_rate": round(win_rate, 1),
            "wl_ratio": wl_ratio,
        },
        "correlation": correlation,
        "bucket_perf": bucket_perf,
        "signals": signals_list,
        "ticker_breakdown": ticker_breakdown,
    }


def _run_backtest_sync(tickers: List[str], start_date: str, end_date: str, strategy: str) -> Dict[str, Any]:
    """Run backtest and return a serialisable result dict.

    If strategy == "all", every strategy in STRATEGY_POOL is run and the
    results are returned under "all_strategies", sorted by win_rate desc.
    """
    if strategy == "all":
        per_strategy: Dict[str, Dict[str, Any]] = {}
        for strat_name in STRATEGY_POOL:
            per_strategy[strat_name] = _single_backtest(tickers, start_date, end_date, strat_name)
        # Sort by win_rate descending so the best strategy is first.
        ranked = sorted(
            per_strategy.items(),
            key=lambda kv: (kv[1].get("stats") or {}).get("win_rate", 0) or 0,
            reverse=True,
        )
        best_strategy, best_result = ranked[0] if ranked else (None, None)
        # Build a ticker x strategy matrix so the UI shows, for every ticker,
        # the score and forward return it received under every strategy.
        all_tickers = set()
        for res in per_strategy.values():
            for tk in (res.get("ticker_breakdown") or {}):
                all_tickers.add(tk)
        matrix: Dict[str, Dict[str, Any]] = {}
        for ticker in sorted(all_tickers):
            matrix[ticker] = {}
            for strat_name, res in per_strategy.items():
                tb = (res.get("ticker_breakdown") or {}).get(ticker)
                matrix[ticker][strat_name] = tb or {"best_score": None, "fwd_5d": None}
        return {
            "error": None,
            "strategy": "all",
            "best_strategy": best_strategy,
            "all_strategies": dict(ranked),
            "ticker_matrix": matrix,
        }
    return _single_backtest(tickers, start_date, end_date, strategy)


async def backtest_run(request: Request, body: BacktestRequest) -> JSONResponse:
    """Start a backtest run in the background."""
    if getattr(request.app.state, "backtest_running", False):
        return JSONResponse({"status": "already_running"}, status_code=409)

    tickers = [t.strip().upper() for t in body.tickers.split() if t.strip()]
    if not tickers:
        return JSONResponse({"status": "error", "error": "No tickers provided."}, status_code=400)

    start_date = body.start_date or backtest.START_DATE
    end_date = body.end_date or backtest.END_DATE
    strategy = body.strategy or backtest.DEFAULT_STRATEGY

    request.app.state.backtest_running = True
    request.app.state.backtest_result = None
    request.app.state.backtest_error = None
    request.app.state.backtest_tickers = tickers
    request.app.state.backtest_finished_at = None
    request.app.state.backtest_strategy = strategy

    async def _task() -> None:
        try:
            result = await asyncio.to_thread(_run_backtest_sync, tickers, start_date, end_date, strategy)
            request.app.state.backtest_result = result
            if result.get("error"):
                request.app.state.backtest_error = result["error"]
            else:
                ts = datetime.now(env.tz).strftime("%Y-%m-%d %H:%M:%S %Z")
                storage.save_backtest(ts, result, strategy)
                request.app.state.backtest_timestamp = ts
        except Exception as exc:
            LOGGER.error("Backtest failed: %s", exc)
            request.app.state.backtest_error = str(exc)
            request.app.state.backtest_result = None
        finally:
            request.app.state.backtest_running = False
            request.app.state.backtest_finished_at = datetime.now(env.tz).isoformat()

    asyncio.create_task(_task())
    LOGGER.info("Backtest started for tickers: %s", tickers)
    return JSONResponse({"status": "started", "tickers": tickers}, status_code=202)


async def backtest_status(request: Request) -> JSONResponse:
    """Get current backtest run status and result."""
    return JSONResponse(
        {
            "running": getattr(request.app.state, "backtest_running", False),
            "strategy": getattr(request.app.state, "backtest_strategy", None),
            "available_strategies": list(STRATEGY_POOL.keys()),
            "result": getattr(request.app.state, "backtest_result", None),
            "error": getattr(request.app.state, "backtest_error", None),
            "tickers": getattr(request.app.state, "backtest_tickers", []),
            "finished_at": getattr(request.app.state, "backtest_finished_at", None),
        }
    )


async def backtest_versions(request: Request) -> JSONResponse:
    """Return all stored backtests."""
    versions = storage.list_backtests()
    return JSONResponse(versions)


async def backtest_load(request: Request) -> JSONResponse:
    """Load a specific backtest by timestamp query param."""
    ts = request.query_params.get("timestamp")
    if not ts:
        return JSONResponse({"error": "No timestamp provided."}, status_code=400)
    data = storage.load_backtest(ts)
    if data is None:
        return JSONResponse({"error": "Backtest snapshot not found."}, status_code=404)
    return JSONResponse({"timestamp": ts, "result": data})
