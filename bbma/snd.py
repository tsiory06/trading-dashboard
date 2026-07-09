"""Zones SND (offre/demande) + moteur « zone dans zone » — fonctions pures, sans MT5.

Automatisation de la stratégie manuelle de l'utilisateur :
1. zone offre/demande détectée sur le TF contexte (M15) : base de consolidation + impulsion ;
2. le prix revient toucher la zone → on « arme » l'attente d'une confirmation ;
3. cassure de structure (BOS/CHoCH) sur le TF déclencheur (M1/M5) dans le sens de la réaction
   → signal SND, avec **SL structurel** derrière la zone (pas un SL ATR pur).

Anti-lookahead : une zone n'est active qu'après sa clôture de formation (`formed_time`) ; la
structure vient de bbma.structure (swings causaux) ; tout est décidé bougie clôturée par bougie
clôturée, jamais avec de l'information future.
"""

import numpy as np
import pandas as pd

from bbma.setups import BUY, SELL
from bbma.structure import add_structure

# Détection des zones (TF contexte, M15)
BASE_MAX_CANDLES = 3     # bougies max dans la base de consolidation
BASE_BODY_ATR = 0.5      # corps max d'une bougie de base (× ATR)
IMPULSE_ATR = 1.2        # range min de la bougie d'impulsion (× ATR)
ZONE_MAX_AGE = 200       # bougies contexte avant expiration d'une zone
ZONE_MAX_TOUCHES = 2     # nb de retours max sur une zone avant qu'elle soit « usée »

# Moteur zone-dans-zone (TF déclencheur, M1/M5)
CONFIRM_MAX_BARS = 12    # fenêtre (bougies déclencheur) pour la confirmation après un touch
SL_BUFFER_ATR = 0.25     # marge du SL structurel derrière la zone (× ATR)
BBMA_BONUS_BARS = 3      # fenêtre de la confluence bonus BBMA (grade A → A+)

DEMAND, SUPPLY = "demand", "supply"


