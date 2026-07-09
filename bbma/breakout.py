"""Breakout & Retest (« Zone Noire » / « Zone Rouge ») — setup Retest, fonctions pures.

Stratégie (spécification utilisateur), évaluée à chaque clôture :
1. Déclencheur : BOS au-dessus du dernier lower-high (via bbma.structure) OU cassure en
   clôture d'une trendline reliant les 2 derniers pivots confirmés. Sans déclencheur, aucun
   calcul (évaluation paresseuse — pas de lag en M1).
2. Scan rétroactif ≤ LOOKBACK bougies : un range compressé (Zone Noire, σ des clôtures
   < alpha×ATR, borne touchée ≥ N fois), puis une impulsion durable (anti-spike : ≥ 10
   bougies, majorité de corps directionnels, pente OLS, extraction nette).
3. Confluence : le creux/sommet récent (Zone Rouge) s'aligne avec la borne du range →
   breakout-retest prouvé → signal, SL structurel derrière la Zone Rouge.

No-repaint : pivots causaux (décalés), trendline sur pivots confirmés, scan strictement
passé, décision en clôture. Recalculer sur un historique tronqué donne les mêmes signaux.
"""

import numpy as np
import pandas as pd

from bbma.setups import BUY, SELL
from bbma.structure import SWING_LOOKBACK, add_structure

LOOKBACK = 50            # fenêtre du scan rétroactif (bougies)
RANGE_MIN_BARS = 12      # taille du range (Zone Noire)
RANGE_ALPHA_ATR = 0.6    # compression : σ(clôtures) < alpha × ATR
TOUCH_TOL_ATR = 0.3      # tolérance d'une « touche » de la borne (× ATR)
RANGE_MIN_TOUCHES = 2    # touches min de la borne du range
RANGE_END_MIN_AGE = 15   # la fin du range doit dater d'au moins N bougies
IMPULSE_MIN_BARS = 10    # longueur min de l'impulsion (anti-spike)
IMPULSE_BODY_MAJ = 0.6   # part min de corps directionnels dans l'impulsion
EXTRACT_ATR = 1.0        # extraction min au-delà de la borne (× ATR)
RED_LOOKBACK = 10        # fenêtre du creux/sommet Zone Rouge (et cooldown entre signaux)
ALIGN_TOL_ATR = 0.5      # tolérance d'alignement Zone Rouge ↔ borne du range (× ATR)
SL_BUFFER_ATR = 0.25     # marge du SL structurel (× ATR)
USE_TRENDLINE = True     # Option B : cassure de trendline comme déclencheur

BRT_TFS = ("M1",)        # timeframes où la stratégie s'applique (spec : M1)


def _trendline_break(c: np.ndarray, pivots: list[tuple[int, float]], j: int, upward: bool) -> bool:
    """Cassure en clôture de la droite des 2 derniers pivots confirmés.

    Achat (`upward`) : sommets descendants cassés vers le haut ; vente : creux ascendants
    cassés vers le bas. Cross-over exigé (la clôture précédente était de l'autre côté).
    """
    if len(pivots) < 2 or j < 1:
        return False
    (i1, p1), (i2, p2) = pivots[-2], pivots[-1]
    if upward and p2 >= p1:        # il faut des sommets descendants
        return False
    if not upward and p2 <= p1:    # il faut des creux ascendants
        return False
    slope = (p2 - p1) / (i2 - i1)
    line_now = p2 + slope * (j - i2)
    line_prev = p2 + slope * (j - 1 - i2)
    if upward:
        return c[j] > line_now and c[j - 1] <= line_prev
    return c[j] < line_now and c[j - 1] >= line_prev


def _zone_rects(idx, s, e, top, bottom, j, red_bottom, red_top, direction):
    """Rectangles Zone Noire (range) + Zone Rouge (retest) pour le chart."""
    return [
        {"kind": "range", "direction": direction, "top": top, "bottom": bottom,
         "start": idx[s], "end": idx[e]},
        {"kind": "retest", "direction": direction, "top": red_top, "bottom": red_bottom,
         "start": idx[j - RED_LOOKBACK + 1], "end": idx[j]},
    ]


