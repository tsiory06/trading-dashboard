"""Backtest & historique des signaux scalp — fonctions pures, sans MT5 ni disque.

`scalp_history` rejoue tous les signaux scalp confluents présents sur les bougies fournies
et résout chacun en TP / SL / en cours. Le contexte M15 utilisé pour valider un déclencheur
est **celui connu à l'instant du déclencheur** (merge_asof sur l'heure de clôture M15) — pas
de biais de lookahead, condition sine qua non pour une performance honnête.
"""

import numpy as np
import pandas as pd

from bbma.setups import (
    BUY, SELL, CONT_CONFIRM_SETUPS, REV_CONFIRM_SETUPS, GRADE_RANK,
    SCALP_CTX_LOOKBACK, SCALP_SL_ATR_MULT, SCALP_TARGET_RR, SCALP_TRIGGERS,
    STRUCTURAL_SL_COLS,
    confluence_grade, scalp_levels, structural_levels, _TREND_DIR, trend_label,
)

# (colonne booléenne, libellé, sens) des déclencheurs scalp, par ordre de priorité.
_TRIGGER_COLUMNS = [
    ("snd_buy", "SND", BUY),
    ("snd_sell", "SND", SELL),
    ("brt_buy", "Retest", BUY),
    ("brt_sell", "Retest", SELL),
    ("reentry_buy", "Re-entry", BUY),
    ("reentry_sell", "Re-entry", SELL),
    ("csak_buy", "CSAK", BUY),
    ("csak_sell", "CSAK", SELL),
    ("extreme_buy", "Extreme", BUY),    # reversal (pris en compte si include_reversal)
    ("extreme_sell", "Extreme", SELL),
]


def _tf_minutes(label: str) -> int:
    """'M15' -> 15, 'H1' -> 60, 'D1' -> 1440."""
    unit, n = label[0].upper(), int(label[1:])
    return n * {"M": 1, "H": 60, "D": 1440, "W": 10080}[unit]


def _context_by_close(df_ctx: pd.DataFrame, ctx_tf: str, ctx_lookback: int) -> pd.DataFrame:
    """Contexte M15 indexé par **heure de clôture**, pour un merge_asof point-in-time.

    Colonnes : trend_dir (achat/vente/None vs EMA50) et les booléens de confirmation
    (continuation cont_buy/cont_sell, sur-extension reversal rev_buy/rev_sell), chacun
    « vrai si présent dans les `ctx_lookback` dernières bougies clôturées ».
    """
    c = df_ctx["close"]
    trend = pd.Series(np.where(c > df_ctx["ema50"], BUY,
                      np.where(c < df_ctx["ema50"], SELL, None)), index=df_ctx.index)
    trend = trend.where(df_ctx["ema50"].notna())

    def _rolling_or(*cols: str) -> pd.Series:
        present = np.logical_or.reduce([df_ctx[col].astype(bool) for col in cols])
        return pd.Series(present, index=df_ctx.index).rolling(ctx_lookback, min_periods=1).max() > 0

    out = pd.DataFrame({
        "trend_dir": trend,
        "cont_buy": _rolling_or("extreme_buy", "reentry_buy", "csak_buy"),
        "cont_sell": _rolling_or("extreme_sell", "reentry_sell", "csak_sell"),
        "rev_buy": _rolling_or("extreme_buy", "extreme_zone_buy"),
        "rev_sell": _rolling_or("extreme_sell", "extreme_zone_sell"),
    })
    # Décale l'index à l'heure de clôture : une bougie ouverte à o n'est connue qu'à o+durée.
    out.index = out.index + pd.Timedelta(minutes=_tf_minutes(ctx_tf))
    return out.reset_index(names="ctx_close")


