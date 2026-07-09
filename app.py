"""Dashboard BBMA Gold — aide visuelle au trading, connecté au terminal MT5 local.

Lancement : run_dashboard.bat (ou `venv\\Scripts\\streamlit run app.py`).
Lecture seule : ce dashboard ne passe aucun ordre.
"""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from bbma import data, store
from bbma.backtest import apply_commission, performance, scalp_history, split_performance
from bbma.breakout import BRT_TFS, apply_breakout
from bbma.indicators import compute_bbma
from bbma.setups import BUY, detect_setups, last_signals, scalp_signals, trend_label
from bbma.snd import DEMAND, apply_snd
from bbma.smc import fvg_zones, ob_zones

try:
    import winsound
except ImportError:  # plateforme non-Windows
    winsound = None

# Palette validée (dataviz, surface sombre #1a1a19)
C = {
    "surface": "#1a1a19",
    "grid": "#2c2c2a",
    "axis": "#383835",
    "ink": "#ffffff",
    "ink2": "#c3c2b7",
    "muted": "#898781",
    "up": "#0ca30c",      # statut « good »
    "down": "#d03b3b",    # statut « critical »
    "ema50": "#c98500",   # jaune — ligne de tendance BBMA
    "ma_high": "#3987e5", # bleu — WMA sur les hauts
    "ma_low": "#9085e9",  # violet — WMA sur les bas
    "bb": "#898781",      # gris — Bollinger
}

CHART_BARS = 150          # bougies affichées sur le chart détail
ALERT_SETUPS = {"SND", "Retest", "Extreme", "Re-entry", "CSAK"}  # setups alertés / marqués sur le chart
SCALP_CONTEXT_TF = "M15"          # timeframe de contexte pour la confluence scalp
SCALP_TRIGGER_TFS = ("M1", "M5")  # timeframes qui déclenchent une entrée de scalp
GRADE_ICON = {"Ultra": "🔥", "SMC+": "💎", "A+": "⭐", "A": "🟢", "Reversal": "🔁"}
# Toggles de stratégies : nom affiché -> setups correspondants
STRATEGY_SETUPS = {
    "SND (zone dans zone)": {"SND"},
    "Breakout-Retest": {"Retest"},
    "BBMA": {"Re-entry", "CSAK", "Extreme"},
}
OUTCOME_ICON = {"TP": "✅", "SL": "❌", "en cours": "⏳"}

st.set_page_config(page_title="BBMA Gold Dashboard", page_icon="🥇", layout="wide")


