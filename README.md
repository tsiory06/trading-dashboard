# BBMA Gold Dashboard

Aide visuelle au trading du gold (XAUUSD) selon la méthode BBMA (Bollinger Bands
+ Moving Averages, Oma Ally), connectée en **lecture seule** au terminal
MetaTrader 5 local. Ne passe aucun ordre.

## Lancement

Double-clique sur **`run_dashboard.bat`** — le dashboard s'ouvre sur
<http://localhost:8501>. Prérequis : MetaTrader 5 ouvert (ou il sera lancé
automatiquement) et connecté à ton broker.

Arrêt : ferme la fenêtre de console (ou `Ctrl+C` dedans).

## Ce que le dashboard affiche

- **En-tête (temps réel ~1s)** : prix bid, **spread**, balance, équité, P/L flottant,
  nombre de positions. Le spread sert de garde : sur un compte 0 spread, un écart notable
  signale une news → avertissement « ne pas scalper ».
- **SND « zone dans zone » (signal principal)** : zones offre/demande détectées sur M15
  (base de consolidation + impulsion) et dessinées sur le chart ; quand le prix revient
  toucher une zone fraîche, une **cassure de structure (BOS/CHoCH)** sur M1/M5 dans le sens
  de la réaction déclenche un signal **SND**, avec **SL structurel derrière la zone** et TP
  au R:R choisi. Tendance M15 respectée. Un setup BBMA proche du même sens → grade **A+**.
- **Breakout & Retest (M1)** : détection d'un **range d'origine** (« Zone Noire » : σ des
  clôtures compressée + borne touchée ≥ 2 fois), d'une **impulsion durable** (> 10 bougies
  directionnelles, anti-spike), puis d'un **retour tester l'ancienne borne** (« Zone Rouge »)
  confirmé par un BOS ou une cassure de trendline → signal **Retest**, SL derrière la Zone
  Rouge. Les deux zones sont dessinées sur le chart M1.
- **Scalp BBMA (confluence bonus)** : les setups Re-entry/CSAK sur M1/M5 alignés sur le
  contexte M15 restent détectés, avec **grade** (A+/A), entrée, **SL/TP via ATR** et **R:R**.
- **Stratégies actives** : un sélecteur dans la sidebar active/désactive chaque source de
  signaux (SND / Breakout-Retest / BBMA) — panneau, alertes et backtest suivent. Autres
  réglages : × ATR du stop, R:R visé, spread max, reversals.
- **Scanner** : pour chaque timeframe (M1/M5/M15 par défaut), la tendance vs EMA50 et le
  dernier setup BBMA détecté (sur bougies clôturées).
- **Chart (type TradingView)** : bougies + BB(20,2), EMA50, WMA 5/10 high & low, setups
  annotés (▲ achat, ▼ vente). **Glisser = déplacer, molette = zoom.** Le chart **ne
  s'actualise pas tout seul** (pour ne pas t'interrompre pendant que tu le manipules) : il se
  met à jour quand tu changes de symbole/TF ou via le bouton **🔄 Rafraîchir le chart**. Le
  prix et les signaux, eux, continuent de se rafraîchir en direct.
- **Historique & performance** : chaque signal scalp est **backtesté** (TP ou SL touché en
  premier) et **enregistré** dans `data/scalp_journal.csv` — win rate, expectancy (R), total R,
  par grade. Les stats affichées sont **filtrées sur le R:R actuel** (changer un slider ne
  réécrit plus les trades passés). Le bouton **« 📜 Historique sur le chart »** trace, pour
  chaque signal passé, le trajet **entrée → sortie** (vert = TP, rouge = SL, gris = en cours).
  **Clique une ligne** de la table pour localiser son entrée sur le chart.
- **🔬 Recherche (backtest long)** : charge 5 000 à 50 000 bougies M1, rejoue toutes les
  stratégies, **déduit la commission** ($/lot) et découpe les résultats en
  **calibration / validation** (out-of-sample). Règle d'or : ajuste tes seuils sur la
  calibration, ne juge la stratégie que sur la validation.
- **Alertes** : toast + son Windows, en priorité sur les entrées de scalp confluentes.
- **Positions** : tes positions ouvertes sur le symbole.

## Setups détectés (simplifications assumées)

| Setup | Idée |
|---|---|
| Extreme en formation | clôture hors BB + mèche au-delà de WMA10 → excès |
| Extreme (confirmé) | retour dans les MA après l'excès |
| Re-entry | pullback vers WMA10 dans le sens de l'EMA50, puis reprise |
| CSAK | bougie momentum qui casse WMA5 + BB mid |
| MHV | consolidation (bandes qui se resserrent) après un extreme |

Les seuils sont ajustables dans `bbma/setups.py` (constantes en tête de fichier).

## Structure

- `app.py` — interface Streamlit
- `bbma/data.py` — accès MT5 (candles, compte, positions)
- `bbma/indicators.py` — calculs BB / EMA / WMA / ATR
- `bbma/setups.py` — règles de détection des setups + confluence scalp
- `bbma/structure.py` — structure de marché (swings, BOS/CHoCH)
- `bbma/snd.py` — zones offre/demande M15 + moteur « zone dans zone »
- `bbma/breakout.py` — Breakout & Retest M1 (Zone Noire / Zone Rouge)
- `bbma/backtest.py` — backtest point-in-time des signaux + performance
- `bbma/store.py` — journal persistant (`data/scalp_journal.csv`)
- `docs/specs/` — specs de conception

## Réinstaller les dépendances

```
py -3.12 -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
```
