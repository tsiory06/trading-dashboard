"""Détection des setups BBMA sur bougies clôturées — fonctions pures.

Les règles sont des simplifications assumées de la méthode BBMA (Oma Ally),
pensées comme aide visuelle, pas comme signal automatique. Les seuils sont
regroupés ici pour être faciles à affiner.
"""

import pandas as pd

# Seuils ajustables
EXTREME_LOOKBACK = 3        # bougies max entre la zone extreme et sa confirmation
REENTRY_PULLBACK_BARS = 5   # fenêtre du pullback vers WMA10 pour un re-entry
CSAK_BODY_RATIO = 0.60      # corps minimal d'une bougie momentum (fraction du range)
CSAK_BODY_VS_AVG = 1.2      # corps vs corps moyen des 10 dernières bougies
MHV_WINDOW = 10             # bougies max après un extreme pour parler de MHV
MHV_SQUEEZE_RATIO = 0.85    # largeur BB actuelle vs largeur il y a 5 bougies

# Seuils scalp (confluence multi-TF M15 → M1/M5)
SCALP_MAX_BARS_AGO = 3      # un déclencheur n'est « frais » que sur les 3 dernières clôtures
SCALP_CTX_LOOKBACK = 10     # fenêtre M15 où chercher un contexte BBMA de même sens (grade A+)
SCALP_SL_ATR_MULT = 1.2     # distance du stop en multiples d'ATR
SCALP_TARGET_RR = 1.5       # ratio risque/rendement visé (TP = SL_dist × RR) — réaliste en scalp
SCALP_TRIGGERS = {"SND", "Retest", "Re-entry", "CSAK"}  # setups déclencheurs d'entrée de scalp
# Priorité UNIQUE de dédup quand plusieurs déclencheurs tombent sur la même bougie/sens —
# partagée entre le live et le backtest pour que les stats mesurent ce qui est affiché.
TRIGGER_PRIORITY = ("SND", "Retest", "Re-entry", "CSAK")
# Setups à SL structurel (colonne du SL calculé par leur moteur, au lieu du SL ATR)
STRUCTURAL_SL_COLS = {"SND": "snd_sl", "Retest": "brt_sl"}

BUY, SELL = "achat", "vente"

_TREND_DIR = {"haussière": BUY, "baissière": SELL}  # sens implicite d'une tendance EMA50


def detect_setups(df: pd.DataFrame) -> pd.DataFrame:
    """Ajoute les colonnes booléennes de setups à un DataFrame issu de compute_bbma.

    Colonnes : extreme_zone_buy/sell, extreme_buy/sell, reentry_buy/sell,
    csak_buy/sell, mhv.
    """
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    body = (c - o).abs()
    rng = (h - l).where((h - l) > 0)
    avg_body = body.rolling(10).mean()
    bb_width = df["bb_up"] - df["bb_low"]

    out = df.copy()

    # --- Extreme : excès hors bande + retour dans les MA high/low
    out["extreme_zone_buy"] = (c < df["bb_low"]) & (l < df["ma10_low"])
    out["extreme_zone_sell"] = (c > df["bb_up"]) & (h > df["ma10_high"])
    zone_buy_recent = (
        out["extreme_zone_buy"].astype(int).shift(1)
        .rolling(EXTREME_LOOKBACK, min_periods=1).max() > 0
    )
    zone_sell_recent = (
        out["extreme_zone_sell"].astype(int).shift(1)
        .rolling(EXTREME_LOOKBACK, min_periods=1).max() > 0
    )
    out["extreme_buy"] = zone_buy_recent & (c > df["ma5_low"]) & (c > o)
    out["extreme_sell"] = zone_sell_recent & (c < df["ma5_high"]) & (c < o)

    # --- Re-entry : pullback vers WMA10 dans le sens de la tendance EMA50
    uptrend = c > df["ema50"]
    downtrend = c < df["ema50"]
    touched_low = (
        (l <= df["ma10_low"]).astype(int).shift(1)
        .rolling(REENTRY_PULLBACK_BARS, min_periods=1).max() > 0
    )
    touched_high = (
        (h >= df["ma10_high"]).astype(int).shift(1)
        .rolling(REENTRY_PULLBACK_BARS, min_periods=1).max() > 0
    )
    out["reentry_buy"] = uptrend & touched_low & (c > df["ma5_high"]) & (c > o)
    out["reentry_sell"] = downtrend & touched_high & (c < df["ma5_low"]) & (c < o)

    # --- CSAK : bougie momentum qui casse la structure
    strong_body = (body / rng >= CSAK_BODY_RATIO) & (body >= CSAK_BODY_VS_AVG * avg_body)
    out["csak_buy"] = strong_body & (c > o) & (c > df["ma5_high"]) & (c > df["bb_mid"])
    out["csak_sell"] = strong_body & (c < o) & (c < df["ma5_low"]) & (c < df["bb_mid"])

    # --- MHV : consolidation (bandes qui se resserrent, petits corps) après un extreme
    after_extreme = (
        (out["extreme_zone_buy"] | out["extreme_zone_sell"]).astype(int)
        .rolling(MHV_WINDOW, min_periods=1).max() > 0
    )
    squeeze = bb_width < MHV_SQUEEZE_RATIO * bb_width.shift(5)
    small_bodies = body.rolling(3).mean() < avg_body
    out["mhv"] = after_extreme & squeeze & small_bodies

    return out