# ---------------------------------------------------------------- Sidebar
with st.sidebar:
    st.title("🥇 BBMA Gold")
    symbol = st.text_input("Symbole", "XAUUSD").strip().upper()
    timeframes = st.multiselect(
        "Timeframes du scanner", list(data.TIMEFRAMES), default=["M1", "M5", "M15"]
    )
    detail_tf = st.selectbox(
        "Timeframe du chart", timeframes or ["M5"],
        index=min(1, max(0, len(timeframes) - 1)),
    )
    count = st.slider("Bougies chargées", 150, 1000, 300, 50)
    refresh_s = st.slider("Rafraîchissement setups (s)", 1, 120, 3, 1)
    alerts_on = st.toggle("Alertes nouveaux setups", value=True)
    sound_on = st.toggle("Son d'alerte", value=True, disabled=not alerts_on)

    st.divider()
    st.subheader("Scalp")
    strategies = st.multiselect(
        "Stratégies actives", list(STRATEGY_SETUPS), default=list(STRATEGY_SETUPS),
        help="Choisis les sources de signaux — simple mais efficace, pas d'empilement.")
    active_setups = set().union(*(STRATEGY_SETUPS[s] for s in strategies)) if strategies else set()
    sl_atr_mult = st.slider("Stop (× ATR)", 0.5, 3.0, 1.2, 0.1)
    target_rr = st.slider(
        "R:R visé", 1.0, 5.0, 1.5, 0.1,
        help="En scalp M1/M5, 1.5–2 est réaliste. Au-delà, le TP est rarement atteint "
             "avant le SL et la plupart des trades restent « en cours ».")
    max_spread = st.number_input(
        "Spread max toléré", 0.02, 5.0, 0.15, 0.01,
        help="Compte 0 spread : au-delà = pic (news), on ne scalpe pas.")
    strict_h1_trend = st.toggle("Filtre Tendance H1 stricte", value=True, 
                                help="Bloque les scalps à contre-tendance par rapport à l'EMA 50 sur H1.")
    include_reversal = st.toggle("Inclure les reversals Extreme", value=False)
    show_zones = st.toggle("Zones SND sur le chart", value=True,
                           help="Zones offre/demande M15 (base + impulsion) — le cœur de la stratégie.")
    show_smc = st.toggle("Afficher SMC (OB / FVG)", value=True,
                         help="Dessine les Order Blocks et Fair Value Gaps sur le chart.")
    show_history = st.toggle("📜 Historique sur le chart", value=False,
                             help="Trace chaque signal passé : entrée → sortie (TP/SL) "
                                  "sur le timeframe du chart.")

    st.divider()
    with st.expander("🔬 Recherche (backtest long)"):
        research_bars = st.select_slider(
            "Bougies M1 à charger", options=[5_000, 10_000, 20_000, 50_000], value=20_000,
            help="≈ 3,5 / 7 / 14 / 35 jours de cotation. Limité par « Max bars » de MT5.")
        commission = st.number_input(
            "Commission ($/lot, aller-retour)", 0.0, 50.0, 7.0, 0.5,
            help="Le vrai coût d'un compte 0 spread — déduite du R de chaque trade.")
        contract_size = st.number_input(
            "Taille de contrat", 1.0, 100_000.0, 100.0, 1.0,
            help="XAUUSD : 1 lot = 100 oz.")
        run_research = st.button("Lancer le backtest recherche", width="stretch")

    st.caption(
        "Aide à la décision uniquement — ce dashboard ne passe aucun ordre. "
        "Les setups sont détectés sur bougies clôturées."
    )

if not data.connect():
    st.error(f"Impossible de se connecter au terminal MT5 : {data.last_error()}. "
             "Vérifie que MetaTrader 5 est installé et connecté à ton broker.")
    st.stop()


# ---------------------------------------------------------------- Données
@st.cache_data(ttl=2, show_spinner=False)
def load_tf(symbol: str, tf: str, count: int) -> pd.DataFrame | None:
    df = data.get_candles(symbol, tf, count)
    if df is None:
        return None
    return detect_setups(compute_bbma(df))


# Le filtre H1 a besoin du H1 même s'il n'est pas dans le scanner — sinon il se
# désactiverait en silence (pire qu'un filtre absent : fausse confiance).
loaded_tfs = list(timeframes) + (["H1"] if strict_h1_trend and "H1" not in timeframes else [])
frames = {tf: load_tf(symbol, tf, count) for tf in loaded_tfs}
if all(df is None for df in frames.values()):
    st.error(f"Aucune donnée pour « {symbol} ». Vérifie le nom du symbole chez ton broker.")
    st.stop()
# Cœur de la stratégie : zones SND M15 + signaux zone-dans-zone sur M1/M5
frames, snd_zone_list = apply_snd(frames, SCALP_CONTEXT_TF, SCALP_TRIGGER_TFS)
# Breakout & Retest (Zone Noire / Zone Rouge) sur M1
frames, brt_zone_list = apply_breakout(frames, BRT_TFS)
# SMC : OB et FVG sur contexte
df_ctx = frames.get(SCALP_CONTEXT_TF)
smc_zone_list = (fvg_zones(df_ctx) + ob_zones(df_ctx)) if df_ctx is not None else []


