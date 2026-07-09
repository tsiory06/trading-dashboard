# Dashboard BBMA Gold — Design

**Date** : 2026-07-06 · **Demandeur** : Tsiory · **Statut** : approuvé (plan validé en conversation)

## Besoin

Aide visuelle au trading du gold (XAUUSD) selon la méthode BBMA (Oma Ally) :
voir en un coup d'œil la tendance et les setups BBMA sur plusieurs timeframes,
avec le chart annoté et l'état du compte, sans devoir scanner MT5 à la main.

**Critères d'acceptation :**
1. Le dashboard tourne en local (`streamlit run app.py`) et se connecte au terminal MT5 déjà installé.
2. Scanner multi-timeframes (M15/H1/H4/D1 par défaut) : tendance vs EMA50 + dernier setup détecté.
3. Chart candlestick XAUUSD avec BB(20,2), EMA50, WMA 5/10 high & low, setups annotés.
4. Panneau compte : balance, équité, P/L flottant, positions ouvertes.
5. Auto-refresh configurable + alerte (toast + son) quand un nouveau setup apparaît.
6. Le dashboard **n'exécute aucun ordre** — outil d'aide à la décision uniquement.

## Hors périmètre

Trading automatique, backtest chiffré, autres stratégies que BBMA, multi-comptes.

## Architecture

```
bbma-dashboard/
├── app.py               # UI Streamlit (page unique)
├── bbma/
│   ├── data.py          # connexion MT5, candles, compte, positions
│   ├── indicators.py    # BB, EMA, WMA — calculs purs (pandas)
│   └── setups.py        # détection Extreme / Re-entry / CSAK / MHV — pur
├── .streamlit/config.toml  # thème sombre
├── run_dashboard.bat    # lanceur double-clic
└── venv/                # Python 3.12 + MetaTrader5, streamlit, plotly, pandas
```

- `indicators.py` et `setups.py` sont **purs** (DataFrame → DataFrame) : testables
  sans MT5, réutilisables si on change d'UI.
- Accès données : package `MetaTrader5` en direct (le MCP n'est utilisable que par
  Claude en session). Le MCP reste l'outil de Claude pour l'analyse/les ordres à la demande.
- Lecture seule côté MT5 : aucun appel `order_send`.

## Règles BBMA implémentées (bougies clôturées uniquement)

| Setup | Règle (achat ; vente = miroir) |
|---|---|
| Extreme (zone) | clôture sous BB basse **et** mèche sous WMA10 low → excès vendeur |
| Extreme (confirmé) | zone extreme dans les 3 dernières bougies, puis clôture de retour au-dessus de WMA5 low |
| Re-entry | tendance haussière (clôture > EMA50), pullback ayant touché WMA10 low sur les 5 dernières bougies, puis clôture au-dessus de WMA5 high |
| CSAK | bougie momentum : clôture au-dessus de WMA5 high et de la BB mid, corps ≥ 60 % du range et ≥ 1,2× le corps moyen (10 bougies) |
| MHV | après un extreme (≤ 10 bougies), contraction des bandes + petits corps |

Ces règles sont des simplifications assumées de la méthode manuelle — affinables
dans `setups.py` (constantes nommées en tête de fichier).

## Décisions

- **Streamlit + Plotly** : le plus simple qui répond au besoin (KISS) ; pas de backend custom.
- **Thème sombre** validé dataviz : bougies vert `#0ca30c` / rouge `#d03b3b` (statut, icône+texte en plus de la couleur), EMA50 jaune `#c98500`, MA High bleu `#3987e5`, MA Low violet `#9085e9`, BB gris `#898781`.
- Son d'alerte via `winsound` (stdlib) — pas de dépendance en plus.