# (colonne, libellé, direction) — l'ordre reflète la priorité d'affichage
SETUP_COLUMNS = [
    ("snd_buy", "SND", BUY),
    ("snd_sell", "SND", SELL),
    ("brt_buy", "Retest", BUY),
    ("brt_sell", "Retest", SELL),
    ("extreme_buy", "Extreme", BUY),
    ("extreme_sell", "Extreme", SELL),
    ("reentry_buy", "Re-entry", BUY),
    ("reentry_sell", "Re-entry", SELL),
    ("csak_buy", "CSAK", BUY),
    ("csak_sell", "CSAK", SELL),
    ("extreme_zone_buy", "Extreme en formation", BUY),
    ("extreme_zone_sell", "Extreme en formation", SELL),
    ("mhv", "MHV / consolidation", None),
]


def last_signals(df: pd.DataFrame, max_bars_ago: int = 30) -> list[dict]:
    """Liste des setups des `max_bars_ago` dernières bougies clôturées.

    La dernière ligne du DataFrame (bougie en cours, non clôturée) est ignorée.
    Retourne des dicts {time, setup, direction, bars_ago, price}, du plus récent
    au plus ancien.
    """
    closed = df.iloc[:-1]
    recent = closed.tail(max_bars_ago)
    signals = []
    for idx, (ts, row) in enumerate(recent.iterrows()):
        bars_ago = len(recent) - idx - 1
        for col, label, direction in SETUP_COLUMNS:
            if bool(row.get(col)):
                signals.append({
                    "time": ts,
                    "setup": label,
                    "direction": direction,
                    "bars_ago": bars_ago,
                    "price": float(row["close"]),
                })
    signals.sort(key=lambda s: s["bars_ago"])
    return signals


def trend_label(df: pd.DataFrame) -> str:
    """Tendance de la dernière bougie clôturée vs EMA50."""
    row = df.iloc[-2] if len(df) > 1 else df.iloc[-1]
    if pd.isna(row["ema50"]):
        return "indéterminée"
    if row["close"] > row["ema50"]:
        return "haussière"
    if row["close"] < row["ema50"]:
        return "baissière"
    return "neutre"


def scalp_levels(direction: str, entry: float, atr: float,
                 sl_mult: float, target_rr: float) -> dict:
    """Entrée / SL / TP / R:R à partir de l'ATR (SL = sl_mult×ATR, TP = SL×RR)."""
    risk = sl_mult * atr
    if direction == BUY:
        sl, tp = entry - risk, entry + risk * target_rr
    else:
        sl, tp = entry + risk, entry - risk * target_rr
    return {"entry": round(entry, 2), "sl": round(sl, 2),
            "tp": round(tp, 2), "rr": round(target_rr, 2), "atr": round(atr, 2)}