def _triggers(df: pd.DataFrame) -> pd.DataFrame:
    """Bougies clôturées portant un déclencheur scalp, dé-dupliquées par (temps, sens).

    La dédup garde le setup prioritaire, mais `co_setups` mémorise TOUS les déclencheurs
    de la même bougie/sens : c'est ce qui rend la super-confluence « Ultra » mesurable au
    backtest avec la même règle que le live.
    """
    closed = df.iloc[:-1]  # la dernière bougie (en formation) est ignorée
    per_key: dict[tuple, dict] = {}
    for col, setup, direction in _TRIGGER_COLUMNS:
        if col not in closed.columns:
            continue
        for ts in closed.index[closed[col].astype(bool)]:
            key = (ts, direction)
            if key in per_key:  # déjà un setup prioritaire : on note juste la co-présence
                per_key[key]["co_setups"] = per_key[key]["co_setups"] + (setup,)
                continue
            bonus_col = f"bbma_bonus_{'buy' if direction == BUY else 'sell'}"
            sl_col = STRUCTURAL_SL_COLS.get(setup)
            per_key[key] = {
                "time": ts, "setup": setup, "direction": direction,
                "entry": float(closed.at[ts, "close"]),
                "atr": float(closed.at[ts, "atr"]),
                # SL structurel (SND/Retest) + confluence bonus BBMA, NaN/False sinon
                "struct_sl": (float(closed.at[ts, sl_col])
                              if sl_col and sl_col in closed.columns else float("nan")),
                "bbma_bonus": bool(closed.at[ts, bonus_col]) if bonus_col in closed.columns else False,
                "co_setups": (setup,),
            }
    cols = ["time", "setup", "direction", "entry", "atr", "struct_sl", "bbma_bonus", "co_setups"]
    if not per_key:  # DataFrame vide sans colonnes ferait planter le sort/merge_asof
        return pd.DataFrame(columns=cols)
    return pd.DataFrame(list(per_key.values())).sort_values("time").reset_index(drop=True)


def _resolve(df: pd.DataFrame, entry_time, direction: str,
             sl: float, tp: float) -> dict:
    """Marche vers l'avant après l'entrée jusqu'au 1er niveau touché (SL prioritaire en cas
    d'égalité intra-bougie). Renvoie outcome/exit_time/exit_price/bars_held."""
    fut = df.loc[df.index > entry_time]
    if fut.empty:
        return {"outcome": "en cours", "exit_time": entry_time,
                "exit_price": float(df["close"].iloc[-1]), "bars_held": 0}
    if direction == BUY:
        sl_hit, tp_hit = (fut["low"] <= sl).to_numpy(), (fut["high"] >= tp).to_numpy()
    else:
        sl_hit, tp_hit = (fut["high"] >= sl).to_numpy(), (fut["low"] <= tp).to_numpy()

    i_sl = int(np.argmax(sl_hit)) if sl_hit.any() else None
    i_tp = int(np.argmax(tp_hit)) if tp_hit.any() else None
    if i_sl is None and i_tp is None:
        return {"outcome": "en cours", "exit_time": fut.index[-1],
                "exit_price": float(fut["close"].iloc[-1]), "bars_held": len(fut)}
    # SL d'abord en cas d'égalité (i_sl <= i_tp), conforme au choix conservateur de la spec.
    sl_first = i_tp is None or (i_sl is not None and i_sl <= i_tp)
    idx, price, outcome = (i_sl, sl, "SL") if sl_first else (i_tp, tp, "TP")
    return {"outcome": outcome, "exit_time": fut.index[idx],
            "exit_price": float(price), "bars_held": idx + 1}


