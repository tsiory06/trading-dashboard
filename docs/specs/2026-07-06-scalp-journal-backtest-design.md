# Journal & backtest des signaux scalp — historique, performance, overlay chart

Spec de conception. Statut : **en attente de validation**. Date : 2026-07-06.
Prolonge [2026-07-06-scalp-bbma-confluence-design.md](2026-07-06-scalp-bbma-confluence-design.md).

## 1. Besoin

Pouvoir **évaluer la méthode BBMA scalp** : garder l'historique des signaux, savoir si
chacun a fini en **TP ou SL**, en tirer une **performance**, et **voir sur le chart** le
trajet entrée → sortie de chaque signal passé. Plus : **cliquer un signal** pour localiser
précisément son point d'entrée sur le graphique.

## 2. Critères d'acceptation

1. **Backtest** : au chargement, tous les signaux scalp confluents présents sur les bougies
   chargées sont calculés **avec leur résultat** (TP / SL / en cours), sans biais de lookahead.
2. **Journal persistant** : ces signaux sont enregistrés dans un fichier
   (`data/scalp_journal.csv`) par upsert (clé stable), de sorte que l'historique **survit aux
   redémarrages** et s'étend au-delà de la fenêtre chargée au fil des sessions.
3. **Performance** : taux de réussite, nombre de trades, expectancy (R moyen), total R, avec
   ventilation par **grade** (A+/A) et par **setup** (Re-entry/CSAK).
4. **Overlay chart** : un bouton **« 📜 Afficher l'historique »** dessine, pour chaque trade de
   la fenêtre visible, le point d'entrée (▲/▼) **relié par un trait jusqu'au point de sortie**
   (niveau SL ou TP touché), vert si TP, rouge si SL, gris si en cours.
5. **Localiser un signal** : sélectionner un signal dans la table d'historique **surligne son
   entrée sur le chart** et recadre la vue autour (zoom sur l'entrée).
6. Périmètre = **signaux scalp confluents** (ceux du panneau 🎯 Scalp, avec entrée/SL/TP/grade).
7. Lecture seule, détection sur bougies clôturées (inchangé).

## 3. Décisions actées

| Sujet | Choix |
|---|---|
| Construction historique | **Backtest sur bougies chargées + journal CSV persistant** (upsert). |
| Périmètre | **Scalp confluents uniquement**. |
| Résultat intra-bougie ambigu | Si une bougie touche **SL et TP**, on compte **SL d'abord** (conservateur). |
| Trade non résolu en fin de données | **« en cours »**, sortie = dernier close (R non réalisé). |

## 4. Architecture

Nouveau module pur **`bbma/backtest.py`** + petit module d'I/O **`bbma/store.py`** (disque,
au même titre que `data.py` pour MT5). `setups.py` reste la source unique de la **règle de
confluence** via un helper partagé.

```
frames (déjà calculés: compute_bbma + detect_setups + atr)
      │
backtest.scalp_history(frames, params)  ── point-in-time, sans lookahead
      │   • détecte tous les triggers M1/M5 confluents sur tout l'historique
      │   • résout chaque trade en marchant vers l'avant jusqu'à SL/TP
      ▼
list[trade]  ──►  backtest.performance(trades)  ──►  métriques
      │
store.upsert_journal(trades)  ──►  data/scalp_journal.csv  (persistance)
      │
app.py : section « Historique & performance » + overlay chart + sélection
```

### 4.1 Règle de confluence unifiée (DRY)

On extrait la règle actuelle de `scalp_signals` dans un helper pur
`_confluence_grade(setup, direction, m15_trend_dir, m15_cont_dirs, m15_rev_dirs,
include_reversal) -> "A+"|"A"|"Reversal"|None`. **`scalp_signals` (live) et `scalp_history`
(backtest) l'appellent tous les deux** → une seule définition de la règle. `scalp_signals`
garde son comportement (mes tests jouets servent de garde de non-régression).

### 4.2 Point-in-time (anti-lookahead) — le point critique

Pour un trigger M1/M5 à l'instant `t`, le contexte M15 doit être **la dernière bougie M15
clôturée à `t`** (une M15 ouverte à `o` n'est close qu'à `o + 15 min`). Implémentation
vectorisée et correcte via `pandas.merge_asof` :

- Construire une série M15 indexée par **heure de clôture** (`open + durée M15`) portant :
  `trend_dir` (close vs ema50) et les sens des setups M15 confirmants (fenêtre `ctx_lookback`).
- `merge_asof(triggers_M1M5_par_heure, serie_M15_close, direction="backward")` → chaque
  trigger reçoit le contexte **connu à son heure**, jamais une bougie M15 future.

### 4.3 Résolution du résultat (walk-forward)