# ---------------------------------------------------------------- En-tête compte (live ~1s)
@st.fragment(run_every="1s")
def live_header(symbol: str, max_spread: float) -> None:
    """Prix, spread, compte et positions rafraîchis ~1s sans redessiner le chart.

    Publie le spread courant dans st.session_state pour la garde du panneau scalp.
    """
    price = data.get_price(symbol)
    account = data.get_account()
    positions = data.get_positions(symbol)

    spread = (price["ask"] - price["bid"]) if price else None
    st.session_state["scalp_spread"] = spread
    st.session_state["scalp_spread_wide"] = bool(spread is not None and spread > max_spread)

    cols = st.columns(6)
    if price:
        cols[0].metric(f"{symbol} (bid)", f"{price['bid']:,.2f}")
        cols[1].metric("Spread", f"{spread:,.2f}",
                       delta="pic" if st.session_state["scalp_spread_wide"] else None,
                       delta_color="inverse")
    if account:
        floating = account["profit"]
        cols[2].metric("Balance", f"{account['balance']:,.2f} {account['currency']}")
        cols[3].metric("Équité", f"{account['equity']:,.2f} {account['currency']}")
        cols[4].metric("P/L flottant", f"{floating:+,.2f}", delta=f"{floating:+,.2f}")
    cols[5].metric(f"Positions {symbol}", len(positions))


live_header(symbol, max_spread)


# ------------------------ Historique (backtest sur bougies chargées + journal persistant)
# Calculé dans le corps principal (pas dans un fragment) : upsert disque = une fois par
# rerun plein, et le chart/table ci-dessous s'appuient dessus.
history = scalp_history(
    frames, symbol=symbol, context_tf=SCALP_CONTEXT_TF, trigger_tfs=SCALP_TRIGGER_TFS,
    sl_atr_mult=sl_atr_mult, target_rr=target_rr, include_reversal=include_reversal,
    active_setups=active_setups, strict_h1_trend=strict_h1_trend, smc_zones=smc_zone_list
)
journal_df = store.upsert_journal(history)
history_by_id = {t["signal_id"]: t for t in history}
focused_trade = history_by_id.get(st.session_state.get("focused_signal_id"))


# ---------------------------------------------------------------- Alertes (helper partagé)
if "seen_alerts" not in st.session_state:
    st.session_state.seen_alerts = set()


def _fire(key: str, message: str, icon: str) -> None:
    """Toast + son une seule fois par signal (dé-duplication via seen_alerts)."""
    if key in st.session_state.seen_alerts:
        return
    st.session_state.seen_alerts.add(key)
    st.toast(message, icon=icon)
    if sound_on and winsound:
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)