def scalp_history(
    frames: dict[str, pd.DataFrame | None],
    *,
    symbol: str = "",
    context_tf: str = "M15",
    trigger_tfs: tuple[str, ...] = ("M1", "M5"),
    ctx_lookback: int = SCALP_CTX_LOOKBACK,
    sl_atr_mult: float = SCALP_SL_ATR_MULT,
    target_rr: float = SCALP_TARGET_RR,
    include_reversal: bool = False,
    active_setups: set[str] | None = None,
    strict_h1_trend: bool = False,
    smc_zones: list[dict] | None = None,
) -> list[dict]:
    """Tous les trades scalp confluents des bougies fournies, résolus en TP/SL/en cours.

    `active_setups` (toggles de stratégies) : si fourni, seuls ces setups sont rejoués.

    Renvoie des dicts {signal_id, symbol, tf, time, setup, direction, grade, entry, sl, tp,
    rr, atr, outcome, exit_time, exit_price, result_R, bars_held}, triés par heure d'entrée.
    """
    df_ctx = frames.get(context_tf)
    if df_ctx is None or df_ctx.empty:
        return []
    ctx = _context_by_close(df_ctx, context_tf, ctx_lookback)
    # Uniformise la résolution : l'ajout d'un Timedelta peut changer l'unité datetime, ce qui
    # fait échouer merge_asof (clés [s] vs [us]). On force les deux clés en ns.
    ctx["ctx_close"] = ctx["ctx_close"].astype("datetime64[ns]")

    trades = []
    for tf in trigger_tfs:
        df = frames.get(tf)
        if df is None or "atr" not in df.columns:
            continue
        trig = _triggers(df)
        if trig.empty:
            continue
        trig = trig.dropna(subset=["atr"])
        trig = trig[trig["atr"] > 0]
        if trig.empty:
            continue
        trig["time"] = trig["time"].astype("datetime64[ns]")

        # Contexte M15 connu à l'heure de chaque déclencheur (backward = dernière M15 close ≤ t)
        merged = pd.merge_asof(trig, ctx, left_on="time", right_on="ctx_close",
                               direction="backward")

        df_h1 = frames.get("H1")
        if df_h1 is not None and "ema50" in df_h1.columns:
            # Create a point-in-time H1 context just for trend
            # Same logic as M15: shift index to close time
            h1_c = df_h1["close"]
            h1_trend = pd.Series(np.where(h1_c > df_h1["ema50"], BUY,
                              np.where(h1_c < df_h1["ema50"], SELL, None)), index=df_h1.index)
            h1_ctx = pd.DataFrame({"h1_trend_dir": h1_trend})
            h1_ctx.index = h1_ctx.index + pd.Timedelta(minutes=_tf_minutes("H1"))
            h1_ctx = h1_ctx.reset_index(names="h1_close")
            h1_ctx["h1_close"] = h1_ctx["h1_close"].astype("datetime64[ns]")
            merged = pd.merge_asof(merged, h1_ctx, left_on="time", right_on="h1_close", direction="backward")
        else:
            merged["h1_trend_dir"] = None

        if smc_zones is None:
            smc_zones = []

        for row in merged.itertuples(index=False):
            if active_setups is not None and row.setup not in active_setups:
                continue

            if strict_h1_trend and row.h1_trend_dir is not None and row.direction != row.h1_trend_dir:
                continue

            cont = ({BUY} if row.cont_buy else set()) | ({SELL} if row.cont_sell else set())
            rev = ({BUY} if row.rev_buy else set()) | ({SELL} if row.rev_sell else set())
            trend_dir = row.trend_dir if isinstance(row.trend_dir, str) else None

            # Super-confluence : ≥ 2 déclencheurs actifs distincts sur la même bougie/sens
            # (co_setups vient d'AVANT la dédup — même règle que le live).
            allowed = active_setups if active_setups is not None else SCALP_TRIGGERS
            co = {s for s in row.co_setups if s in SCALP_TRIGGERS and s in allowed}
            is_super_confluent = len(co) >= 2

            # SMC zone check (point-in-time : zone formée avant, non mitigée au moment du trade)
            in_smc = any(z["kind"] == row.direction and z["bottom"] <= row.entry <= z["top"]
                         and (z["mitigated_time"] is None or z["mitigated_time"] > row.time)
                         and z["formed_time"] <= row.time for z in smc_zones)

            grade = confluence_grade(row.setup, row.direction, trend_dir,
                                     cont, rev, include_reversal, 
                                     in_smc_zone=in_smc, is_super_confluent=is_super_confluent)
            if grade is None:
                continue

            if row.setup in STRUCTURAL_SL_COLS:
                # SL structurel (zone SND / Zone Rouge) ; confluence BBMA proche → A+
                if pd.isna(row.struct_sl):
                    continue
                lv = structural_levels(row.direction, row.entry, row.struct_sl,
                                       row.atr, target_rr)
                if lv is None:
                    continue
                if grade == "A" and row.bbma_bonus:
                    grade = "A+"
            else:
                lv = scalp_levels(row.direction, row.entry, row.atr, sl_atr_mult, target_rr)

            res = _resolve(df, row.time, row.direction, lv["sl"], lv["tp"])
            risk = abs(lv["entry"] - lv["sl"])  # risque réel des niveaux (ATR ou structurel)
            result_r = ((res["exit_price"] - lv["entry"]) if row.direction == BUY
                        else (lv["entry"] - res["exit_price"])) / risk
            trades.append({
                # Les paramètres (RR, mult SL) font partie de l'identité du trade : changer
                # un slider ne doit pas réécrire les trades jugés sous d'autres règles.
                "signal_id": f"{symbol}|{tf}|{pd.Timestamp(row.time).isoformat()}"
                             f"|{row.setup}|{row.direction}"
                             f"|rr{target_rr:g}|slx{sl_atr_mult:g}",
                "symbol": symbol, "tf": tf, "time": row.time,
                "setup": row.setup, "direction": row.direction, "grade": grade,
                "sl_mult": round(sl_atr_mult, 2),
                **lv, "result_R": round(result_r, 2), **res,
            })

    trades.sort(key=lambda t: (t["time"], GRADE_RANK.get(t["grade"], 9)))
    return trades


