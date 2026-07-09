"""Persistance du journal des trades scalp — I/O disque isolée (CSV).

Séparé des modules purs : ici seulement la lecture/écriture du fichier. L'upsert par
`signal_id` permet de conserver l'historique au fil des sessions et de **mettre à jour**
l'issue d'un trade passé de « en cours » à résolu, sans le dupliquer.
"""

import os
from pathlib import Path

import pandas as pd

JOURNAL_PATH = Path("data/scalp_journal.csv")

COLUMNS = [
    "signal_id", "symbol", "tf", "time", "setup", "direction", "grade",
    "entry", "sl", "tp", "rr", "sl_mult", "atr", "outcome", "exit_time", "exit_price",
    "result_R", "bars_held",
]


def load_journal(path: Path = JOURNAL_PATH) -> pd.DataFrame:
    """Journal existant (DataFrame), ou vide avec les bonnes colonnes si absent/illisible."""
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    try:
        return pd.read_csv(path)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError):
        return pd.DataFrame(columns=COLUMNS)


def upsert_journal(trades: list[dict], path: Path = JOURNAL_PATH) -> pd.DataFrame:
    """Fusionne `trades` dans le journal (clé signal_id), écrit atomiquement, renvoie le tout.

    Les enregistrements récents (recalculés) écrasent les anciens de même `signal_id`, ce qui
    met à jour l'outcome d'un trade auparavant « en cours ».
    """
    if not trades:
        return load_journal(path)

    new = pd.DataFrame(trades)
    for col in ("time", "exit_time"):          # Timestamps -> ISO pour cohérence CSV
        new[col] = new[col].map(lambda x: pd.Timestamp(x).isoformat())
    new = new.reindex(columns=COLUMNS)

    merged = (pd.concat([load_journal(path), new], ignore_index=True)
              .drop_duplicates("signal_id", keep="last")
              .sort_values("time")
              .reset_index(drop=True))

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    merged.to_csv(tmp, index=False)
    os.replace(tmp, path)                        # remplacement atomique
    return merged