# -------------------------- Signaux (scalp + scanner + alertes) — refresh ~refresh_s
# Ce fragment se rafraîchit seul toutes les `refresh_s` secondes. Le chart est
# VOLONTAIREMENT hors de ce fragment : il n'est jamais redessiné par le timer, donc
# reste manipulable (zoom / déplacement) sans interruption.
@st.fragment(run_every=f"{refresh_s}s")
def live_signals() -> None:
    frames = {tf: load_tf(symbol, tf, count) for tf in loaded_tfs}
    frames, _ = apply_snd(frames, SCALP_CONTEXT_TF, SCALP_TRIGGER_TFS)
    frames, _ = apply_breakout(frames, BRT_TFS)
    # Zones SMC recalculées ICI (pas via la closure du rerun plein) : sinon les signaux
    # live seraient gradés avec des zones périmées entre deux reruns complets.
    ctx = frames.get(SCALP_CONTEXT_TF)
    smc_fresh = (fvg_zones(ctx) + ob_zones(ctx)) if ctx is not None else []

    # --- Scalp BBMA (confluence)
    st.subheader("🎯 Scalp BBMA")
    scalp = scalp_signals(
        frames, context_tf=SCALP_CONTEXT_TF, trigger_tfs=SCALP_TRIGGER_TFS,
        sl_atr_mult=sl_atr_mult, target_rr=target_rr, include_reversal=include_reversal,
        active_setups=active_setups, strict_h1_trend=strict_h1_trend, smc_zones=smc_fresh
    )

    if st.session_state.get("scalp_spread_wide"):
        st.warning(f"⚠ Spread élevé ({st.session_state.get('scalp_spread'):,.2f}) — "
                   "probable news/faible liquidité : mieux vaut ne pas scalper maintenant.")

    missing = [tf for tf in (SCALP_CONTEXT_TF, *SCALP_TRIGGER_TFS) if tf not in frames]
    if missing:
        st.info(f"Ajoute {', '.join(missing)} aux timeframes du scanner pour activer la confluence "
                f"scalp (contexte {SCALP_CONTEXT_TF} + déclencheurs {'/'.join(SCALP_TRIGGER_TFS)}).")

    if scalp:
        wide = st.session_state.get("scalp_spread_wide")
        st.dataframe(pd.DataFrame([{
            "": GRADE_ICON.get(s["grade"], ""),
            "TF": s["tf"], "Setup": s["setup"],
            "Sens": ("🟢 " if s["direction"] == BUY else "🔴 ") + s["direction"],
            "Grade": s["grade"] + (" ⚠spread" if wide else ""),
            "Entrée ≈": f"{s['entry']:,.2f}", "SL": f"{s['sl']:,.2f}", "TP": f"{s['tp']:,.2f}",
            "R:R": f"1:{s['rr']:g}", "ATR": f"{s['atr']:,.2f}",
            "Quand": "dernière bougie" if s["bars_ago"] == 0 else f"il y a {s['bars_ago']} bougies",
        } for s in scalp]), hide_index=True, width="stretch")
    elif not missing:
        st.caption("Aucune entrée de scalp confluente pour le moment "
                   f"(déclencheur {'/'.join(SCALP_TRIGGER_TFS)} aligné sur le contexte {SCALP_CONTEXT_TF}).")

    # --- Scanner (uniquement les TF choisis — H1 chargé pour le filtre n'y figure pas)
    st.subheader("Scanner BBMA")
    rows = []
    fresh_signals = []  # (tf, signal) sur la dernière bougie clôturée → alertes
    for tf in timeframes:
        df = frames.get(tf)
        if df is None:
            rows.append({"Timeframe": tf, "Tendance (EMA50)": "sans données",
                         "Dernier setup": "—", "Quand": "—"})
            continue
        trend = trend_label(df)
        icon = {"haussière": "▲", "baissière": "▼"}.get(trend, "•")
        sigs = last_signals(df, max_bars_ago=20)
        if sigs:
            s = sigs[0]
            direction = f" {s['direction']}" if s["direction"] else ""
            dir_icon = {"achat": "🟢", "vente": "🔴"}.get(s["direction"], "⚪")
            when = "dernière bougie" if s["bars_ago"] == 0 else f"il y a {s['bars_ago']} bougies"
            rows.append({"Timeframe": tf, "Tendance (EMA50)": f"{icon} {trend}",
                         "Dernier setup": f"{dir_icon} {s['setup']}{direction}", "Quand": when})
        else:
            rows.append({"Timeframe": tf, "Tendance (EMA50)": f"{icon} {trend}",
                         "Dernier setup": "—", "Quand": "—"})
        fresh_signals += [(tf, s) for s in sigs
                          if s["bars_ago"] == 0 and s["setup"] in ALERT_SETUPS
                          and s["setup"] in active_setups]

    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    # --- Alertes (scalp uniquement, nettoyage du bruit)
    if alerts_on:
        for s in scalp:
            if s["bars_ago"] != 0:
                continue
            key = f"scalp|{symbol}|{s['tf']}|{s['time']}|{s['setup']}|{s['direction']}|{s['grade']}"
            _fire(key, f"{GRADE_ICON.get(s['grade'], '')} Scalp {s['grade']} · {s['tf']} "
                       f"{s['setup']} {s['direction']} @ {s['entry']:,.2f} "
                       f"(SL {s['sl']:,.2f} / TP {s['tp']:,.2f})", "🎯")


live_signals()