def add_breakout_retest(df_in: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Ajoute brt_buy / brt_sell / brt_sl et renvoie (df, rectangles Zone Noire/Rouge)."""
    df = add_structure(df_in)
    n = len(df)
    o = df["open"].to_numpy()
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    c = df["close"].to_numpy()
    atr = df["atr"].to_numpy() if "atr" in df.columns else np.full(n, np.nan)
    green, red = c > o, c < o

    # σ roulante des clôtures : précalcul O(n), consulté en O(1) par candidat de range
    roll_std = pd.Series(c).rolling(RANGE_MIN_BARS).std(ddof=0).to_numpy()

    break_buy = (df["bos_buy"] | df["choch_buy"]).to_numpy()
    break_sell = (df["bos_sell"] | df["choch_sell"]).to_numpy()

    # Pivots confirmés (mêmes règles causales que structure.py) pour la trendline
    L = SWING_LOOKBACK
    is_sh = (df["high"] == df["high"].rolling(2 * L + 1, center=True).max()).to_numpy()
    is_sl = (df["low"] == df["low"].rolling(2 * L + 1, center=True).min()).to_numpy()

    brt_buy = np.zeros(n, bool)
    brt_sell = np.zeros(n, bool)
    brt_sl = np.full(n, np.nan)
    zones: list[dict] = []
    last_sig = {BUY: -10 ** 9, SELL: -10 ** 9}
    piv_h: list[tuple[int, float]] = []   # pivots hauts confirmés (index, prix)
    piv_l: list[tuple[int, float]] = []

    def find_range(j, a, bullish):
        """Zone Noire la plus récente dont la fin date d'au moins RANGE_END_MIN_AGE bougies."""
        for e in range(j - RANGE_END_MIN_AGE, j - LOOKBACK + RANGE_MIN_BARS - 1, -1):
            if e < RANGE_MIN_BARS - 1:
                break
            if not np.isfinite(roll_std[e]) or roll_std[e] >= RANGE_ALPHA_ATR * a:
                continue
            s = e - RANGE_MIN_BARS + 1
            seg_h, seg_l = h[s:e + 1], l[s:e + 1]
            if bullish:
                top = float(seg_h.max())
                if int((seg_h >= top - TOUCH_TOL_ATR * a).sum()) >= RANGE_MIN_TOUCHES:
                    return s, e, top, float(seg_l.min())
            else:
                bottom = float(seg_l.min())
                if int((seg_l <= bottom + TOUCH_TOL_ATR * a).sum()) >= RANGE_MIN_TOUCHES:
                    return s, e, float(seg_h.max()), bottom
        return None

    def impulse_ok(s_imp, e_imp, level, a, bullish):
        """Impulsion durable entre le range et T-1 : anti-spike + direction + extraction."""
        k = e_imp - s_imp + 1
        if k < IMPULSE_MIN_BARS:
            return False
        seg_c = c[s_imp:e_imp + 1]
        slope = np.polyfit(np.arange(k), seg_c, 1)[0]
        if bullish:
            return (green[s_imp:e_imp + 1].mean() >= IMPULSE_BODY_MAJ
                    and slope > 0 and seg_c.max() >= level + EXTRACT_ATR * a)
        return (red[s_imp:e_imp + 1].mean() >= IMPULSE_BODY_MAJ
                and slope < 0 and seg_c.min() <= level - EXTRACT_ATR * a)

    for j in range(n):
        k = j - L  # pivot confirmé avec L bougies de retard (causal)
        if k >= 0:
            if is_sh[k]:
                piv_h.append((k, h[k]))
            if is_sl[k]:
                piv_l.append((k, l[k]))
        if j < LOOKBACK:
            continue
        a = atr[j]
        if not np.isfinite(a) or a <= 0:
            continue

        # ÉTAPE 1 — déclencheur ; sans lui, on s'arrête là (aucun scan)
        trig_buy = break_buy[j] or (USE_TRENDLINE and _trendline_break(c, piv_h, j, upward=True))
        trig_sell = break_sell[j] or (USE_TRENDLINE and _trendline_break(c, piv_l, j, upward=False))

        if trig_buy and j - last_sig[BUY] > RED_LOOKBACK:
            rng = find_range(j, a, bullish=True)          # ÉTAPE 2 — Zone Noire
            if rng:
                s, e, top, bottom = rng
                red_low = float(l[j - RED_LOOKBACK + 1:j + 1].min())  # Zone Rouge
                if (impulse_ok(e + 1, j - 1, top, a, True)            # impulsion durable
                        and abs(red_low - top) <= ALIGN_TOL_ATR * a):  # ÉTAPE 3 — confluence
                    brt_buy[j] = True
                    brt_sl[j] = red_low - SL_BUFFER_ATR * a
                    last_sig[BUY] = j
                    zones += _zone_rects(df.index, s, e, top, bottom, j, red_low, top, BUY)

        if trig_sell and j - last_sig[SELL] > RED_LOOKBACK:
            rng = find_range(j, a, bullish=False)
            if rng:
                s, e, top, bottom = rng
                red_high = float(h[j - RED_LOOKBACK + 1:j + 1].max())
                if (impulse_ok(e + 1, j - 1, bottom, a, False)
                        and abs(red_high - bottom) <= ALIGN_TOL_ATR * a):
                    brt_sell[j] = True
                    brt_sl[j] = red_high + SL_BUFFER_ATR * a
                    last_sig[SELL] = j
                    zones += _zone_rects(df.index, s, e, top, bottom, j, bottom, red_high, SELL)

    df["brt_buy"], df["brt_sell"] = brt_buy, brt_sell
    df["brt_sl"] = brt_sl
    return df, zones


def apply_breakout(frames: dict[str, pd.DataFrame | None],
                   trigger_tfs: tuple[str, ...] = BRT_TFS) -> tuple[dict, list[dict]]:
    """Enrichit les frames des colonnes Breakout & Retest. Renvoie (frames, rectangles)."""
    out = dict(frames)
    zones: list[dict] = []
    for tf in trigger_tfs:
        if out.get(tf) is not None:
            out[tf], z = add_breakout_retest(out[tf])
            zones += z
    return out, zones