def _tf_minutes_from_index(idx: pd.DatetimeIndex) -> int:
    """Durée d'une bougie déduite de l'index (mode des écarts, robuste aux trous week-end)."""
    if len(idx) < 2:
        return 15
    deltas = pd.Series(idx[1:]) - pd.Series(idx[:-1])
    return int(deltas.mode().iloc[0].total_seconds() // 60)


def snd_zones(df_ctx: pd.DataFrame) -> list[dict]:
    """Zones offre/demande du TF contexte : base (petits corps) + impulsion qui en sort.

    Renvoie des dicts {kind, top, bottom, formed_time, mitigated_time} ;
    `formed_time` = clôture de la bougie d'impulsion (la zone n'existe qu'à partir de là) ;
    `mitigated_time` = clôture qui traverse le côté distal, ou expiration ZONE_MAX_AGE,
    ou None si la zone est encore fraîche en fin de données.
    """
    closed = df_ctx.iloc[:-1]  # bougies clôturées uniquement
    if closed.empty or "atr" not in closed.columns:
        return []
    tf_min = _tf_minutes_from_index(closed.index)
    o = closed["open"].to_numpy()
    h = closed["high"].to_numpy()
    l = closed["low"].to_numpy()
    c = closed["close"].to_numpy()
    atr = closed["atr"].to_numpy()
    body = np.abs(c - o)
    idx = closed.index
    n = len(closed)

    zones = []
    for i in range(1, n):
        a = atr[i]
        if not np.isfinite(a) or a <= 0:
            continue
        if (h[i] - l[i]) < IMPULSE_ATR * a:
            continue  # pas une impulsion
        bullish = c[i] > o[i]

        # Base : jusqu'à BASE_MAX_CANDLES bougies précédentes à petit corps
        base = []
        j = i - 1
        while j >= 0 and len(base) < BASE_MAX_CANDLES:
            aj = atr[j] if np.isfinite(atr[j]) and atr[j] > 0 else a
            if body[j] >= BASE_BODY_ATR * aj:
                break
            base.append(j)
            j -= 1
        if not base:
            continue
        top, bottom = float(np.max(h[base])), float(np.min(l[base]))
        # L'impulsion doit clôturer AU-DELÀ de la base (départ net)
        if bullish and c[i] <= top:
            continue
        if not bullish and c[i] >= bottom:
            continue

        formed_time = idx[i] + pd.Timedelta(minutes=tf_min)  # connue à la clôture de l'impulsion
        # Mitigation : première clôture (après formation) traversant le côté distal
        mitigated_time = None
        kind = DEMAND if bullish else SUPPLY
        for k in range(i + 1, n):
            if (kind == DEMAND and c[k] < bottom) or (kind == SUPPLY and c[k] > top):
                mitigated_time = idx[k] + pd.Timedelta(minutes=tf_min)
                break
        # Expiration par âge
        expiry = formed_time + pd.Timedelta(minutes=tf_min * ZONE_MAX_AGE)
        if mitigated_time is None or expiry < mitigated_time:
            if expiry <= idx[-1]:
                mitigated_time = expiry
        zones.append({"kind": kind, "top": top, "bottom": bottom,
                      "formed_time": formed_time, "mitigated_time": mitigated_time})
    return zones


def add_snd_signals(df_trigger: pd.DataFrame, zones: list[dict]) -> pd.DataFrame:
    """Moteur « zone dans zone » sur le TF déclencheur. Ajoute :

    - snd_buy / snd_sell : prix a touché une zone active puis cassé la structure dans le sens
      de la réaction (BOS ou CHoCH en clôture) dans la fenêtre CONFIRM_MAX_BARS ;
    - snd_sl : SL structurel (distal de la zone ∓ SL_BUFFER_ATR × ATR) sur la bougie signal ;
    - bbma_bonus_buy / bbma_bonus_sell : un setup BBMA du même sens est présent sur les
      BBMA_BONUS_BARS dernières bougies (confluence bonus, grade A → A+).
    """
    df = add_structure(df_trigger)
    n = len(df)
    low = df["low"].to_numpy()
    high = df["high"].to_numpy()
    atr = df["atr"].to_numpy() if "atr" in df.columns else np.full(n, np.nan)
    break_buy = (df["bos_buy"] | df["choch_buy"]).to_numpy()
    break_sell = (df["bos_sell"] | df["choch_sell"]).to_numpy()
    times = df.index

    snd_buy = np.zeros(n, bool)
    snd_sell = np.zeros(n, bool)
    snd_sl = np.full(n, np.nan)

    for z in zones:
        armed_until = -1
        touches = 0
        was_in_zone = False
        for j in range(n):
            t = times[j]
            if t < z["formed_time"]:
                continue
            if z["mitigated_time"] is not None and t >= z["mitigated_time"]:
                break
            in_zone = low[j] <= z["top"] and high[j] >= z["bottom"]
            if in_zone and not was_in_zone and j > armed_until:
                touches += 1  # nouveau retour sur la zone
            was_in_zone = in_zone
            if touches > ZONE_MAX_TOUCHES:
                break  # zone usée
            if in_zone and touches >= 1:
                armed_until = max(armed_until, j + CONFIRM_MAX_BARS)
            if j <= armed_until and np.isfinite(atr[j]) and atr[j] > 0:
                if z["kind"] == DEMAND and break_buy[j]:
                    snd_buy[j] = True
                    snd_sl[j] = z["bottom"] - SL_BUFFER_ATR * atr[j]
                    armed_until = -1  # une entrée par touch
                elif z["kind"] == SUPPLY and break_sell[j]:
                    snd_sell[j] = True
                    snd_sl[j] = z["top"] + SL_BUFFER_ATR * atr[j]
                    armed_until = -1

    out = df
    out["snd_buy"], out["snd_sell"] = snd_buy, snd_sell
    out["snd_sl"] = snd_sl

    # Confluence bonus BBMA (colonnes de detect_setups, si présentes)
    for side, cols in ((BUY, ("reentry_buy", "csak_buy", "extreme_buy")),
                       (SELL, ("reentry_sell", "csak_sell", "extreme_sell"))):
        present = [col for col in cols if col in out.columns]
        if present:
            any_setup = out[list(present)].any(axis=1)
            bonus = any_setup.rolling(BBMA_BONUS_BARS, min_periods=1).max() > 0
        else:
            bonus = pd.Series(False, index=out.index)
        out[f"bbma_bonus_{'buy' if side == BUY else 'sell'}"] = bonus
    return out


def apply_snd(frames: dict[str, pd.DataFrame | None], context_tf: str = "M15",
              trigger_tfs: tuple[str, ...] = ("M1", "M5")) -> tuple[dict, list[dict]]:
    """Enrichit les frames déclencheurs des colonnes SND. Renvoie (frames, zones contexte)."""
    df_ctx = frames.get(context_tf)
    zones = snd_zones(df_ctx) if df_ctx is not None else []
    out = dict(frames)
    for tf in trigger_tfs:
        if out.get(tf) is not None:
            out[tf] = add_snd_signals(out[tf], zones)
    return out, zones
