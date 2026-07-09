# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Read-only Streamlit dashboard for visually assisting XAUUSD (gold) trading with the
BBMA method (Bollinger Bands + Moving Averages, Oma Ally). It reads live data from a
**local MetaTrader 5 terminal** and **never places orders** — this is a decision-support
tool only. UI text is in French.

## Commands

```powershell
# Run the dashboard (opens http://localhost:8501, launches MT5 if closed)
run_dashboard.bat
# or directly:
venv\Scripts\streamlit run app.py

# Recreate the environment
py -3.12 -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
```

There is no test suite, linter, or build step configured.

## Prerequisites

MetaTrader 5 must be installed and logged in to a broker. `bbma/data.py` attaches to the
running terminal via the `MetaTrader5` package (`mt5.initialize()` launches it if closed).
Because it depends on a live local MT5 connection, the app **cannot run headless in CI or
on non-Windows** — `data.connect()` returns False and the app calls `st.stop()`. Sound
alerts use `winsound` (Windows-only, guarded by a try/except import).

## Architecture

Pipeline per timeframe, driven from [app.py](app.py):

```
data.get_candles()  →  compute_bbma()  →  detect_setups()  →  last_signals()/trend_label()
   (MT5 OHLC)          (indicator cols)   (boolean setup cols)   (rendered in UI)
                                                     │
                                     scalp_signals(frames)  →  Scalp BBMA panel
                            (multi-TF confluence M15 ctx → M1/M5 triggers + ATR SL/TP)
                                                     │
                             snd.apply_snd(frames)  →  snd_buy/sell columns + M15 zones
              (M15 supply/demand zones + zone-in-zone BOS/CHoCH engine — the PRIMARY strategy)
                                                     │
                     backtest.scalp_history(frames) → store.upsert_journal → data/scalp_journal.csv
                     (all past confluent signals, resolved TP/SL, point-in-time; performance stats)
```

- **[bbma/data.py](bbma/data.py)** — the *only* module that touches MT5. All other logic is
  pure pandas. Candles are indexed by broker server time (not local time). `TIMEFRAMES`
  maps string labels (`"M15"`, `"H1"`, …) to `mt5.TIMEFRAME_*` constants.
- **[bbma/indicators.py](bbma/indicators.py)** — pure functions adding BBMA columns:
  `bb_up/bb_mid/bb_low` (Bollinger 20,2), `ema50`, WMA 5/10 computed separately on
  **highs** (`ma5_high`/`ma10_high`) and **lows** (`ma5_low`/`ma10_low`), and `atr`
  (Wilder ATR 14, used only for scalp SL/TP sizing). Indicator periods are constants at the top.
- **[bbma/setups.py](bbma/setups.py)** — pure functions detecting setups (Extreme, Re-entry,
  CSAK, MHV) as boolean columns, then flattening them to signal dicts. **Detection tuning
  thresholds are the constants at the top of this file** (including the `SCALP_*` scalp
  thresholds). `SETUP_COLUMNS` defines display priority. UI-facing direction values are the
  French strings `BUY = "achat"` / `SELL = "vente"`.
  - **`scalp_signals(frames, ...)`** — multi-TF confluence for scalping: takes the *dict of
    per-TF DataFrames*, keeps only M1/M5 Re-entry/CSAK triggers whose direction matches the
    M15 EMA50 trend (grade A; A+ if M15 also gave a matching BBMA signal recently), and
    computes ATR-based entry/SL/TP/R:R. Optional `include_reversal` adds counter-trend Extreme
    setups confirmed by M15 over-extension. Still pure — no MT5.
  - **`confluence_grade(...)` + `scalp_levels(...)`** are the shared, single-source rule and
    level math. **Both `scalp_signals` (live) and `backtest.scalp_history` call them** — change
    the grading/SL-TP rule here only.
- **[bbma/structure.py](bbma/structure.py)** — pure market structure: causal swings (a pivot
  with lookback L is only "known" L bars later — columns are shifted accordingly), running
  `struct_bias`, and `bos_buy/sell` / `choch_buy/sell` events detected on the breaking close.
- **[bbma/snd.py](bbma/snd.py)** — **the user's primary manual strategy, automated**: supply/
  demand zones on M15 (consolidation base + impulsive departure, freshness via mitigation/age/
  touches) and the "zone dans zone" engine — price re-enters an active zone, then a structure
  break (BOS/CHoCH from structure.py) on M1/M5 in the reaction direction fires an `snd_buy/sell`
  signal with a **structural SL behind the zone** (`snd_sl`), not an ATR stop. Also emits
  `bbma_bonus_buy/sell` (BBMA setup nearby → grade A→A+). `apply_snd(frames)` enriches trigger
  frames and returns the zone list for chart rectangles. Zones only become active at their
  formation close (`formed_time`) — anti-lookahead, tested.
- **[bbma/breakout.py](bbma/breakout.py)** — pure, "Breakout & Retest" strategy on M1 (user
  spec): lazy evaluation — the 50-bar lookback only runs on bars with a trigger (BOS from
  structure.py OR a 2-pivot trendline cross via `_trendline_break`). Validates an origin
  range ("Zone Noire": rolling-std compression precomputed O(n) + ≥2 touches of the bound),
  a durable impulse (≥10 bars, body majority, OLS slope, net extraction), and the recent
  trough/peak ("Zone Rouge") realigning with the old bound. Emits `brt_buy/sell` + `brt_sl`
  (structural SL) and rectangle coords for both zones. No-repaint: tested truncated-vs-full.