# ---------------------------------------------------------------- Chart détail
# Le chart n'est PAS dans un fragment auto-rafraîchi : il ne se redessine que sur action
# (changement de symbole/TF, ou bouton ci-dessous), pour rester manipulable sans interruption.
df = frames.get(detail_tf)
if df is not None:
    view = df.tail(CHART_BARS)
    head = st.columns([4, 1])
    head[0].subheader(f"{symbol} · {detail_tf}")
    if head[1].button("🔄 Rafraîchir le chart", width="stretch"):
        st.rerun()

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=view.index, y=view["bb_up"], name="BB haute", legendgroup="bb",
        line=dict(color=C["bb"], width=1), hoverinfo="skip"))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["bb_low"], name="BB basse", legendgroup="bb",
        line=dict(color=C["bb"], width=1), fill="tonexty",
        fillcolor="rgba(137,135,129,0.08)", hoverinfo="skip"))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["bb_mid"], name="BB mid (SMA20)", legendgroup="bb",
        line=dict(color=C["bb"], width=1, dash="dot"), hoverinfo="skip"))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["ema50"], name="EMA 50",
        line=dict(color=C["ema50"], width=2)))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["ma5_high"], name="WMA 5 high", legendgroup="mah",
        line=dict(color=C["ma_high"], width=2)))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["ma10_high"], name="WMA 10 high", legendgroup="mah",
        line=dict(color=C["ma_high"], width=1, dash="dash")))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["ma5_low"], name="WMA 5 low", legendgroup="mal",
        line=dict(color=C["ma_low"], width=2)))
    fig.add_trace(go.Scatter(
        x=view.index, y=view["ma10_low"], name="WMA 10 low", legendgroup="mal",
        line=dict(color=C["ma_low"], width=1, dash="dash")))
    fig.add_trace(go.Candlestick(
        x=view.index, open=view["open"], high=view["high"],
        low=view["low"], close=view["close"], name=symbol,
        increasing_line_color=C["up"], increasing_fillcolor=C["up"],
        decreasing_line_color=C["down"], decreasing_fillcolor=C["down"],
        line=dict(width=1)))

    # Marqueurs des setups visibles sur la fenêtre affichée
    sigs = [s for s in last_signals(df, max_bars_ago=CHART_BARS)
            if s["setup"] in ALERT_SETUPS and s["time"] in view.index]
    buys = [s for s in sigs if s["direction"] == BUY]
    sells = [s for s in sigs if s["direction"] and s["direction"] != BUY]
    pad = (view["high"].max() - view["low"].min()) * 0.012
    if buys:
        fig.add_trace(go.Scatter(
            x=[s["time"] for s in buys],
            y=[view.loc[s["time"], "low"] - pad for s in buys],
            mode="markers", name="Setup achat",
            marker=dict(symbol="triangle-up", size=11, color=C["up"]),
            text=[s["setup"] for s in buys],
            hovertemplate="%{text} achat<br>%{x}<extra></extra>"))
    if sells:
        fig.add_trace(go.Scatter(
            x=[s["time"] for s in sells],
            y=[view.loc[s["time"], "high"] + pad for s in sells],
            mode="markers", name="Setup vente",
            marker=dict(symbol="triangle-down", size=11, color=C["down"]),
            text=[s["setup"] for s in sells],
            hovertemplate="%{text} vente<br>%{x}<extra></extra>"))

    # Zones SND M15 (rectangles) — cœur de la stratégie zone-dans-zone
    if show_zones:
        view_start, view_end = view.index[0], view.index[-1]
        for z in snd_zone_list:
            x0 = max(z["formed_time"], view_start)
            x1 = min(z["mitigated_time"] or view_end, view_end)
            if x0 >= x1:
                continue  # zone hors de la fenêtre affichée
            fresh = z["mitigated_time"] is None
            color = C["up"] if z["kind"] == DEMAND else C["down"]
            fig.add_shape(
                type="rect", x0=x0, x1=x1, y0=z["bottom"], y1=z["top"],
                fillcolor=color, opacity=0.14 if fresh else 0.06,
                line=dict(color=color, width=1 if fresh else 0), layer="below",
            )
            
    # Zones SMC (OB/FVG)
    if show_smc:
        view_start, view_end = view.index[0], view.index[-1]
        for z in smc_zone_list:
            x0 = max(z["formed_time"], view_start)
            x1 = min(z["mitigated_time"] or view_end, view_end)
            if x0 >= x1:
                continue
            fresh = z["mitigated_time"] is None
            color = "#a020f0" if z["kind"] == BUY else "#ff8c00" # Couleurs distinctives (violet/orange)
            fig.add_shape(
                type="rect", x0=x0, x1=x1, y0=z["bottom"], y1=z["top"],
                fillcolor=color, opacity=0.18 if fresh else 0.05,
                line=dict(color=color, width=1 if fresh else 0), layer="below",
            )

    # Zones Breakout & Retest : Zone Noire (range, gris) + Zone Rouge (retest, coloré)
    if show_zones and detail_tf in BRT_TFS:
        view_start, view_end = view.index[0], view.index[-1]
        for z in brt_zone_list:
            if z["end"] < view_start or z["start"] > view_end:
                continue  # hors fenêtre affichée
            is_range = z["kind"] == "range"
            color = C["muted"] if is_range else (
                C["up"] if z["direction"] == BUY else C["down"])
            fig.add_shape(
                type="rect", x0=max(z["start"], view_start), x1=min(z["end"], view_end),
                y0=z["bottom"], y1=z["top"],
                fillcolor=color, opacity=0.10 if is_range else 0.22,
                line=dict(color=color, width=1), layer="below",
            )

    # Historique : trajet entrée → sortie (TP/SL) de chaque trade du TF affiché
    if show_history:
        outcome_color = {"TP": C["up"], "SL": C["down"], "en cours": C["muted"]}
        drawn = 0
        for t in history:
            if t["tf"] != detail_tf or t["time"] not in view.index:
                continue
            exit_x = min(t["exit_time"], view.index[-1])  # ne pas étendre l'axe hors fenêtre
            entry_symbol = "triangle-up" if t["direction"] == BUY else "triangle-down"
            fig.add_trace(go.Scatter(
                x=[t["time"], exit_x], y=[t["entry"], t["exit_price"]],
                mode="lines+markers", showlegend=False,
                line=dict(color=outcome_color.get(t["outcome"], C["muted"]), width=1.5),
                marker=dict(size=[10, 8], symbol=[entry_symbol, "x"],
                            color=outcome_color.get(t["outcome"], C["muted"])),
                hovertemplate=(f"{t['grade']} {t['setup']} {t['direction']}<br>"
                               f"Entrée {t['entry']:.2f} → {t['outcome']} {t['exit_price']:.2f}"
                               f"<br>R {t['result_R']:+.2f}<extra></extra>")))
            drawn += 1
        if drawn == 0:
            st.caption(f"Aucun signal historique sur {detail_tf} dans la fenêtre affichée "
                       "(choisis M1 ou M5, ou élargis les bougies chargées).")

    # Focus : signal sélectionné dans la table d'historique → entrée + SL/TP surlignés
    if focused_trade and focused_trade["time"] in view.index:
        ft = focused_trade
        fig.add_hline(y=ft["sl"], line=dict(color=C["down"], width=1, dash="dot"))
        fig.add_hline(y=ft["tp"], line=dict(color=C["up"], width=1, dash="dot"))
        fig.add_trace(go.Scatter(
            x=[ft["time"]], y=[ft["entry"]], mode="markers+text",
            marker=dict(size=18, symbol="circle-open", color=C["ink"], line=dict(width=2)),
            text=["entrée"], textposition="top center", showlegend=False,
            hovertemplate=(f"Entrée {ft['grade']} {ft['setup']} {ft['direction']} "
                           f"@ {ft['entry']:.2f}<br>SL {ft['sl']:.2f} · TP {ft['tp']:.2f}"
                           f"<extra></extra>")))

    fig.update_layout(
        height=580, margin=dict(l=10, r=10, t=10, b=10),
        paper_bgcolor=C["surface"], plot_bgcolor=C["surface"],
        font=dict(color=C["ink2"], family='system-ui, "Segoe UI", sans-serif'),
        xaxis=dict(gridcolor=C["grid"], linecolor=C["axis"], rangeslider_visible=False),
        yaxis=dict(gridcolor=C["grid"], linecolor=C["axis"], side="right",
                   tickformat=",.2f"),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, x=0),
        hovermode="x unified",
        # Navigation type TradingView : glisser = déplacer, molette = zoom.
        dragmode="pan",
        # Conserve le zoom/déplacement de l'utilisateur à travers l'auto-refresh
        # (tant que symbole+timeframe ne changent pas).
        uirevision=f"{symbol}|{detail_tf}",
    )
    st.plotly_chart(
        fig, width="stretch",
        config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False,
                "modeBarButtonsToRemove": ["select2d", "lasso2d"]},
    )

    with st.expander(f"Derniers setups détectés ({detail_tf})"):
        recent = last_signals(df, max_bars_ago=CHART_BARS)[:12]
        if recent:
            st.dataframe(pd.DataFrame([{
                "Heure (broker)": s["time"], "Setup": s["setup"],
                "Sens": s["direction"] or "—", "Clôture": f"{s['price']:,.2f}",
                "Il y a (bougies)": s["bars_ago"],
            } for s in recent]), hide_index=True, width="stretch")
        else:
            st.caption("Aucun setup sur la fenêtre affichée.")