def apply_commission(trades: list[dict], commission_per_lot: float,
                     contract_size: float = 100.0) -> list[dict]:
    """R net de commission — indépendant de la taille de lot.

    La commission ($/lot aller-retour) se convertit en unités de prix via la taille de
    contrat (XAUUSD : 1 lot = 100 oz → 1 $ de commission = 0.01 unité de prix), puis en
    fraction de R via la distance du stop. Un stop serré paie donc proportionnellement
    plus cher — c'est exactement le vrai coût d'un scalp.
    """
    if not commission_per_lot or contract_size <= 0:
        return trades
    cost_price = commission_per_lot / contract_size
    out = []
    for t in trades:
        risk = abs(t["entry"] - t["sl"])
        cost_r = (cost_price / risk) if risk > 0 else 0.0
        out.append({**t, "result_R": round(t["result_R"] - cost_r, 2)})
    return out


def split_performance(trades: list[dict], calib_frac: float = 0.7) -> dict:
    """Découpe chronologique calibration/validation (out-of-sample).

    Règle d'usage : on ajuste les seuils en regardant la période de calibration, on ne
    JUGE la stratégie que sur la validation — sinon on mesure son propre overfitting.
    """
    ordered = sorted(trades, key=lambda t: t["time"])
    k = int(len(ordered) * calib_frac)
    return {"calibration": performance(ordered[:k]),
            "validation": performance(ordered[k:])}


def performance(trades: list[dict]) -> dict:
    """Synthèse de performance sur des trades résolus (ignore les 'en cours')."""
    resolved = [t for t in trades if t["outcome"] in ("TP", "SL")]
    wins = [t for t in resolved if t["outcome"] == "TP"]
    total_r = sum(t["result_R"] for t in resolved)

    def _group(key: str) -> dict:
        groups: dict[str, dict] = {}
        for t in resolved:
            g = groups.setdefault(t[key], {"trades": 0, "wins": 0, "total_R": 0.0})
            g["trades"] += 1
            g["wins"] += int(t["outcome"] == "TP")
            g["total_R"] += t["result_R"]
        for g in groups.values():
            g["win_rate"] = g["wins"] / g["trades"] if g["trades"] else 0.0
            g["total_R"] = round(g["total_R"], 2)
        return groups

    return {
        "trades": len(trades),
        "resolved": len(resolved),
        "wins": len(wins),
        "losses": len(resolved) - len(wins),
        "open": len(trades) - len(resolved),
        "win_rate": (len(wins) / len(resolved)) if resolved else 0.0,
        "total_R": round(total_r, 2),
        "expectancy": round(total_r / len(resolved), 2) if resolved else 0.0,
        "by_grade": _group("grade"),
        "by_setup": _group("setup"),
    }
