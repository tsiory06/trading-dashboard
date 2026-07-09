"""Structure de marché — swings causaux, biais, BOS/CHoCH. Fonctions pures, sans MT5.

Causalité (anti-lookahead) : un pivot détecté avec une fenêtre de SWING_LOOKBACK bougies de
chaque côté n'est « connu » que SWING_LOOKBACK bougies après sa formation ; une cassure n'est
détectée qu'à la clôture qui casse. Indispensable pour un backtest honnête.
"""

import numpy as np
import pandas as pd

from bbma.setups import BUY, SELL

SWING_LOOKBACK = 2  # bougies de chaque côté pour confirmer un pivot (connu L bougies après)


def add_structure(df: pd.DataFrame) -> pd.DataFrame:
    """Ajoute les colonnes de structure à un DataFrame OHLC.

    Colonnes : swing_high_px / swing_low_px (dernier swing confirmé non cassé, NaN sinon),
    struct_bias (achat/vente/None), bos_buy/bos_sell (cassure dans le sens du biais),
    choch_buy/choch_sell (cassure contre le biais = retournement).

    Un niveau cassé est consommé : il faut un nouveau swing confirmé pour une nouvelle cassure.
    """
    L = SWING_LOOKBACK
    n = len(df)
    h, l, c = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()

    # Pivot si extrême strict de la fenêtre centrée [i-L, i+L] (bords = jamais pivot)
    is_sh = (df["high"] == df["high"].rolling(2 * L + 1, center=True).max()).to_numpy()
    is_sl = (df["low"] == df["low"].rolling(2 * L + 1, center=True).min()).to_numpy()

    swing_high_px = np.full(n, np.nan)
    swing_low_px = np.full(n, np.nan)
    bias = np.full(n, None, dtype=object)
    bos_buy = np.zeros(n, bool)
    bos_sell = np.zeros(n, bool)
    choch_buy = np.zeros(n, bool)
    choch_sell = np.zeros(n, bool)

    last_sh, last_sl, cur = np.nan, np.nan, None
    for j in range(n):
        k = j - L  # le pivot en k n'est confirmé (connu) qu'à la bougie j = k + L
        if k >= 0:
            if is_sh[k]:
                last_sh = h[k]
            if is_sl[k]:
                last_sl = l[k]
        if not np.isnan(last_sh) and c[j] > last_sh:  # cassure haussière en clôture
            if cur == SELL:
                choch_buy[j] = True
            else:
                bos_buy[j] = True
            cur = BUY
            last_sh = np.nan  # niveau consommé
        if not np.isnan(last_sl) and c[j] < last_sl:  # cassure baissière en clôture
            if cur == BUY:
                choch_sell[j] = True
            else:
                bos_sell[j] = True
            cur = SELL
            last_sl = np.nan
        bias[j] = cur
        swing_high_px[j] = last_sh
        swing_low_px[j] = last_sl

    out = df.copy()
    out["swing_high_px"] = swing_high_px
    out["swing_low_px"] = swing_low_px
    out["struct_bias"] = bias
    out["bos_buy"], out["bos_sell"] = bos_buy, bos_sell
    out["choch_buy"], out["choch_sell"] = choch_buy, choch_sell
    return out