def structural_levels(direction: str, entry: float, sl: float,
                      atr: float, target_rr: float) -> dict | None:
    """Niveaux à partir d'un SL structurel (zones SND) : TP = risque × RR.

    Renvoie None si le SL est incohérent (du mauvais côté de l'entrée).
    """
    risk = (entry - sl) if direction == BUY else (sl - entry)
    if not risk or risk <= 0:
        return None
    tp = entry + risk * target_rr if direction == BUY else entry - risk * target_rr
    return {"entry": round(entry, 2), "sl": round(sl, 2),
            "tp": round(tp, 2), "rr": round(target_rr, 2), "atr": round(atr, 2)}


def _ctx_directions(df_ctx: pd.DataFrame, labels: set[str], lookback: int) -> set[str]:
    """Sens (achat/vente) des setups `labels` présents sur les `lookback` dernières
    bougies clôturées du contexte — sert à confirmer la direction (grade A+ / reversal)."""
    return {
        s["direction"]
        for s in last_signals(df_ctx, max_bars_ago=lookback)
        if s["setup"] in labels and s["direction"]
    }


def confluence_grade(setup: str, direction: str, trend_dir: str | None,
                     cont_confirm: set[str], rev_confirm: set[str],
                     include_reversal: bool, in_smc_zone: bool = False,
                     is_super_confluent: bool = False) -> str | None:
    """Grade d'un déclencheur M1/M5 selon le contexte M15, ou None si non confluent.

    Règle **unique** partagée entre le live (`scalp_signals`) et le backtest
    (`bbma.backtest.scalp_history`) : la modifier ici les change tous les deux.
    - Continuation (Re-entry/CSAK dans le sens M15) : « A+ » si le M15 confirme ce sens,
      sinon « A ».
    - Reversal (Extreme contre-tendance) : « Reversal » si activé et si le M15 est en
      sur-extension du même sens.
    - Ajout de confluence: SMC+ si dans une zone SMC (OB/FVG). Ultra si super-confluent (BBMA + SND en même temps).
    """
    grade = None
    if setup in SCALP_TRIGGERS and direction == trend_dir:
        grade = "A+" if direction in cont_confirm else "A"
    elif include_reversal and setup == "Extreme" and direction in rev_confirm:
        grade = "Reversal"

    # Sur-grades réservés aux continuations validées (pas aux reversals) : un reversal
    # « Ultra » mélangerait deux logiques opposées dans une même étiquette.
    if grade in ("A", "A+"):
        if is_super_confluent:
            return "Ultra"
        if in_smc_zone:
            return "SMC+"

    return grade


# Ensembles de setups M15 qui confirment un sens (continuation / sur-extension reversal)
CONT_CONFIRM_SETUPS = {"Extreme", "Re-entry", "CSAK"}
REV_CONFIRM_SETUPS = {"Extreme", "Extreme en formation"}
GRADE_RANK = {"Ultra": 0, "SMC+": 1, "A+": 2, "A": 3, "Reversal": 4}


