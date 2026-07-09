"""Indicateurs BBMA — fonctions pures pandas, sans dépendance MT5."""

import numpy as np
import pandas as pd

BB_PERIOD = 20
BB_MULT = 2.0
EMA_TREND_PERIOD = 50
MA_FAST = 5
MA_SLOW = 10
ATR_PERIOD = 14


def wma(series: pd.Series, period: int) -> pd.Series:
    """Moyenne mobile pondérée linéairement (poids 1..n)."""
    weights = np.arange(1, period + 1, dtype=float)
    return series.rolling(period).apply(
        lambda x: np.dot(x, weights) / weights.sum(), raw=True
    )


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def bollinger(close: pd.Series, period: int = BB_PERIOD, mult: float = BB_MULT):
    mid = close.rolling(period).mean()
    std = close.rolling(period).std(ddof=0)
    return mid + mult * std, mid, mid - mult * std


def atr(df: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    """Average True Range lissé façon Wilder (sert à dimensionner SL/TP en scalp)."""
    prev_close = df["close"].shift(1)
    true_range = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False).mean()


def compute_bbma(df: pd.DataFrame) -> pd.DataFrame:
    """Ajoute les colonnes BBMA à un DataFrame OHLC (open/high/low/close).

    Colonnes ajoutées : bb_up, bb_mid, bb_low, ema50,
    ma5_high, ma10_high (WMA sur les hauts), ma5_low, ma10_low (WMA sur les bas), atr.
    """
    out = df.copy()
    out["bb_up"], out["bb_mid"], out["bb_low"] = bollinger(out["close"])
    out["ema50"] = ema(out["close"], EMA_TREND_PERIOD)
    out["ma5_high"] = wma(out["high"], MA_FAST)
    out["ma10_high"] = wma(out["high"], MA_SLOW)
    out["ma5_low"] = wma(out["low"], MA_FAST)
    out["ma10_low"] = wma(out["low"], MA_SLOW)
    out["atr"] = atr(out)
    return out
