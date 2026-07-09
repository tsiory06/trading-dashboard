# Scalp BBMA — confluence multi-timeframe M15 → M1/M5

Spec de conception. Statut : **en attente de validation**. Date : 2026-07-06.

## 1. Contexte & besoin

Le dashboard actuel scanne chaque timeframe **isolément** ([app.py:106](../../app.py))
et affiche « le dernier setup » par TF. Pour scalper le gold, ça ne suffit pas : un setup
M1 pris à contre-tendance du M15 est un piège. La méthode BBMA de scalping est justement
**top-down** : le M15 donne le contexte/la direction, on entre sur une confirmation M1/M5,
on vise un TP court.

**Besoin :** faire ressortir, parmi le bruit, les **entrées de scalp de qualité** — un
setup M1/M5 *aligné avec le contexte M15* — avec des niveaux Entrée / SL / TP / R:R prêts
à décider, sans jamais passer d'ordre (le dashboard reste en lecture seule).

## 2. Critères d'acceptation

1. Un nouveau panneau **« Scalp BBMA »** liste uniquement les signaux **confluents** :
   un setup déclencheur sur M1 ou M5 dont la direction est cohérente avec le contexte M15.
2. Chaque ligne affiche : TF déclencheur, setup, sens, **grade** (A / A+), **entrée**, **SL**,
   **TP**, **R:R**, **ATR**, fraîcheur (« il y a N bougies »), et un indicateur **spread**.
3. La règle de confluence est déterministe et documentée (§5.1).
4. SL/TP sont calculés à partir de l'**ATR** (§5.3) ; le R:R affiché correspond aux niveaux.
5. Les **alertes** (toast + son) ne se déclenchent que pour un signal scalp **frais**
   (dernière bougie clôturée) et **confluent**, dé-dupliqué comme aujourd'hui.
6. **Aucun ordre** n'est passé ; **détection sur bougies clôturées** uniquement (on conserve
   `df.iloc[:-1]`).
7. **Compte 0 spread (raw/ECN)** : le spread est ~0 en permanence mais **s'écarte sur les
   news**. La garde spread sert donc de **détecteur de pic** — si le spread dépasse un seuil
   bas, avertissement + signaux marqués « ⚠ spread » (moment où il ne faut pas scalper).
   La **commission** par lot (vrai coût de ce type de compte) est **hors v1** : R:R affiché **brut**.

## 3. Décisions actées (avec le demandeur)

| Sujet | Choix retenu |
|---|---|
| Périmètre | **BBMA pur** : confluence sur les setups existants, aucun nouvel indicateur de *signal*. |
| SL/TP/R:R | **Oui**, calcul auto via **ATR**. |
| Déclencheurs | **M1 et M5** déclenchent, chacun filtré par le **contexte M15**. |

## 4. Architecture — où ça se branche

On garde la séparation actuelle (MT5 dans `data.py`, logique pure ailleurs).

```
data.get_candles (+tick_volume déjà présent)
      │
compute_bbma(df)  ── +colonne "atr"                     (indicators.py)
      │
detect_setups(df)                                        (setups.py, inchangé)
      │
scalp_signals(frames, params) ── NOUVELLE fonction pure  (setups.py)
      │        ▲ croise le contexte M15 et les déclencheurs M1/M5
app.py ── panneau « Scalp BBMA » + alertes + garde spread
```

- **`indicators.py`** : nouvelle fonction pure `atr()` (Wilder, période 14) ; `compute_bbma`
  ajoute la colonne `atr`. Aucune dépendance MT5.
- **`setups.py`** : nouvelle fonction pure `scalp_signals(frames, ...)`. Elle prend le **dict
  de DataFrames par TF** (déjà construit dans app.py, [app.py:80](../../app.py)) et renvoie
  une liste de dicts de signaux scalp. Pure, testable sur des DataFrames en dur.
- **`data.py`** : ajouter **M1** à `TIMEFRAMES`.
- **`app.py`** : contrôles sidebar (seuil spread, mult. SL, R:R cible, toggle reversals),
  défauts de timeframes incluant M1/M5/M15, rendu du panneau, alertes scalp, calage du
  cache sur le refresh.

## 5. Règles précises

### 5.1 Confluence

