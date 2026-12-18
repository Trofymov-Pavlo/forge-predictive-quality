# Forge · qualité prédictive des cycles d'usinage

Pour chaque pièce usinée, avant que la machine de contrôle ne la mesure : estimer sa cote avec un intervalle d'incertitude, détecter un cycle anormal ou une dérive, et recommander une action d'atelier. Démonstrateur ML / Deep Learning de bout en bout : données machine et contrôle → modèles → décision → service temps réel → tableau de bord.

Projet personnel préparé pour une candidature en IA industrielle. **Aucune affiliation avec NTN, aucune donnée NTN.**

## État

**Version 1.0.0** : les cartes P0 et les extensions P1 et P2 de développement sont terminées, chacune avec ses preuves dans `docs/evidence/` et son entrée dans le [journal de vérification](docs/VERIFICATION.md). Démonstration en une commande (Docker) et [script de 5 minutes](docs/DEMO.md) ; [liste de recette](docs/RELEASE_CHECKLIST.md) ; [rapport technique](docs/REPORT.md) et [résumé anglais](docs/REPORT_EN.md).

Ce qui est exécutable :

- **SIM** : simulateur de ligne de tournage dur, ingestion d'exports hétérogènes vers Parquet/DuckDB avec rapport qualité, variables « as-of », protocole anti-fuite, baselines métier (SPC, pratique actuelle), métrologie virtuelle Scikit-learn et 1D-CNN PyTorch (portage Keras comparé), intervalles conformes, surveillance de la dérive, décision sous coûts hypothétiques évaluée en boucle fermée, API FastAPI à état avec audit SQLite, export ONNX, rejeu de production, passerelle OPC UA locale, tableau de bord Streamlit ;
- **NASA (données réelles)** : usure VB du fraisage, validation en laissant un cas de côté ; le CNN (MAE 0,078 mm) devance la baseline rang + conditions (0,142 mm) sur 16 cas et une graine ([rapport](docs/evidence/C15/wear_nasa.md)) ;
- **BOSCH (données réelles)** : téléchargement vérifié et détection d'anomalies sur les vibrations de fraisage, transfert inter-machines.

Ce qui ne marche pas bien, et les rapports le disent : les seuils d'anomalie appris en 2019 donnent beaucoup trop de fausses alertes en 2020-2021 et sur une autre machine ([rapport](docs/evidence/C13/anomaly_bosch_table.md)) ; la surveillance de dérive alerte trop souvent hors dérive ([rapport](docs/evidence/C14/drift_demo_false_alarm_table.md)) ; la politique de décision coûte moins que toutes les références sans dérive ([rapport](docs/evidence/C16/decision_demo.md)) mais **plus que toutes avec dérive** ([rapport](docs/evidence/C16/decision_drift.md)) : elle ne doit pas piloter une machine en l'état. Gains et pertes sont simulés sous hypothèses de coûts. Limites de la recette : image Docker mesurée sur arm64 uniquement, démonstration non chronométrée à voix haute.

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

Après l'ingestion de `demo`, comparer les modèles tabulaires et le 1D-CNN sur les mêmes cycles de test. Le comparatif inclut la variante signaux seuls, les intervalles bootstrap et la latence CPU. [Résultats SIM](docs/evidence/C11/cnn_demo.md)

```sh
uv run forge train cnn --config configs/train/cnn.yaml --out artifacts/reports/cnn_demo.json --figures artifacts/figures
uv run forge report table artifacts/reports/cnn_demo.json
```

## Démonstration en une commande (Docker)

```sh
docker compose up --build        # entraîne le paquet SIM à froid, puis API, tableau de bord et rejeu
bash scripts/smoke_test.sh       # santé, tableau de bord, cycles scorés
```

Ouvrir http://localhost:8501. Sans Docker : `uv run forge demo`. Données simulées, aucune donnée NTN. [Mesures](docs/evidence/C23/smoke.txt)

