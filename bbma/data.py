"""Accès aux données du terminal MT5 local (lecture seule — aucun ordre)."""

import MetaTrader5 as mt5
import pandas as pd

TIMEFRAMES = {
    "M1": mt5.TIMEFRAME_M1,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
    "H4": mt5.TIMEFRAME_H4,
    "D1": mt5.TIMEFRAME_D1,
    "W1": mt5.TIMEFRAME_W1,
}


def connect() -> bool:
    """Attache le process au terminal MT5 (le lance s'il est fermé)."""
    if mt5.terminal_info() is not None:
        return True
    return mt5.initialize()


def last_error() -> str:
    return str(mt5.last_error())


def get_candles(symbol: str, timeframe: str, count: int = 300) -> pd.DataFrame | None:
    """Dernières `count` bougies, indexées par datetime (heure serveur broker)."""
    rates = mt5.copy_rates_from_pos(symbol, TIMEFRAMES[timeframe], 0, count)
    if rates is None or len(rates) == 0:
        return None
    df = pd.DataFrame(rates)
    # Résolution ns uniforme dans tout l'app (MT5 donne des secondes -> datetime64[s], ce qui
    # crée des incompatibilités de type lors des additions de Timedelta / merge_asof).
    df["time"] = pd.to_datetime(df["time"], unit="s").astype("datetime64[ns]")
    return df.set_index("time")[["open", "high", "low", "close", "tick_volume"]]


def get_account() -> dict | None:
    info = mt5.account_info()
    return info._asdict() if info else None


def get_price(symbol: str) -> dict | None:
    tick = mt5.symbol_info_tick(symbol)
    return tick._asdict() if tick else None


def get_positions(symbol: str | None = None) -> pd.DataFrame:
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    if not positions:
        return pd.DataFrame()
    df = pd.DataFrame([p._asdict() for p in positions])
    df["type"] = df["type"].map({0: "Achat", 1: "Vente"})
    df["time"] = pd.to_datetime(df["time"], unit="s")
    return df[["ticket", "time", "type", "volume", "price_open", "sl", "tp", "price_current", "profit"]]