- **Contexte** = frame M15. Tendance via `trend_label(df15)` → `haussière` / `baissière`.
- **Déclencheurs** = derniers setups **frais** (≤ `SCALP_MAX_BARS_AGO`, défaut **3**) sur M1
  et M5, via `last_signals()`. On ne retient que les setups de type
  `{Re-entry, CSAK}` (continuation de tendance).
- **Signal valide (grade A)** : `direction du déclencheur == sens de la tendance M15`
  (achat ⇔ haussière, vente ⇔ baissière).
- **Grade A+** : grade A **et** le M15 a lui-même donné un signal BBMA de même sens
  (`extreme_*`, `reentry_*` ou `csak_*`) dans les `SCALP_CTX_LOOKBACK` (défaut **10**)
  dernières bougies clôturées. Le contexte confirme la même direction → setup premium.
- **Reversals Extreme** (setup `Extreme` sur M1/M5, contre-tendance par nature) : **hors v1
  par défaut**, activables via un toggle `include_reversal`. Règle si activé : un
  `extreme_buy` M1/M5 n'est valide que si le M15 est en sur-extension basse récente
  (`extreme_zone_buy`/`extreme_buy` dans la fenêtre de lookback) ; symétrique pour la vente.
  Marqués « Reversal ».

### 5.2 Objet signal (sortie de `scalp_signals`)

```python
{
  "tf": "M5", "setup": "Re-entry", "direction": "achat", "grade": "A+",
  "time": <Timestamp bougie clôturée>, "bars_ago": 0,
  "entry": 2650.30, "sl": 2648.94, "tp": 2652.34, "rr": 1.5, "atr": 1.13,
}
```

Trié par : fraîcheur (`bars_ago`), puis grade (A+ avant A).

### 5.3 ATR, SL, TP, R:R

- `atr` = True Range lissé Wilder sur `ATR_PERIOD` (14), calculé dans `compute_bbma`.
  `TR = max(high-low, |high-close_prev|, |low-close_prev|)`.
- **Entrée** = clôture de la bougie déclencheuse (proxy du prix d'entrée au prochain open ;
  affiché « entrée ≈ »).
- **SL** = `entrée ∓ SCALP_SL_ATR_MULT × atr` (défaut mult **1.2**). Achat : en-dessous ;
  vente : au-dessus.
- **TP** = `entrée ± SCALP_SL_ATR_MULT × atr × SCALP_TARGET_RR` (R:R cible défaut **1.5**).
- **R:R affiché** = `SCALP_TARGET_RR` (les distances SL/TP en découlent, donc cohérent).
- *(Amélioration future, hors v1 : SL structurel calé sur `ma10_low`/`ma10_high` ; R:R net
  après déduction du spread.)*

### 5.3.b Rafraîchissement quasi temps réel (compte 0 spread, scalp)

Streamlit est **poll-based** (ré-exécution), pas de push tick-par-tick. **Aucun
`st_autorefresh` global** : un fragment `run_every` ne relance que lui-même, jamais toute la
page. On a donc deux fragments indépendants, et le chart hors de tout fragment.

- **En-tête prix / spread / P-L / positions** : `@st.fragment(run_every="1s")` (`live_header`)
  → ~1 s. Appels MT5 locaux et rapides.
- **Scalp + scanner + alertes** : `@st.fragment(run_every=f"{refresh_s}s")` (`live_signals`,
  défaut **3 s**, slider min **1 s**) — recharge ses propres frames. Inutile d'aller plus vite :
  les setups ne changent qu'à la clôture d'une bougie (60 s en M1).
- **Chart : HORS fragment**, dans le corps principal → **jamais redessiné par les timers**.
  Il ne se re-rend que sur action (changement symbole/TF/count, ou bouton « 🔄 Rafraîchir le
  chart » → `st.rerun()`). C'est ce qui règle le problème « le chart s'actualise pendant que
  je le manipule ». En complément, `uirevision` préserve le zoom sur les reruns pleins ;
  `dragmode="pan"` + `scrollZoom` donnent la navigation type TradingView.
- **Cache** : `@st.cache_data(ttl=2)` dans `load_tf` pour ne pas décider sur du périmé et
  dé-dupliquer les appels MT5 entre fragments.

### 5.4 Garde spread — détecteur de pic news (dans app.py, pas dans la fonction pure)