# ---------------------------------------------------------------- Historique & performance
st.subheader("📜 Historique & performance")
jsym = journal_df[journal_df["symbol"] == symbol] if not journal_df.empty else journal_df
# Ne mélange pas des trades jugés sous des paramètres différents : les stats affichées
# correspondent au R:R actuellement sélectionné (les autres restent dans le CSV).
if not jsym.empty and "rr" in jsym.columns:
    jsym = jsym[jsym["rr"] == round(target_rr, 2)]
    st.caption(f"Stats filtrées sur R:R = 1:{target_rr:g} (paramètre actuel).")
perf = performance(jsym.to_dict("records"))

m = st.columns(5)
m[0].metric("Trades résolus", perf["resolved"])
m[1].metric("Win rate", f"{perf['win_rate']:.0%}")
m[2].metric("Expectancy (R)", f"{perf['expectancy']:+.2f}")
m[3].metric("Total R", f"{perf['total_R']:+.2f}")
m[4].metric("En cours", perf["open"])

if perf["by_grade"]:
    st.dataframe(pd.DataFrame([
        {"Grade": g, "Trades": d["trades"], "Win rate": f"{d['win_rate']:.0%}",
         "Total R": f"{d['total_R']:+.2f}"} for g, d in perf["by_grade"].items()
    ]), hide_index=True)

