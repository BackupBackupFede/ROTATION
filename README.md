# ROTATION — rotation sectorielle FR et US

[Tous les projets](https://github.com/BackupBackupFede)

Repère le secteur qui **monte** dans le classement (la rotation qui commence) et le leader qui s'essouffle. Pas le premier : le premier a déjà tourné.

Tourne tout seul sur GitHub Actions du lundi au vendredi soir (cron 22 h 17 UTC, départ réel souvent retardé par GitHub). Un **message Telegram** part uniquement le soir où un signal apparaît (secrets `TELEGRAM_TOKEN` et `TELEGRAM_CHAT_ID`, les mêmes que tes scanners FR).

| | Script | Univers | Rapport |
|---|---|---|---|
| FR | `rotation_fr.py` | `universe_fr.csv` — Euronext Paris + Growth, industries ICB | [`rotation_fr.md`](rotation_fr.md) |
| US | `rotation_us.py` | `universe_us.csv` — Russell 1000, secteurs GICS | [`rotation_us.md`](rotation_us.md) |

`history_fr.csv` / `history_us.csv` : historique hebdomadaire par secteur (recalculé à chaque run).

`journal_fr.csv` / `journal_us.csv` : signaux détectés, uniquement ajoutés (créés au premier signal).

En local : `pip install yfinance pandas numpy` puis `python rotation_fr.py` ou `python rotation_us.py`.

Le rapport FR liste aussi, à part, les **petites valeurs dont les échanges accélèrent** : moins de 300 k€/jour sur 60 séances, mais au moins 300 k€ sur les 20 dernières (médianes). Elles n'entrent ni dans le classement ni dans les signaux.

## Univers

Instantanés réduits à 3 colonnes (`ticker, name, sector`) de :
- FR : `TRADING/FR/euronext_full_enriched.csv`
- US : `TRADING/US/UNIVERSE/russell1000_full_enriched.csv`

Les secteurs bougent peu : un rafraîchissement par an suffit.

## Limites

- Seuils non calibrés : aucun backtest.
- Univers d'aujourd'hui appliqué au passé : l'historique est flatteur.
- FR : marché étroit, les secteurs Énergie et Télécoms comptent peu de titres liquides — signal plus bruité.
- Un secteur en rotation indique où chercher, pas quoi acheter.

*Travail d'analyse quantitative, sans valeur de conseil en investissement.*

---

Voir aussi : [FRESH_TAPE](https://github.com/BackupBackupFede/FRESH_TAPE) · [TCG_PREORDER](https://github.com/BackupBackupFede/TCG_PREORDER)