## Entraîner et activer un modèle local

Le pipeline SIM génère les exports de `demo` à la première exécution, puis vérifie leurs empreintes à chaque entraînement. Il réunit le prédicteur tabulaire de C16, les intervalles conformes, les détecteurs et les paramètres de décision dans un paquet identifié par SHA-256. [Fiche du modèle de démonstration](docs/evidence/C18/MODEL.md)

```sh
uv run forge train --config configs/train/demo.yaml
uv run forge registry list
```

Pour activer le paquet choisi, remplacer `ID` par son identifiant complet. Utiliser uniquement des paquets locaux de confiance car le chargement repose sur Joblib.

```sh
uv run forge registry show ID
uv run forge registry promote ID
uv run forge registry verify current
```

## Tester le service local

Après activation du paquet de démonstration, lancer un seul processus Uvicorn. Cette API de démonstration sans authentification est destinée à la boucle locale.

```sh
uv run uvicorn forge.serving.api:app --host 127.0.0.1 --port 8000
```

Dans un autre terminal, depuis le même dossier, lancer le scénario de charge sur une session neuve.

```sh
uv run python scripts/load_test.py --url http://127.0.0.1:8000 --out artifacts/reports/latency.json
```

Le service garde l’état des machines en mémoire jusqu’au redémarrage. SQLite conserve le journal des requêtes, décisions et réponses opérateur dans `artifacts/audit.sqlite`. [Contrat HTTP](docs/API.md) · [Latence sur données simulées](docs/evidence/C19/latency.json)

## Rejouer la production simulée

Lancer le service local dans une session neuve, puis exécuter dans un second terminal depuis le même dossier.

```sh
uv run forge replay --scenario configs/scenarios/test.yaml --api http://127.0.0.1:8000 --speed 12000x --mode closed --out artifacts/reports/closed.json
```

En mode `closed`, le simulateur applique les décisions de Forge. Avec `--wait-ack`, il attend la réponse de l’opérateur pour chaque intervention proposée. Un refus annule les actions de cette décision. Pour comparer à la pratique actuelle, redémarrer Uvicorn et relancer la commande avec `--mode open --out artifacts/reports/open.json`. Garder le même scénario pour conserver la graine.

La vitesse porte sur le calendrier simulé, pauses et nuits comprises. Le débit HTTP peut limiter l’accélération. Le bilan compte les pièces non conformes livrées, les rebuts, les contrôles, les changements de plaquette et les arrêts. [Rejeu fermé sous dérive](docs/evidence/C21/drift_closed.json) · [Pratique actuelle sous dérive](docs/evidence/C21/drift_open.json)

En cas de coupure, garder le client en marche et relancer Uvicorn avec le même paquet et le même journal SQLite. Le serveur reconstruit l’état à partir des messages déjà traités. Ctrl+C interrompt le client. Une nouvelle commande démarre un nouveau rejeu.

## Données externes et options

Données réelles Bosch (environ 1 Go, CC-BY-4.0) et détection d'anomalies, quelques minutes après le téléchargement :

```sh
uv run forge datasets bosch download --dest data/external/bosch_cnc
uv run forge train anomaly --config configs/train/anomaly_bosch.yaml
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
- [Fiche des données Bosch](docs/data/BOSCH.md)
- [Consignes pour Claude et les sous-agents](CLAUDE.md)

## Sources de données

- **Bosch CNC Machining** — Tnani, Feil, Diepold, Procedia CIRP 107 (2022) 131–136, doi:10.1016/j.procir.2022.04.022 ; CC-BY-4.0.
- **NASA Milling** — Agogino et Goebel (2007), BEST Lab UC Berkeley, NASA Prognostics Data Repository.
- **SIM** — simulateur de ce dépôt ; ses résultats valident la méthode, pas une performance industrielle.

Le dossier `docs/candidature/` (documents de candidature personnels) reste local et n'est pas versionné.