if jsym.empty:
    st.caption("Aucun signal enregistré pour l'instant. Ils s'ajouteront au fil des sessions.")
else:
    disp = jsym.sort_values("time", ascending=False).head(100).reset_index(drop=True)
    ids = disp["signal_id"].tolist()
    table = pd.DataFrame({
        "": disp["outcome"].map(lambda o: OUTCOME_ICON.get(o, "")),
        "Heure": disp["time"], "TF": disp["tf"], "Setup": disp["setup"],
        "Sens": disp["direction"], "Grade": disp["grade"],
        "Entrée": disp["entry"], "SL": disp["sl"], "TP": disp["tp"],
        "R": disp["result_R"], "Bougies": disp["bars_held"], "Résultat": disp["outcome"],
    })
    st.caption("Clique une ligne pour localiser précisément son entrée sur le chart ci-dessus.")
    event = st.dataframe(table, hide_index=True, width="stretch",
                         on_select="rerun", selection_mode="single-row")
    rows = event.selection.rows if event and event.selection else []
    if rows and ids[rows[0]] != st.session_state.get("focused_signal_id"):
        st.session_state["focused_signal_id"] = ids[rows[0]]
        st.rerun()  # redraw pour que le chart (au-dessus) prenne en compte la sélection

    fid = st.session_state.get("focused_signal_id")
    if fid:
        if fid not in history_by_id:
            st.caption("⚠ Ce signal est hors de la fenêtre de bougies chargée : "
                       "non affichable sur le chart (élargis « Bougies chargées »).")
        if st.button("Effacer la sélection"):
            st.session_state.pop("focused_signal_id", None)
            st.rerun()