Pour chaque trade (sur son TF déclencheur), parcourir les bougies **strictement après** l'entrée :
- Achat : `low <= sl` → SL (perte) ; `high >= tp` → TP (gain) ; les deux dans la même bougie → SL.
- Vente : symétrique. Premier événement gagné = sortie (`exit_time`, `exit_price`).
- Aucun jusqu'à la fin → `outcome="en cours"`, `exit_price = dernier close`.
- `result_R = (exit-entry)/risk` (achat) ; `risk = |entry - sl|`. Gain ≈ `+rr`, perte `= -1`.

### 4.4 Enregistrement (`store.py`)

- `signal_id = f"{symbol}|{tf}|{entry_time_iso}|{setup}|{direction}"` (clé d'upsert).
- `load_journal() -> DataFrame` (vide si fichier absent) ; `upsert_journal(trades)` fusionne
  par `signal_id` : ajoute les nouveaux, **met à jour l'outcome** d'un trade passé de
  « en cours » à résolu. Écriture atomique (fichier temporaire puis remplacement), try/except.
- Upsert appelé **dans le corps principal** (sur chargement / interaction), pas dans le
  fragment 3 s → pas de rafale d'écritures.

## 5. UI

- **Chart** (corps principal, non auto-rafraîchi) :
  - Bouton **« 📜 Afficher l'historique »** (toggle en session_state). Si actif : pour chaque
    trade dont `tf == detail_tf` et dont l'entrée est dans la fenêtre visible, tracer
    entrée (▲/▼) + segment jusqu'à (exit_time, exit_price), couleur selon outcome.
  - Si un trade est **sélectionné** (voir table) : gros marqueur sur l'entrée + recadrage
    x/y autour de l'entrée (zoom). `uirevision` est ré-évalué quand la sélection change.
  - Si `detail_tf` n'est pas un TF déclencheur (ex. M15) : caption « choisis M1 ou M5 ».
- **Section « Historique & performance »** (corps principal) :
  - Bandeau métriques : trades résolus, **win rate**, expectancy (R), total R.
  - Petit tableau par grade (A+/A) et par setup.
  - **Table sélectionnable** (`st.dataframe(on_select="rerun", selection_mode="single-row")`)
    des trades (récent → ancien) : heure, TF, setup, sens, grade, entrée, SL, TP, résultat,
    R, durée. La sélection écrit `focused_signal` en session_state → le chart le localise.
  - Source = **journal CSV** (inclut les trades hors fenêtre chargée), pas seulement le backtest courant.

## 6. Paramètres / fichiers

- `data/scalp_journal.csv` (créé au besoin). `.gitignore` : à ajouter (données locales).
- Constantes backtest réutilisent les `SCALP_*` existantes. Aucune nouvelle dépendance.

## 7. Hors périmètre v1 (YAGNI)

Frais/commission dans le R, courbe d'équité dans le temps, export, filtres de dates,
multi-symboles agrégés, trailing/partiels. Résolution intra-bougie fine (on assume SL-first).

## 8. Plan d'implémentation (tâches courtes)

1. `setups.py` : extraire `_confluence_grade(...)` ; `scalp_signals` l'utilise (tests jouets verts).
2. `backtest.py` : `scalp_history(frames, ...)` (merge_asof point-in-time + walk-forward).
3. `backtest.py` : `performance(trades)`.
4. `store.py` : `load_journal()` / `upsert_journal()` (CSV atomique).
5. Tests jouets : anti-lookahead (un contexte M15 futur ne doit PAS valider un trigger passé) ;
   résolution TP et SL sur bougies fabriquées ; upsert (ajout + mise à jour d'outcome).
6. `app.py` : section « Historique & performance » (métriques + table sélectionnable) + upsert.
7. `app.py` : overlay chart (segments entrée→sortie) + focus sur sélection.
8. Vérif bout-en-bout + `.gitignore` + MAJ README/CLAUDE.md.

## 9. Vérification par preuve

- **Anti-lookahead** (le test le plus important) : un trigger achat à `t` avec M15 haussier
  **seulement après** `t` → **non validé** ; validé seulement si le M15 clôturé **avant** `t`
  est haussier. Script jouet lancé, sortie lue.
- **Résolution** : trade achat, bougie suivante `high>=tp` → outcome `TP`, `+rr` R ; autre cas
  `low<=sl` → `SL`, `-1` R ; bougie touchant les deux → `SL`.
- **Persistance** : upsert crée le CSV, relit N lignes ; un trade « en cours » repassé résolu
  est **mis à jour** (pas dupliqué).
- **Non-régression** : les 2 tests jouets scalp existants restent verts après refactor `_confluence_grade`.
- **Bout-en-bout** : `run_dashboard.bat` avec MT5 → historique s'affiche, overlay dessine les
  trajets, clic localise l'entrée (preuve visuelle, côté utilisateur).