Compte **0 spread** : le spread normal est ~0, donc tout écart notable = news/faible
liquidité → **ne pas scalper**.

- `spread = ask - bid` depuis `get_price()` ([data.py:43](../../data.py), `ask` déjà dispo).
- Si `spread > SCALP_MAX_SPREAD` (sidebar, défaut **0.15**) : bannière d'avertissement +
  chaque signal scalp marqué « ⚠ spread ». On **n'empêche pas** l'affichage (outil d'aide),
  on prévient.
- **Commission** (round-turn/lot, vrai coût du compte 0 spread) : **hors v1**, R:R affiché
  brut. Enhancement future : R:R net après déduction commission (nécessite la taille de lot).

## 6. Paramètres

**Constantes (`setups.py`)** — regroupées en tête, faciles à régler :
`SCALP_MAX_BARS_AGO=3`, `SCALP_CTX_LOOKBACK=10`, `SCALP_SL_ATR_MULT=1.2`,
`SCALP_TARGET_RR=1.5`. **`indicators.py`** : `ATR_PERIOD=14`.

**Sidebar (`app.py`)** : seuil spread max (défaut **0.15**, compte 0 spread), mult. SL (ATR),
R:R cible, toggle « inclure reversals Extreme ». Défaut des timeframes du scanner :
**M1, M5, M15** (contexte + déclencheurs).

## 7. UI

Nouveau `st.subheader("Scalp BBMA")` placé **au-dessus** du scanner générique (c'est
l'info prioritaire pour scalper). Table `st.dataframe` colonnes : `TF | Setup | Sens |
Grade | Entrée ≈ | SL | TP | R:R | Il y a`. Ligne vide → caption « Aucune entrée de scalp
confluente pour le moment. » Bannière spread au-dessus si dépassement.

## 8. Hors périmètre v1 (YAGNI)

Reversals activés par défaut ; SL structurel ; VWAP/EMA-cross/Stochastique ; backtest ;
journal des trades ; passage d'ordre. Tout ça reste possible ensuite, découplé.

## 9. Plan d'implémentation (tâches courtes, 1 commit chacune)

1. `indicators.py` : `atr()` + colonne `atr` dans `compute_bbma` (+ vérif sur un df jouet).
2. `data.py` : ajouter `M1` à `TIMEFRAMES`.
3. `setups.py` : constantes scalp + `scalp_signals(frames, ...)` (grade A/A+, continuation).
4. `setups.py` : brancher l'option `include_reversal`.
5. `app.py` : sidebar (spread, mult SL, R:R, toggle) + défauts M1/M5/M15 + calage cache/refresh.
6. `app.py` : rendu panneau « Scalp BBMA » + garde spread.
7. `app.py` : alertes scalp (réutilise `seen_alerts`, clé incluant `grade`).
8. Vérif de bout en bout (voir §11) + mise à jour README/CLAUDE.md.

## 10. Risques & vigilance

- **Bruit M1** : d'où `SCALP_MAX_BARS_AGO=3` et la confluence obligatoire ; le M1 ne
  déclenche que dans le sens du M15.
- **Seuils calibrés pour TF hauts** : les setups ([setups.py:11](../../bbma/setups.py))
  peuvent nécessiter un ajustement en M1 (CSAK surtout). À observer, pas à sur-régler d'avance.
- **`tick_volume`** : non utilisé en v1 (pas de VWAP), donc pas de risque ici.
- **Fraîcheur des données** : `@st.cache_data(ttl=10)` plafonne à 10 s ; en scalp on cale
  `ttl` sur l'intervalle de refresh pour ne pas décider sur du périmé.

## 11. Vérification par preuve (avant de dire « fini »)

- **Fonctions pures** : un petit script jouet construit un DataFrame OHLC fabriqué où un
  Re-entry M5 haussier coïncide avec une tendance M15 haussière → `scalp_signals` renvoie
  1 signal grade A/A+ avec SL < entrée < TP et R:R == cible. Cas anti : même setup mais M15
  baissier → **0 signal**. Lancé à l'instant, sortie lue.
- **Bout en bout** : lancer `run_dashboard.bat` avec MT5 connecté, symbole XAUUSD, vérifier
  que le panneau s'affiche sans erreur et que les niveaux SL/TP encadrent l'entrée. (Preuve
  visuelle ; nécessite MT5 ouvert.)
