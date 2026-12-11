# Forge · qualité prédictive des cycles d'usinage

Pour chaque pièce usinée, avant que la machine de contrôle ne la mesure : estimer sa cote avec un intervalle d'incertitude, détecter un cycle anormal ou une dérive, et recommander une action d'atelier. Démonstrateur ML / Deep Learning de bout en bout : données machine et contrôle → modèles → décision → service temps réel → tableau de bord.

Projet personnel préparé pour une candidature en IA industrielle. **Aucune affiliation avec NTN, aucune donnée NTN.**

## État

**En développement.** La conception est terminée ; le code est construit carte par carte, chacune avec ses preuves dans `docs/evidence/`. Exécutable aujourd'hui, sur données **simulées** :

- simulateur de ligne de tournage dur, ingestion d'exports hétérogènes vers Parquet/DuckDB avec rapport qualité ;
- variables physiques « as-of » (signal, état machine, mesures retardées) ;
- protocole d'évaluation (splits temporels, bootstrap par blocs, garde-fous anti-fuite) ;
- baselines métier (SPC, pratique actuelle) et modèles Scikit-learn de métrologie virtuelle, comparés avec leurs intervalles.

Pas encore là : 1D-CNN, intervalles conformes, détection d'anomalies sur données réelles, décision, service temps réel, tableau de bord. Voir [l'état réel des vérifications](docs/VERIFICATION.md).

## Démarrage

Prérequis : [uv](https://docs.astral.sh/uv/) ; Python 3.12 ou 3.13 (uv l'installe au besoin).

```sh
uv sync --locked --extra dev        # environnement exact de uv.lock (torch CPU sur Linux)
uv run forge --version
uv run python scripts/doctor.py     # dépendances ; --external vérifie aussi BOSCH et NASA
uv run pytest -q -m "not slow and not external"
```

Essayer le pipeline de bout en bout (scénario `demo`, quelques minutes) :

```sh
uv run forge sim generate --scenario configs/scenarios/demo.yaml --out data/sim/demo
uv run forge ingest --raw data/sim/demo/raw --out data/sim/demo/curated
uv run forge baselines evaluate --data data/sim/demo --out artifacts/reports/baselines_demo.json
uv run forge train tabular --config configs/train/tabular.yaml --out artifacts/reports/tabular_demo.json --figures artifacts/figures
uv run forge report table artifacts/reports/tabular_demo.json   # tableau généré depuis le rapport
```

Extras optionnels : `--extra tf` (Keras/TensorFlow, C26), `--extra industrial` (OPC UA, C27). Marqueurs de tests : `slow` (entraînement long), `external` (données téléchargées ; échoue si elles manquent, jamais sauté).

## Ce que le projet démontre

| Volet | Contenu | Données |
|---|---|---|
| Structuration | Exports machine et contrôle hétérogènes → Parquet/DuckDB, jointure pièce ↔ mesure as-of, rapport qualité | simulées |
| Métrologie virtuelle | Écart de cote et non-conformité : baselines SPC, Scikit-learn, 1D-CNN PyTorch | simulées |
| Incertitude | Intervalles conformes, couverture sous dérive | simulées |
| Détection | Anomalies sur vibrations réelles de fraiseuses CNC ; dérive des données et du modèle | **réelles (Bosch)** + simulées |
| Usure d'outil | Régression de l'usure VB | **réelles (NASA)** |
| Décision | Politique sous coûts, évaluée en boucle fermée contre la pratique actuelle | simulées |
| Déploiement | API FastAPI à état, ONNX, rejeu de production, tableau de bord, Docker Compose | — |

## Documentation

- [Vision et correspondance avec l'offre](docs/PRODUCT_BRIEF.md)
- [Architecture et contrats de données](docs/ARCHITECTURE.md)
- [Consignes pour Claude et les sous-agents](CLAUDE.md)

## Sources de données

- **Bosch CNC Machining** — Tnani, Feil, Diepold, Procedia CIRP 107 (2022) 131–136, doi:10.1016/j.procir.2022.04.022 ; CC-BY-4.0.
- **NASA Milling** — Agogino et Goebel (2007), BEST Lab UC Berkeley, NASA Prognostics Data Repository.
- **SIM** — simulateur de ce dépôt ; ses résultats valident la méthode, pas une performance industrielle.

Le dossier `docs/candidature/` (documents de candidature personnels) reste local et n'est pas versionné.
