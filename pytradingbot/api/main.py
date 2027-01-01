import math
from collections.abc import Generator
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
from finvizfinance.quote import finvizfinance
from finvizfinance.screener.overview import Overview
from finvizfinance.screener.technical import Technical
from jinja2 import Environment, FileSystemLoader, select_autoescape

from pytradingbot.constants import LOGGER, config, env
from pytradingbot.pool import resilience, tickers
from pytradingbot.strategies import STRATEGY_POOL

FILTERED_COLUMNS = [
    "Source",
    "Ticker",
    "Price",
    "Change",
    "Volume",
    "RSI",
    "ATR",
    "TD_Signal",
    "TD_Trend",
    "YF_Signal",
    "EMA_Cross",
    "Score",
    "Latest_News",
    "Insider_Action",
]

# TODO: Move this to module level
#   Most functions can become asynchronous
# Jinja2 environment — points at pytradingbot/templates/
jinja_env = Environment(
    loader=FileSystemLoader(str(config.TEMPLATES_DIR)),
    autoescape=select_autoescape([]),  # HTML handled by template itself
    keep_trailing_newline=True,
)


def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Compute ATR using Wilder's True Range smoothing (ewm com=period-1).

    Matches the Finviz ATR display more closely than span-based ewm.
    """
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(com=period - 1, adjust=False).mean()


def normalize_change(raw: float) -> float:
    """Normalize Change value to percentage regardless of source.

    Finviz returns decimal (0.23 = 23%).
    Backtest / yfinance returns real % (2.3 = 2.3%).
    Threshold of 2.0 safely separates the two without false positives
    since a 200% daily move is essentially impossible on liquid stocks.
    """
    try:
        val = float(raw)
        return val * 100 if abs(val) < 2.0 else val
    except (TypeError, ValueError):
        return 0.0


def enrich_ticker(ticker: str) -> pd.Series:
    """Enrich ticker with latest news and insider action.

    Args:
        ticker: Ticker to enrich.

    Returns:
        pd.Series: Series with latest news and insider action.
    """
    stock = resilience.safe_call(lambda: finvizfinance(ticker))
    news = resilience.safe_call(stock.ticker_news) if stock else None
    insider = resilience.safe_call(stock.ticker_inside_trader) if stock else None
    return pd.Series(
        {
            "Latest_News": resilience.first_value(news, ["Title", "Headline"], "No news"),
            "Insider_Action": resilience.first_value(insider, ["Transaction", "Type"], "No insider data"),
        }
    )


def get_candle_signal(ticker: str | None = None, df: pd.DataFrame | None = None) -> pd.Series:
    """Uses yfinance 5min candles for full signal analysis.

    See Also:
        Technical Analysis - EMA Crossover: Strategy based on short-term vs long-term EMA crossovers.
        Candlestick Analysis: Price action method using OHLC data to determine trend and momentum.
        Volume Analysis: Confirms strength of price moves using volume spikes.

    Args:
        ticker: Ticker symbol to download data for.
        df: Pre-built DataFrame to use instead of downloading.

    Returns:
        pd.Series: TD_Signal, TD_Trend, YF_Signal, EMA_Cross.
    """
    try:
        if df is None or df.empty:
            assert ticker is not None, "No ticker provided."
            df = resilience.fetch_ohlcv(ticker, period="1d", interval="5m")
        else:
            df = resilience.clean_ohlcv(df)

        # Need at least 3 rows for meaningful comparison
        if len(df) < 3:
            return pd.Series(
                {"TD_Signal": "No data", "TD_Trend": "Unknown", "YF_Signal": "No data", "EMA_Cross": "Unknown"}
            )

        # ---- Candle Direction Analysis (last 5 candles) ----
        window = df.tail(5)
        close = window["Close"].values.astype(float)
        open_ = window["Open"].values.astype(float)
        high = window["High"].values.astype(float)
        low = window["Low"].values.astype(float)

        bullish = close > open_
        bullish_count = int(np.sum(bullish))

        higher_high = float(high[-1]) > float(high[-2])
        higher_low = float(low[-1]) > float(low[-2])

        # ---- TD Signal ----
        if bullish_count >= 4 and higher_high and higher_low:
            td_signal = "STRONG BUY"
        elif bullish_count >= 3 and higher_high:
            td_signal = "BUY"
        elif bullish_count <= 1:
            td_signal = "SELL"
        elif bullish_count == 2:
            td_signal = "WEAK - WAIT"
        else:
            td_signal = "NEUTRAL"

        if higher_high and higher_low:
            td_trend = "UPTREND"
        elif not higher_high and not higher_low:
            td_trend = "DOWNTREND"
        else:
            td_trend = "SIDEWAYS"

        # ---- EMA Crossover Analysis (full df for accurate EMA) ----
        df = df.copy()
        df["EMA9"] = df["Close"].ewm(span=9, adjust=False).mean()
        df["EMA21"] = df["Close"].ewm(span=21, adjust=False).mean()

        last_ema9 = float(df["EMA9"].iloc[-1])
        last_ema21 = float(df["EMA21"].iloc[-1])
        prev_ema9 = float(df["EMA9"].iloc[-2])
        prev_ema21 = float(df["EMA21"].iloc[-2])
        last_volume = float(df["Volume"].iloc[-1])
        avg_volume = float(df["Volume"].mean())

        ema_cross_up = prev_ema9 < prev_ema21 and last_ema9 > last_ema21
        ema_cross_down = prev_ema9 > prev_ema21 and last_ema9 < last_ema21
        ema_above = last_ema9 > last_ema21
        volume_spike = last_volume > avg_volume * 1.5

        if ema_cross_up and volume_spike:
            yf_signal = "STRONG BUY"
        elif ema_above and volume_spike:
            yf_signal = "BUY"
        elif ema_cross_down:
            yf_signal = "SELL"
        elif not ema_above:
            yf_signal = "WEAK - WAIT"
        else:
            yf_signal = "NEUTRAL"

        ema_cross = "CROSS UP" if ema_cross_up else "CROSS DOWN" if ema_cross_down else "NO CROSS"

        return pd.Series({"TD_Signal": td_signal, "TD_Trend": td_trend, "YF_Signal": yf_signal, "EMA_Cross": ema_cross})

    except Exception as e:
        LOGGER.error(f"Error fetching candle data for {ticker}: {e}")
        return pd.Series({"TD_Signal": "Error", "TD_Trend": "Error", "YF_Signal": "Error", "EMA_Cross": "Error"})


def _f(v, default=0.0) -> float:
    x = pd.to_numeric(v, errors="coerce")
    return default if pd.isna(x) else float(x)


def compute_trade_levels(row: pd.Series) -> pd.Series:
    """Compute entry, stop loss and take profit based on ATR.

    Uses 1.5x ATR stop and 3x ATR target = 2:1 risk reward minimum.

    Args:
        row: DataFrame row with Price and ATR columns.

    Returns:
        pd.Series: Entry, Stop_Loss, Take_Profit, Risk_Reward.
    """
    # compute_trade_levels
    price = _f(row.get("Price", row.get("Close")))
    atr = _f(row.get("ATR"))

    if price == 0 or atr == 0:
        return pd.Series({"Entry": price, "Stop_Loss": None, "Take_Profit": None, "Risk_Reward": None})

    stop_loss = round(max(price * 0.85, price - (1.5 * atr)), 2)
    take_profit = round(price + (3.0 * atr), 2)
    risk = price - stop_loss
    reward = take_profit - price
    risk_reward = round(reward / risk, 2) if risk > 0 else 0.0

    return pd.Series({"Entry": price, "Stop_Loss": stop_loss, "Take_Profit": take_profit, "Risk_Reward": risk_reward})


def score_stock(row: pd.Series, strategy: str = "bollinger_mean_reversion") -> int:
    """Score a stock using the selected quantitative strategy.

    Delegates to the STRATEGY_POOL registry. Each strategy implements a
    `compute_score(row)` function returning an integer score.

    Args:
        row: DataFrame row with all enriched columns.
        strategy: Name of the strategy to use from STRATEGY_POOL.

    Returns:
        int: Score representing the stock's technical signals.
    """
    fn = STRATEGY_POOL.get(strategy)
    if fn is None:
        LOGGER.warning("Unknown strategy %r, falling back to bollinger_mean_reversion", strategy)
        fn = STRATEGY_POOL["bollinger_mean_reversion"]
    return int(fn(row))


def get_signals(df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, bool]:
    """Derive strong buy/sell signals from the enriched dataframe.

    Falls back to top/bottom 2 scored stocks if no strong signals exist.

    Args:
        df: Enriched DataFrame with Score column.

    Returns:
        Tuple[pd.DataFrame, pd.DataFrame, bool]:
        strong_buy df, strong_sell df, and fallback flag (True = fallback used).
    """
    strong_buy = df[
        (df["TD_Signal"] == "STRONG BUY")
        & (df["YF_Signal"].isin(["STRONG BUY", "BUY"]))
        & (df["TD_Trend"] == "UPTREND")
        & (df["EMA_Cross"] == "CROSS UP")
        & (df["RSI"].between(45, 65))
        & (df["Score"] >= 60)
        & (~df["Insider_Action"].str.contains("Sale", na=False))
    ]

    strong_sell = df[
        (df["TD_Signal"] == "SELL")
        & (df["YF_Signal"].isin(["SELL", "WEAK - WAIT"]))
        & (df["TD_Trend"] == "DOWNTREND")
        & (df["EMA_Cross"] == "CROSS DOWN")
        & (df["RSI"] > 65)
        & (df["Score"] < 30)
    ]

    if strong_buy.empty and strong_sell.empty:
        return df.nlargest(2, "Score"), df.nsmallest(2, "Score"), True

    return strong_buy, strong_sell, False


def jsonify_scan_data(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """Convert dataframe to JSON-safe list of dicts with NaN replaced by None.

    Args:
        df: Enriched DataFrame.

    Returns:
        List[Dict[str, Any]]: JSON-safe records.
    """
    records = df.to_dict(orient="records")

    def _clean(v):
        try:
            return None if (isinstance(v, float) and math.isnan(v)) else v
        except (TypeError, ValueError):
            return v

    return [{str(k): _clean(v) for k, v in row.items()} for row in records]


def custom_tickers_builder(ticker_list: List[str]) -> Generator[Dict[str, Any], None, None]:
    """Generate base metrics for manually tracked tickers via yfinance.

    Uses 2-day daily history to compute Change, RSI approximation, and ATR.

    Args:
        ticker_list: List of ticker symbols.

    Yields:
        Dict[str, Any]: Metric dict per ticker.
    """
    for ticker in ticker_list:
        price, change, volume, rsi, atr = "N/A", "N/A", "N/A", "N/A", "N/A"
        try:
            hist = resilience.fetch_ohlcv(ticker, history=True, period="30d", interval="1d")

            if hist.empty or len(hist) < 2:
                continue

            latest = hist.iloc[-1]
            prev = hist.iloc[-2]

            price = float(latest["Close"])
            change = ((float(latest["Close"]) - float(prev["Close"])) / float(prev["Close"])) * 100
            volume = float(latest["Volume"])
            atr = float(compute_atr(hist).iloc[-1])

            # Proper RSI-14 requires 14 periods minimum
            if len(hist) >= 15:
                delta = hist["Close"].diff()
                gain = delta.clip(lower=0).rolling(14).mean()
                loss = -delta.clip(upper=0).rolling(14).mean()
                rs = gain / loss
                rsi_val = 100 - (100 / (1 + rs.iloc[-1]))
                rsi = float(rsi_val) if not math.isnan(float(rsi_val)) else 50.0
            else:
                rsi = 50.0

            yield {
                "Ticker": ticker,
                "Price": price,
                "Change": change,
                "Volume": volume,
                "RSI": rsi,
                "ATR": atr,
            }
        except Exception as err:
            LOGGER.error(f"Error fetching base data for custom {ticker}: {err}")
            yield {
                "Ticker": ticker,
                "Price": price,
                "Change": change,
                "Volume": volume,
                "RSI": rsi,
                "ATR": atr,
            }


@resilience.retry(times=3, delay=2, default=pd.DataFrame)
def _screen(cls, filters):
    s = cls()
    s.set_filter(filters_dict=filters)
    return s.screener_view()


def builder(
    filepath: str | None = None,
    filters: dict | None = None,
    use_template: bool = True,
    strategy: str = "bollinger_mean_reversion",
) -> pd.DataFrame:
    """Build enriched trading signal dataframe from Finviz scan + custom tickers.

    Args:
        filepath: Optional path to save output (.csv, .xlsx, .json, .html).
        filters: Finviz filter dict. Falls back to config.DEFAULT_FILTERS.
        use_template: Boolean to use Jinja2 template for output.

    Returns:
        pd.DataFrame: Enriched, scored, and trade-leveled DataFrame.
    """
    _filters = filters or config.DEFAULT_FILTERS
    LOGGER.info(f"Starting scan with filters: {_filters}")

    scan_df = _screen(Overview, _filters)
    if scan_df is None or scan_df.empty:
        LOGGER.warning("Overview screener returned no results — check filter values: %s", _filters)
        return pd.DataFrame(columns=FILTERED_COLUMNS)
    scan_df = resilience.rename_aliases(scan_df, resilience.FINVIZ_OVERVIEW)
    if scan_df["Ticker"].isna().all():
        LOGGER.error("Finviz overview has no ticker column — aborting scan")
        return pd.DataFrame(columns=FILTERED_COLUMNS)

    tech_cols = [c for c in resilience.FINVIZ_TECHNICAL if c != "Ticker"]
    tech_df = _screen(Technical, _filters)
    if tech_df is None or tech_df.empty:  # recover: continue with overview only
        LOGGER.warning("Technical screener unavailable — continuing without it")
        merged_df = scan_df.assign(**{c: np.nan for c in tech_cols})
    else:
        tech_df = resilience.rename_aliases(tech_df, resilience.FINVIZ_TECHNICAL)
        merged_df = scan_df.merge(tech_df[["Ticker"] + tech_cols], on="Ticker", how="left")

    enriched = merged_df["Ticker"].apply(enrich_ticker)
    merged_df: pd.DataFrame = pd.concat([merged_df, enriched], axis=1)

    signals = merged_df["Ticker"].apply(get_candle_signal)
    merged_df = pd.concat([merged_df, signals], axis=1)

    for col in ("Price", "Change", "Volume", "ATR", "RSI"):
        merged_df[col] = resilience.num(merged_df[col])

    merged_df = merged_df[merged_df["RSI"].isna() | (merged_df["RSI"] < 70)]
    merged_df["Score"] = merged_df.apply(lambda row: score_stock(row, strategy), axis=1)
    merged_df["Source"] = "Finviz"

    # Custom tickers not already in scan
    custom_tickers = [t for t in tickers.ticker_manager.get_all() if t not in set(merged_df["Ticker"].astype(str))]
    custom_df = pd.DataFrame(list(custom_tickers_builder(custom_tickers)))

    if not custom_df.empty:
        LOGGER.info(f"Processing {len(custom_df)} custom tickers")
        enriched = custom_df["Ticker"].apply(enrich_ticker)
        custom_df = pd.concat([custom_df, enriched], axis=1)
        signals = custom_df["Ticker"].apply(get_candle_signal)
        custom_df = pd.concat([custom_df, signals], axis=1)
        custom_df["Score"] = custom_df.apply(score_stock, axis=1)
        custom_df["Source"] = "Manual"
        # Add missing columns as NaN so concat doesn't fail
        for col in FILTERED_COLUMNS:
            if col not in custom_df.columns:
                custom_df[col] = None
        custom_df = custom_df[FILTERED_COLUMNS]

    filtered_df = merged_df.reindex(columns=FILTERED_COLUMNS)
    final_df = pd.concat([filtered_df, custom_df], ignore_index=True) if not custom_df.empty else filtered_df
    final_df = final_df.drop_duplicates(subset=["Ticker"])

    # Compute and attach trade levels
    trade_levels = final_df.apply(compute_trade_levels, axis=1)
    final_df = pd.concat([final_df, trade_levels], axis=1)

    # Only keep trades with acceptable risk/reward
    final_df = final_df[final_df["Risk_Reward"] >= 2.0]
    final_df = final_df.sort_values("Score", ascending=False).reset_index(drop=True)

    if filepath:
        ext = filepath.split(".")[-1]
        match ext:
            case "csv":
                final_df.to_csv(filepath, index=False)
            case "xlsx":
                final_df.to_excel(filepath, index=False)
            case "json":
                final_df.to_json(filepath, orient="records", lines=True)
            case "html":
                if use_template:
                    # ── Render ──────────────────────────────────────────────────────────────
                    template = jinja_env.get_template("main.html")
                    html = template.render(
                        RAW_DATA=final_df.to_json(orient="records"),
                        ticker_hyperlink_template=env.ticker_hyperlink_template,
                    )
                    with open(filepath, "w") as fh:
                        fh.write(html)
                else:
                    final_df.to_html(filepath, index=False)
            case _:
                raise ValueError(f"Unsupported file format: .{ext}. Use .csv, .xlsx, .json, or .html")

    return final_df


if __name__ == "__main__":
    pd.set_option("display.max_columns", None)
    pd.set_option("display.max_rows", None)
    print(builder(filepath="main.html"))