- **Strategy toggles**: sidebar multiselect maps display names to setup labels via
  `STRATEGY_SETUPS` (app.py); `active_setups` param threads through `scalp_signals` and
  `scalp_history` — panel, alerts, and backtest all honor it. `STRUCTURAL_SL_COLS` in
  setups.py maps structural-SL setups ("SND"→`snd_sl`, "Retest"→`brt_sl`) — extend it when
  adding a new zone-based strategy instead of special-casing.
- **Live/backtest signal parity is an invariant.** Both sides dedupe multiple triggers on
  the same (bar, direction) to the highest-priority setup (`TRIGGER_PRIORITY` in setups.py)
  and derive the "Ultra" super-confluence grade from the pre-dedup co-trigger set
  (`co_setups` in `backtest._triggers`, grouped signals in `scalp_signals`). If you add a
  grade or filter, implement it on BOTH paths or the panel will show grades the journal
  can never measure. The H1 strict-trend filter requires H1 in `frames` — app.py auto-loads
  it (`loaded_tfs`) precisely so the toggle can't become a silent no-op.
- **Journal identity includes params**: `signal_id` embeds `rr`/`slx`, so changing sliders
  creates new rows instead of rewriting past trades; the Historique section filters stats
  to the currently selected R:R.
- **Research mode** (sidebar 🔬): loads a deep M1 history (5k–50k bars) on demand, replays
  the full pipeline, deducts commission via `backtest.apply_commission` (per-lot cost →
  price units via contract size → R fraction via stop distance), and reports
  `split_performance` (chronological 70/30 calibration/validation). Judge strategies on the
  validation half only.
- **[bbma/backtest.py](bbma/backtest.py)** — pure. `scalp_history(frames)` replays *every*
  confluent scalp signal over the loaded candles and resolves each to TP/SL/"en cours" by
  walking forward on the trigger TF. **Point-in-time / no lookahead is the critical invariant**:
  the M15 context for a trigger at time `t` is the last M15 bar *closed by `t`*, joined via
  `pandas.merge_asof` on M15 **close** time (open + tf duration). Intrabar SL+TP tie → SL wins
  (conservative). `performance(trades)` aggregates win rate / expectancy / total-R by grade & setup.
- **[bbma/store.py](bbma/store.py)** — the only module besides `data.py` that does I/O (disk).
  `load_journal()` / `upsert_journal()` persist trades to `data/scalp_journal.csv`, upserting by
  `signal_id` so a trade's outcome updates from "en cours" to resolved without duplicating. Atomic
  write (temp + `os.replace`). Called from app.py **main flow only** (not the 3s fragment).
- **[app.py](app.py)** — all Streamlit UI + Plotly chart. The dataviz color palette `C` and
  layout constants live at the top.

### Conventions that matter

- **Setups are detected only on *closed* candles.** `last_signals()` drops the last row
  (`df.iloc[:-1]`) because it is the still-forming candle; `trend_label()` uses `iloc[-2]`.
  Preserve this when changing signal logic — do not signal off the live bar.
- **No global auto-refresh — everything periodic lives in fragments.** There is deliberately
  **no `st_autorefresh`**. Two `@st.fragment(run_every=...)` drive updates independently, and
  a fragment's timed rerun reruns *only that fragment*, never the full script:
  - `live_header` (`run_every="1s"`) — price / spread / P-L / positions.
  - `live_signals` (`run_every=f"{refresh_s}s"`, default 3s) — reloads frames and renders the
    scalp panel + scanner + alerts.
  Each loads its own data (`@st.cache_data(ttl=2)` in `load_tf` dedups the MT5 calls).
  `live_header` publishes the spread into `st.session_state` (`scalp_spread`,
  `scalp_spread_wide`) because `live_signals` runs in a separate execution context.
- **The chart is intentionally OUTSIDE any auto-refreshing fragment.** It renders in the main
  script body, so the fragment timers never redraw it — it only re-renders on a full rerun
  (changing symbol/TF/count, or the "🔄 Rafraîchir le chart" button → `st.rerun()`). This is
  what keeps zoom/pan uninterrupted while the user manipulates it. `uirevision=f"{symbol}|
  {detail_tf}"` additionally preserves the view across those full reruns; `dragmode="pan"` +
  `scrollZoom` give TradingView-style navigation.
- Alerts de-duplicate through `st.session_state.seen_alerts`, keyed by
  `symbol|tf|time|setup|direction`, so a setup fires a toast/beep once. `ALERT_SETUPS` (in
  app.py) controls which setup types alert and get chart markers.
- Keep MT5 access confined to `bbma/data.py`; keep `indicators.py` and `setups.py` pure and
  independently testable against plain OHLC DataFrames.

## Reference

Design spec: [docs/specs/2026-07-06-bbma-dashboard-design.md](docs/specs/2026-07-06-bbma-dashboard-design.md).
The setup rules are deliberate simplifications of the BBMA method — see the table in
[README.md](README.md) for the trading idea behind each one.
