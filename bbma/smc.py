"""Smart Money Concepts (SMC) — Fair Value Gaps (FVG) et Order Blocks (OB).

Fonctions pures pour détecter les empreintes institutionnelles.
"""

import numpy as np
import pandas as pd

from bbma.setups import BUY, SELL
from bbma.structure import add_structure

FVG_MAX_AGE = 200   # Nombre de bougies avant expiration d'un FVG
OB_MAX_AGE = 200    # Nombre de bougies avant expiration d'un OB
FVG_MIN_ATR = 0.3   # taille min d'un gap (× ATR) — sans plancher, les micro-gaps du gold
                    # rendent « in_smc » vrai en permanence et le grade SMC+ ne discrimine rien


def _tf_minutes_from_index(idx: pd.DatetimeIndex) -> int:
    if len(idx) < 2:
        return 15
    deltas = pd.Series(idx[1:]) - pd.Series(idx[:-1])
    return int(deltas.mode().iloc[0].total_seconds() // 60)


def fvg_zones(df: pd.DataFrame) -> list[dict]:
    """Détecte les Fair Value Gaps (FVG).
    
    Un FVG haussier (demande) apparaît quand low[i] > high[i-2]. 
    Le gap est [high[i-2], low[i]]. Formé à i.
    
    Un FVG baissier (offre) apparaît quand high[i] < low[i-2].
    Le gap est [high[i], low[i-2]]. Formé à i.
    """
    closed = df.iloc[:-1]
    if len(closed) < 3:
        return []
    
    tf_min = _tf_minutes_from_index(closed.index)
    idx = closed.index
    h = closed["high"].to_numpy()
    l = closed["low"].to_numpy()
    c = closed["close"].to_numpy()
    atr = closed["atr"].to_numpy() if "atr" in closed.columns else np.full(len(closed), np.nan)
    n = len(closed)

    zones = []

    for i in range(2, n):
        bullish_fvg = l[i] > h[i-2]
        bearish_fvg = h[i] < l[i-2]

        if bullish_fvg:
            top = l[i]
            bottom = h[i-2]
            kind = BUY
        elif bearish_fvg:
            top = l[i-2]
            bottom = h[i]
            kind = SELL
        else:
            continue

        # Filtre de taille : un gap plus petit que FVG_MIN_ATR×ATR est du bruit
        if np.isfinite(atr[i]) and atr[i] > 0 and (top - bottom) < FVG_MIN_ATR * atr[i]:
            continue
            
        formed_time = idx[i] + pd.Timedelta(minutes=tf_min)
        mitigated_time = None
        
        # Recherche de la mitigation (quand le prix traverse complètement le gap)
        for k in range(i + 1, n):
            if (kind == BUY and c[k] < bottom) or (kind == SELL and c[k] > top):
                mitigated_time = idx[k] + pd.Timedelta(minutes=tf_min)
                break
                
        expiry = formed_time + pd.Timedelta(minutes=tf_min * FVG_MAX_AGE)
        if mitigated_time is None or expiry < mitigated_time:
            if expiry <= idx[-1]:
                mitigated_time = expiry
                
        zones.append({
            "kind": kind, "top": top, "bottom": bottom,
            "formed_time": formed_time, "mitigated_time": mitigated_time
        })
        
    return zones


def ob_zones(df: pd.DataFrame) -> list[dict]:
    """Détecte les Order Blocks (OB).
    
    Un OB haussier est la dernière bougie baissière avant un Break of Structure (BOS) haussier.
    Un OB baissier est la dernière bougie haussière avant un BOS baissier.
    """
    closed = add_structure(df.iloc[:-1])
    if closed.empty:
        return []
        
    tf_min = _tf_minutes_from_index(closed.index)
    idx = closed.index
    o = closed["open"].to_numpy()
    c = closed["close"].to_numpy()
    h = closed["high"].to_numpy()
    l = closed["low"].to_numpy()
    # BOS **et** CHoCH : les order blocks de retournement (CHoCH) sont les plus significatifs
    # dans la doctrine SMC — les ignorer raterait justement les meilleurs.
    bos_buy = (closed["bos_buy"] | closed["choch_buy"]).to_numpy()
    bos_sell = (closed["bos_sell"] | closed["choch_sell"]).to_numpy()
    n = len(closed)
    
    zones = []
    
    for i in range(1, n):
        if bos_buy[i]:
            for j in range(i-1, max(-1, i-10), -1):
                if c[j] < o[j]:
                    top = h[j]
                    bottom = l[j]
                    formed_time = idx[i] + pd.Timedelta(minutes=tf_min)
                    
                    mitigated_time = None
                    for k in range(i + 1, n):
                        if c[k] < bottom:
                            mitigated_time = idx[k] + pd.Timedelta(minutes=tf_min)
                            break
                    
                    expiry = formed_time + pd.Timedelta(minutes=tf_min * OB_MAX_AGE)
                    if mitigated_time is None or expiry < mitigated_time:
                        if expiry <= idx[-1]:
                            mitigated_time = expiry
                            
                    zones.append({
                        "kind": BUY, "top": top, "bottom": bottom,
                        "formed_time": formed_time, "mitigated_time": mitigated_time
                    })
                    break 
                    
        elif bos_sell[i]:
            for j in range(i-1, max(-1, i-10), -1):
                if c[j] > o[j]:
                    top = h[j]
                    bottom = l[j]
                    formed_time = idx[i] + pd.Timedelta(minutes=tf_min)
                    
                    mitigated_time = None
                    for k in range(i + 1, n):
                        if c[k] > top:
                            mitigated_time = idx[k] + pd.Timedelta(minutes=tf_min)
                            break
                            
                    expiry = formed_time + pd.Timedelta(minutes=tf_min * OB_MAX_AGE)
                    if mitigated_time is None or expiry < mitigated_time:
                        if expiry <= idx[-1]:
                            mitigated_time = expiry
                            
                    zones.append({
                        "kind": SELL, "top": top, "bottom": bottom,
                        "formed_time": formed_time, "mitigated_time": mitigated_time
                    })
                    break
                    
    return zones