def scalp_signals(
    frames: dict[str, pd.DataFrame | None],
    *,
    context_tf: str = "M15",
    trigger_tfs: tuple[str, ...] = ("M1", "M5"),
    max_bars_ago: int = SCALP_MAX_BARS_AGO,
    ctx_lookback: int = SCALP_CTX_LOOKBACK,
    sl_atr_mult: float = SCALP_SL_ATR_MULT,
    target_rr: float = SCALP_TARGET_RR,
    include_reversal: bool = False,
    active_setups: set[str] | None = None,
    strict_h1_trend: bool = False,
    smc_zones: list[dict] | None = None,
) -> list[dict]:
    """Entrées de scalp confluentes : un déclencheur M1/M5 aligné sur le contexte M15.

    `active_setups` (toggles de stratégies) : si fourni, seuls ces setups sont émis.

    Continuation (grade A/A+) : setup Re-entry/CSAK dont le sens colle à la tendance M15.
    Grade A+ si le M15 a lui-même donné un signal BBMA de même sens récemment.
    Reversal (optionnel) : Extreme M1/M5 dont le M15 confirme la sur-extension inverse.
    Ultra/SMC+ : si confirmation via une zone SMC ou ultra confluence des setups au même tick.

    Retourne des dicts {tf, setup, direction, grade, time, bars_ago,
    entry, sl, tp, rr, atr}, triés du plus frais/premium au moins.
    """
    df_ctx = frames.get(context_tf)
    if df_ctx is None:
        return []
        
    df_h1 = frames.get("H1")
    h1_trend = trend_label(df_h1) if df_h1 is not None else "indéterminée"
    h1_trend_dir = _TREND_DIR.get(h1_trend)

    trend_dir = _TREND_DIR.get(trend_label(df_ctx))
    # M15 confirme la continuation (grade A+) ou la sur-extension pour un reversal
    cont_confirm = _ctx_directions(df_ctx, CONT_CONFIRM_SETUPS, ctx_lookback)
    rev_confirm = _ctx_directions(df_ctx, REV_CONFIRM_SETUPS, ctx_lookback)
    
    if smc_zones is None:
        smc_zones = []

    out = []
    for tf in trigger_tfs:
        df = frames.get(tf)
        if df is None:
            continue

        # Regroupe par (bougie, sens) — même dédup que le backtest (_triggers) : un seul
        # signal par bougie/sens (setup prioritaire), la co-présence d'autres déclencheurs
        # devient la super-confluence « Ultra ». Sans ça, le live affiche des grades que
        # le backtest ne peut pas mesurer.
        grouped: dict[tuple, list[dict]] = {}
        for s in last_signals(df, max_bars_ago=max_bars_ago):
            if s["direction"]:
                grouped.setdefault((s["time"], s["direction"]), []).append(s)

        for (time, direction), sigs in grouped.items():
            if strict_h1_trend and h1_trend_dir is not None and direction != h1_trend_dir:
                continue  # filtré par la tendance H1 stricte
            atr = df.at[time, "atr"] if "atr" in df.columns else float("nan")
            if pd.isna(atr) or atr <= 0:
                continue

            allowed = active_setups if active_setups is not None else SCALP_TRIGGERS | {"Extreme"}
            trig_here = {s["setup"] for s in sigs
                         if s["setup"] in SCALP_TRIGGERS and s["setup"] in allowed}
            candidates: list[tuple[str, bool]] = []  # (setup, is_super_confluent)
            if trig_here:
                top = min(trig_here, key=TRIGGER_PRIORITY.index)
                candidates.append((top, len(trig_here) >= 2))
            if (include_reversal and "Extreme" in allowed
                    and any(s["setup"] == "Extreme" for s in sigs)):
                candidates.append(("Extreme", False))

            price = float(sigs[0]["price"])
            bars_ago = sigs[0]["bars_ago"]
            in_smc = any(
                z["kind"] == direction and z["bottom"] <= price <= z["top"]
                and (z["mitigated_time"] is None or z["mitigated_time"] > time)
                and z["formed_time"] <= time
                for z in smc_zones)

            for setup, is_super in candidates:
                grade = confluence_grade(setup, direction, trend_dir,
                                         cont_confirm, rev_confirm, include_reversal,
                                         in_smc_zone=in_smc, is_super_confluent=is_super)
                if grade is None:
                    continue

                sl_col = STRUCTURAL_SL_COLS.get(setup)
                if sl_col:
                    # SL structurel (derrière la zone / Zone Rouge), pas ATR ; bonus BBMA → A+
                    sl = df.at[time, sl_col] if sl_col in df.columns else float("nan")
                    if pd.isna(sl):
                        continue
                    levels = structural_levels(direction, price, float(sl), float(atr), target_rr)
                    if levels is None:
                        continue
                    bonus_col = f"bbma_bonus_{'buy' if direction == BUY else 'sell'}"
                    has_bonus = bonus_col in df.columns and bool(df.at[time, bonus_col])
                    if grade == "A" and has_bonus:
                        grade = "A+"
                else:
                    levels = scalp_levels(direction, price, float(atr), sl_atr_mult, target_rr)

                out.append({
                    "tf": tf, "setup": setup, "direction": direction, "grade": grade,
                    "time": time, "bars_ago": bars_ago,
                    **levels,
                })

    out.sort(key=lambda s: (s["bars_ago"], GRADE_RANK.get(s["grade"], 9)))
    return out
