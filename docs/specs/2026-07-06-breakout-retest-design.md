# Breakout & Retest M1 (Zone Noire / Zone Rouge) — setup « Retest »

Spec de conception. Statut : **approuvée** (plan validé). Date : 2026-07-06.
Source : spécification algorithmique stricte fournie par l'utilisateur.

## 1. La stratégie (3 étapes, à chaque clôture M1)

1. **Déclencheur (T0)** : cassure haussière du dernier lower-high (BOS) d'une micro-correction,
   OU cassure en clôture d'une trendline descendante (droite des 2 derniers sommets confirmés).
   Le creux récent = **Zone Rouge** (entrée potentielle). Sans déclencheur → stop (aucun calcul).
2. **Scan rétroactif ≤ 50 bougies** :
   - **Phase B — Zone Noire (range d'origine)** : sous-segment d'au moins `RANGE_MIN_BARS`
     bougies, compressé (σ des clôtures < `RANGE_ALPHA_ATR`×ATR), dont le plafond a été touché
     ≥ `RANGE_MIN_TOUCHES` fois (tolérance `TOUCH_TOL_ATR`×ATR).
   - **Phase A — Impulsion durable** : entre la fin du range et T-1 : ≥ `IMPULSE_MIN_BARS`
     bougies, majorité de corps directionnels ≥ `IMPULSE_BODY_MAJ`, pente OLS > 0 (achat),
     extraction nette au-delà du plafond (≥ `EXTRACT_ATR`×ATR).
3. **Confluence** : |creux Zone Rouge − plafond Zone Noire| ≤ `ALIGN_TOL_ATR`×ATR →
   breakout-retest prouvé → signal **Retest** (symétrique côté vente sur le plancher du range).

Niveaux : SL structurel = creux Zone Rouge ∓ `SL_BUFFER_ATR`×ATR (via `structural_levels`
partagé avec SND) ; TP = risque × R:R (sidebar).

## 2. Maths / efficacité (livrable 1)

- **Évaluation paresseuse** : les Étapes 2-3 ne tournent QUE sur les bougies où un déclencheur
  existe (exigence de la spec). En M1 sur 1000 bougies, quelques dizaines d'évaluations à
  O(50) chacune → négligeable, pas de lag.
- **Compression** : `rolling(RANGE_MIN_BARS).std()` des clôtures **précalculée une fois en
  O(n)** ; la recherche du range = balayage descendant des fins de segment candidates dans
  [T-50, T-15], test O(1) sur la std précalculée, puis comptage vectorisé des touches
  (`high ≥ max(high)−tol` sur la tranche numpy) pour le premier segment compressé trouvé.
- **Impulsion** : part de corps verts = `mean(close>open)` sur la tranche ; pente =
  `np.polyfit(arange(k), closes, 1)[0]` sur ≤ 35 points.
- **Anti-doublon** : cooldown de `RED_LOOKBACK` bougies entre deux signaux de même sens.

## 3. No-repaint / anti-lookahead

Pivots décalés de `SWING_LOOOKBACK` (structure.py), trendline sur 2 pivots **confirmés**,
scan strictement passé, décision à la clôture de T0. Propriété testée : recalculer sur un
DataFrame tronqué à T0 donne exactement les mêmes signaux ≤ T0 que sur le DataFrame complet.

## 4. Sorties (livrable 3)

`add_breakout_retest(df)` → `(df_enrichi, zones)` :
- colonnes `brt_buy` / `brt_sell` / `brt_sl` ;
- `zones` = liste de rectangles prêts pour le chart :
  `{"kind": "range"|"retest", "direction": achat/vente, "top", "bottom", "start", "end"}`
  (Zone Noire = range gris ; Zone Rouge = retest coloré).

## 5. Intégration

- `setups.py` : « Retest » dans `SCALP_TRIGGERS`/`SETUP_COLUMNS` ;
  `STRUCTURAL_SL_COLS = {"SND": "snd_sl", "Retest": "brt_sl"}` généralise le SL structurel ;
  paramètre `active_setups` (toggles de stratégies).
- `backtest.py` : mêmes déclencheurs ; SL structurel via le même mapping ; `active_setups`.
- `app.py` : enrichissement M1 (`BRT_TFS=("M1",)`), **multiselect « Stratégies actives »**
  (SND / Breakout-Retest / BBMA, défaut toutes) filtrant panneau + alertes + backtest,
  rectangles Zone Noire/Rouge via le toggle zones existant.

## 6. Constantes (tête de breakout.py, calibrables au backtest)
`LOOKBACK=50`, `RANGE_MIN_BARS=12`, `RANGE_ALPHA_ATR=0.6`, `TOUCH_TOL_ATR=0.3`,
`RANGE_MIN_TOUCHES=2`, `IMPULSE_MIN_BARS=10`, `IMPULSE_BODY_MAJ=0.6`, `EXTRACT_ATR=1.0`,
`RED_LOOKBACK=10`, `ALIGN_TOL_ATR=0.5`, `SL_BUFFER_ATR=0.25`, `USE_TRENDLINE=True`.

## 7. Vérification par preuve
Cas nominal achat + vente fabriqués ; cas anti (pas de range, spike, non-alignement, BOS
isolé) ; trendline ; no-repaint (tronqué vs complet) ; toggles ; non-régression ; boot.
