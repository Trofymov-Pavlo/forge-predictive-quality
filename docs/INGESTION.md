# Ingestion et qualité des données

`forge ingest --raw <dir>/raw --out <dir>/curated` transforme les exports bruts d'atelier (format décrit dans [SIMULATOR.md](SIMULATOR.md#format-raw-contrat-pour-c04)) en tables `curated/` conformes aux contrats C02 ([DATA_CONTRACT.md](DATA_CONTRACT.md)), et écrit un rapport qualité. Code : `src/forge/ingest/` (carte C04). L'ingestion ne lit jamais `reference/` ni `truth/` : les tests l'exécutent sur une copie isolée de `raw/`.

## Correspondances

`configs/ingest/machines.yaml` décrit, par machine, le fichier, le séparateur, la décimale, le format horaire (`local` : heure locale sans décalage dans le fuseau `timezone` ; `offset` : ISO 8601 avec décalage), la colonne de chaque champ du contrat (`null` si absente : valeur nulle, jamais inventée) et les unités à convertir (`mm` → µm pour l'offset, `ms` → s pour la durée). Les conversions décimales sont exactes (`Decimal`). Ajouter une machine revient à ajouter un bloc ; une faute de frappe dans un champ est refusée au chargement.

La voie de puissance d'un fichier d'acquisition déclare son unité dans son en-tête ; `kW` est converti en W (facteur 1000). C'est la seule conversion non exacte au bit près : la valeur float32 peut différer d'un ULP de l'oracle, d'où une tolérance relative de 1e-6 dans les tests pour cette voie.

## Heure locale et changement d'heure

Une heure locale sans décalage est convertie en UTC par `zoneinfo`. Pendant l'heure répétée d'octobre (02:00-03:00, deux instants UTC possibles), l'ingestion parcourt les horodatages dans l'ordre du compteur de cycles et prend le premier instant qui ne remonte pas le temps : heure d'été tant que la séquence le permet, heure d'hiver ensuite. Une heure locale qui n'existe pas (trou de mars) rejette la ligne (`nonexistent_local_time`). Le nombre d'horodatages ambigus rencontrés est rapporté par machine.

## Nettoyage et codes raison

Rien n'est réparé. Une ligne illisible est rejetée ; une valeur absente reste nulle.

| Code | Source | Signification |
|---|---|---|
| (doublon exact) | toutes | ligne identique à une ligne déjà lue : supprimée, comptée dans `duplicates_removed` |
| `truncated_row` | CSV machine, station | nombre de champs différent de l'en-tête (ligne coupée) |
| `unparseable_row` | CSV machine, station | un champ obligatoire vide ou illisible |
| `nonexistent_local_time` | CSV machine | heure locale dans le trou du passage à l'heure d'été |
| `conflicting_duplicate` | toutes | même clé (compteur, `measurement_id`, `event_id`), contenu différent : la première est gardée |
| `unlinked_serial` | station | pièce mesurée dont le cycle est absent du journal machine |
| `unknown_status` | station | statut de jauge autre que `OK` / `REJ` |
| `unparseable_line` | MES | JSON invalide ou champ manquant |
| `unknown_event_type` | MES | type d'événement inconnu |
| `orphan_signal` | signaux | cycle présent dans un fichier d'acquisition mais absent du journal machine (une par cycle, toutes voies) |

Les mesures `rejected` par la jauge sont **conservées** et marquées (`gauge_status`) : c'est l'aval qui décide de les ignorer. `signal_status` est déduit des fichiers d'acquisition : cycle absent de tous les fichiers → `missing` ; voie figée (tous les échantillons égaux) ou saturée (± pleine échelle) → `degraded` ; sinon `ok`.

## Idempotence et incrémentalité

- `cycles`, `measurements`, `events` (quelques Mo) sont reconstruites à chaque passage à partir de tout `raw/`, de façon déterministe : relancer réécrit les mêmes lignes ; un export qui s'allonge d'un jour n'ajoute que les nouvelles lignes, sans doublon.
- `signals` (l'essentiel du volume) : un fichier d'acquisition donne une partition `signals/machine_id=<M>/date=<jour local>/part-0.parquet`, réécrite seulement si l'empreinte SHA-256 du fichier ou l'ensemble de ses cycles présents dans le journal machine change. L'état est dans `_state/signals.json`. Un fichier disparu supprime sa partition (ses cycles redeviennent `missing`).

Tests : relance sur la même sortie (mêmes empreintes, aucun fichier d'acquisition relu), ingestion des premiers jours puis de l'ensemble (seuls les nouveaux fichiers sont lus, résultat identique à une ingestion complète), suppression d'un fichier d'acquisition.

## Rapport qualité

`data_quality.json` est une `ReportEnvelope` (source, empreinte des fichiers bruts, commit, versions, configuration) ; `data_quality.md` en est généré. Contenu : lignes lues, gardées, doublons et rejets par raison et par source, identifiants rejetés quand ils sont connus, tables écrites et statuts des signaux, par machine les compteurs manquants et les trous de séquence (avec leurs bornes), les arrêts de plus de 25 minutes dans une journée hors trou, les anomalies d'horloge (fin avant début, début non croissant avec le compteur, chevauchement, durée incohérente), la couverture de mesure par machine et par jour et la distribution des délais de mesure (disponibilité − fin de cycle). Le rapport de `demo` est conservé dans [evidence/C04/](evidence/C04/data_quality_demo.md).

## Entrepôt DuckDB et jointure as-of

`open_store(curated_dir)` ouvre une connexion DuckDB en mémoire avec les vues `cycles`, `signals`, `measurements`, `events` lues directement sur le Parquet. `cycles_with_last_available_measurement(con)` donne, pour chaque cycle, la dernière mesure valide de sa machine **disponible** à `end_ts` (`ASOF LEFT JOIN ... ON machine_id AND measured_ts <= end_ts`), selon la règle as-of de [ARCHITECTURE.md](ARCHITECTURE.md#règles-transverses). Un test la compare à `pandas.merge_asof`.

## Limites

- Un cycle perdu dans un trou d'enregistrement ou une ligne tronquée n'est pas reconstruit, même si ses signaux et sa mesure existent : ils sont rejetés avec un code raison.
- Seuls le gel et la saturation d'un capteur sont détectés ; une dérive de capteur ne l'est pas ici (C14).
- Les tables légères sont réécrites en entier à chaque passage : simple et sûr à cette échelle (dizaines de milliers de cycles), à revoir pour des années d'historique.
