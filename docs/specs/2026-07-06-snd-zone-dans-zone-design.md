# SND « zone dans zone » — signal principal du dashboard, BBMA en confluence bonus

Spec de conception. Statut : **approuvée** (plan validé). Date : 2026-07-06.
Prolonge les specs scalp-bbma-confluence et scalp-journal-backtest.

## 1. Besoin

Automatiser la **stratégie manuelle SND** de l'utilisateur (c'est le but d'origine du projet) :

1. Trouver une **zone offre/demande** sur un TF supérieur (M15) ;
2. Quand le prix **touche la zone**, chercher une confirmation **BOS/CHoCH** sur TF
   inférieur (M1/M5) — le « zone dans zone » ;
3. Entrée à la confirmation, **dans le sens de la tendance** ;
4. Les setups BBMA existants deviennent une **confluence bonus** (grade A → A+),
   rien n'est filtré (le volume d'opportunités est préservé).

## 2. Critères d'acceptation

1. Zones SND M15 détectées (base + impulsion), avec fraîcheur (mitigation, touches, âge).
2. Signal « SND » émis sur M1/M5 quand : zone active touchée + CHoCH dans le sens de la
   réaction dans une fenêtre de `CONFIRM_MAX_BARS` bougies, bougies clôturées uniquement.
3. **SL structurel** = distal de la zone ∓ buffer ATR ; TP = risque × R:R (sidebar).
4. Respect de la tendance M15 via la mécanique de confluence existante (point-in-time au
   backtest via merge_asof, comme les autres setups).
5. Grade A+ si confluence BBMA : setup M15 confirmant (mécanique existante) **ou** setup BBMA
   même sens sur le TF déclencheur dans les `BBMA_BONUS_BARS` dernières bougies.
6. Zones dessinées sur le chart (rectangles translucides), toggle sidebar.
7. Backtest/journal/overlay historique fonctionnent tels quels avec les trades SND ;
   `performance.by_setup` compare « SND » vs « Re-entry » vs « CSAK ».
8. **Anti-lookahead** : une zone n'est active qu'après sa formation complète ; un swing n'est
   connu que SWING_LOOKBACK bougies plus tard ; un CHoCH qu'à la clôture qui casse.

## 3. Modules

### `bbma/structure.py` (pur)
- `add_structure(df)` : colonnes `swing_high_px`/`swing_low_px` (dernier swing confirmé,
  décalé de L=2 → causal), `struct_bias` (achat/vente/None), `bos_buy/sell`, `choch_buy/sell`.
- Suivi d'état itératif (n ≤ 1000 bougies, coût négligeable) : clôture > dernier swing haut
  → BOS (si biais achat) ou CHoCH achat (si biais vente) ; symétrique bas. Après cassure d'un
  niveau, il est consommé (il faut un nouveau swing pour recasser).

### `bbma/snd.py` (pur)
- `snd_zones(df_m15)` → liste de zones `{kind, top, bottom, formed_time, mitigated_time,
  touches}` ; base = 1..BASE_MAX_CANDLES bougies à corps < BASE_BODY_ATR×ATR, impulsion =
  range ≥ IMPULSE_ATR×ATR clôturant au-delà de la base ; `formed_time` = clôture de
  l'impulsion ; mitigation = clôture M15 traversant le distal ; expiration ZONE_MAX_AGE.
- `apply_snd(frames, context_tf, trigger_tfs)` → enrichit les frames déclencheurs des
  colonnes `snd_buy/snd_sell`, `snd_sl`, `bbma_bonus_buy/sell` et renvoie `(frames, zones)`.
  Moteur par bougie clôturée : zone active (formée avant, non mitigée/expirée, < touches max)
  touchée → état armé ; CHoCH du sens de la réaction dans la fenêtre → signal + SL structurel.

### Intégrations
- `setups.py` : « SND » ajouté à `SCALP_TRIGGERS` et `SETUP_COLUMNS` (priorité haute) ;
  `scalp_signals` utilise le SL structurel (`snd_sl`) pour les signaux SND et l'upgrade A→A+
  via `bbma_bonus_*`.
- `backtest.py` : `("snd_buy","SND",achat)`/`("snd_sell","SND",vente)` dans `_TRIGGER_COLUMNS`,
  SL structurel embarqué, `result_R` calculé sur `|entry−sl|` (généralisé), upgrade A+ bonus.
- `app.py` : `apply_snd` après chargement des frames (fragment live + corps principal) ;
  rectangles zones sur le chart (toggle ON par défaut).

## 4. Constantes (calibrables AU BACKTEST)
`BASE_MAX_CANDLES=3`, `BASE_BODY_ATR=0.5`, `IMPULSE_ATR=1.2`, `ZONE_MAX_AGE=200`,
`ZONE_MAX_TOUCHES=2`, `CONFIRM_MAX_BARS=12`, `SL_BUFFER_ATR=0.25` (snd.py) ;
`SWING_LOOKBACK=2` (structure.py) ; `BBMA_BONUS_BARS=3` (snd.py).

## 5. Vérification par preuve
1. Anti-lookahead : zone formée APRÈS le touch → 0 signal ; swing non confirmé → pas de CHoCH.
2. Zones : base+impulsion fabriquées → zone aux bons prix ; clôture traversante → mitigée.
3. Zone dans zone : M5 descend dans une demande, lower-high puis clôture au-dessus → SND achat,
   SL sous la zone ; cas anti (pas de CHoCH / tendance M15 opposée) → 0 signal.
4. Grade : avec Re-entry BBMA proche → A+ ; sans → A.
5. Non-régression : tests jouets existants verts.
6. Impact réel : backtest MT5, perf par setup (critère de succès).

## 6. Hors périmètre v1
Cassure de trendline (v2 si CHoCH trop strict), zones H1, re-fresh des zones après flip,
commission dans le R.