# ---------------------------------------------------------------- Recherche (backtest long)
def _run_research(symbol: str, bars_m1: int, commission: float, contract: float) -> dict:
    """Backtest long : charge un historique profond, rejoue le pipeline complet,
    déduit la commission et découpe calibration/validation (out-of-sample)."""
    tf_counts = {"M1": bars_m1, "M5": max(300, bars_m1 // 5),
                 "M15": max(300, bars_m1 // 15), "H1": max(200, bars_m1 // 60)}
    rframes: dict[str, pd.DataFrame | None] = {}
    for tf, n in tf_counts.items():
        raw = data.get_candles(symbol, tf, n)
        rframes[tf] = detect_setups(compute_bbma(raw)) if raw is not None else None
    rframes, _ = apply_snd(rframes, SCALP_CONTEXT_TF, SCALP_TRIGGER_TFS)
    rframes, _ = apply_breakout(rframes, BRT_TFS)
    ctx = rframes.get(SCALP_CONTEXT_TF)
    smc = (fvg_zones(ctx) + ob_zones(ctx)) if ctx is not None else []

    trades = scalp_history(
        rframes, symbol=symbol, context_tf=SCALP_CONTEXT_TF, trigger_tfs=SCALP_TRIGGER_TFS,
        sl_atr_mult=sl_atr_mult, target_rr=target_rr, include_reversal=include_reversal,
        active_setups=active_setups, strict_h1_trend=strict_h1_trend, smc_zones=smc,
    )
    trades = apply_commission(trades, commission, contract)
    m1 = rframes.get("M1")
    return {
        "bars_loaded": 0 if m1 is None else len(m1),
        "period": (str(m1.index[0]), str(m1.index[-1])) if m1 is not None and len(m1) else None,
        "commission": commission,
        "trades": trades,
        "split": split_performance(trades),
        "overall": performance(trades),
    }


if run_research:
    with st.spinner("Backtest recherche en cours (chargement + rejeu complet)…"):
        st.session_state["research"] = _run_research(
            symbol, research_bars, commission, contract_size)

if "research" in st.session_state:
    res = st.session_state["research"]
    st.subheader("🔬 Recherche — backtest long (R net de commission)")
    if res["period"]:
        st.caption(f"{res['bars_loaded']:,} bougies M1 chargées — du {res['period'][0]} au "
                   f"{res['period'][1]} · commission {res['commission']:g} $/lot déduite. "
                   "Règle : ajuste tes seuils sur la **calibration**, ne juge que sur la "
                   "**validation** — sinon tu mesures ton propre overfitting.")
    halves = st.columns(2)
    for col, (name, p) in zip(halves, res["split"].items()):
        with col:
            st.markdown(f"**{name.capitalize()}** — {p['resolved']} trades résolus")
            m = st.columns(3)
            m[0].metric("Win rate", f"{p['win_rate']:.0%}")
            m[1].metric("Expectancy (R)", f"{p['expectancy']:+.2f}")
            m[2].metric("Total R", f"{p['total_R']:+.2f}")
    rows_r = []
    all_setups = sorted(set(res["split"]["calibration"]["by_setup"])
                        | set(res["split"]["validation"]["by_setup"]))
    for s in all_setups:
        cal = res["split"]["calibration"]["by_setup"].get(s, {})
        val = res["split"]["validation"]["by_setup"].get(s, {})
        rows_r.append({
            "Setup": s,
            "Calib. trades": cal.get("trades", 0),
            "Calib. WR": f"{cal.get('win_rate', 0):.0%}",
            "Calib. R": f"{cal.get('total_R', 0):+.2f}",
            "Valid. trades": val.get("trades", 0),
            "Valid. WR": f"{val.get('win_rate', 0):.0%}",
            "Valid. R": f"{val.get('total_R', 0):+.2f}",
        })
    if rows_r:
        st.dataframe(pd.DataFrame(rows_r), hide_index=True, width="stretch")
    else:
        st.caption("Aucun trade sur la période chargée.")


# ---------------------------------------------------------------- Positions
st.subheader(f"Positions ouvertes — {symbol}")
positions = data.get_positions(symbol)
if positions.empty:
    st.caption("Aucune position ouverte.")
else:
    st.dataframe(positions.rename(columns={
        "ticket": "Ticket", "time": "Ouverture", "type": "Sens", "volume": "Lots",
        "price_open": "Prix d'entrée", "sl": "SL", "tp": "TP",
        "price_current": "Prix actuel", "profit": "P/L",
    }), hide_index=True, width="stretch")

st.caption("BBMA Gold Dashboard — outil d'aide à la décision. "
           "Aucun signal n'est un conseil d'investissement.")
