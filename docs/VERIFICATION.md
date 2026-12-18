# État réel de vérification

Une ligne par carte, ajoutée par la carte elle-même : date, commande, code retour, preuve. Un contrôle non exécuté est écrit comme tel.

## 18 novembre 2026 — refonte de conception

Le projet a été recentré de la classification de pannes AI4I vers la qualité prédictive des cycles d'usinage. L'ancien code AI4I (données, benchmark, API, interface, Docker) a été supprimé avant la publication de ce dépôt. Conservés : `src/pmai/evaluation.py` et ses tests, garde JUnit, validateur de cartes, `doctor.py`, CI réduite.

| Contrôle | Résultat | Remarque |
|---|---|---|
| `python scripts/check_cards.py` | réussi, 30 cartes | vagues, priorités, dépendances, cycles |
| Tests conservés (`test_evaluation.py`, `test_release_gates.py`) | 20 passés, 0 échec | `uv run --no-project --with pytest`, Python 3.12, hors environnement verrouillé |
| Ruff check et format | réussis | |
| Accès PyPI | réussi (HTTP 200) | le blocage réseau de la version précédente est levé |
| Dépôt Bosch, commit `d60581d` | accessible, 1 702 fichiers HDF5, 952 Mo | via l'API GitHub, non téléchargé |
| Archive NASA Milling | téléchargée hors dépôt, SHA-256 relevés | contenu listé, non chargé |

Non exécutés à cette date : tout le reste. `uv.lock` n'existait pas encore (créé par C01). La CI distante n'a jamais tourné (aucun dépôt distant).

## Cartes

| Carte | Date | Commande | Code retour | Preuve |
|---|---|---|---|---|
| C01 | 2026-12-09, macOS 26.6.2 arm64, uv 0.11.21 | `uv sync --locked --extra dev` ; `forge --version` ; doctor ; ruff check/format ; check_cards ; pytest `not slow and not external` + garde JUnit | 0 partout (23 tests passés, 0 saut) ; `doctor --external` = 1 attendu (données absentes) | `docs/evidence/C01/` |
| C02 | 2026-12-10, macOS 26.6.2 arm64 | `pytest tests/contracts tests/test_config.py` ; `forge contracts doc --check` ; suite rapide + garde JUnit ; ruff | 0 partout (80 tests C02, 103 au total, 0 saut) | `docs/evidence/C02/junit.xml`, `docs/DATA_CONTRACT.md` |
| C03 | 2026-12-11, macOS arm64 | `pytest tests/sim` (dont le test `slow` demo) ; `forge sim generate` test et demo ; `scripts/plot_simulator.py` ; suite rapide + garde JUnit ; ruff ; check_cards ; `forge contracts doc --check` | 0 partout (36 tests C03 dont 1 `slow`, 138 tests rapides au total, 0 saut) | `docs/evidence/C03/` |
| C04 | 2026-12-11, macOS arm64 | `pytest tests/ingest` (dont le test `slow` demo) ; `forge ingest` demo (deux passages) ; suite rapide + garde JUnit ; ruff ; check_cards ; `forge contracts doc --check` | 0 partout (17 tests C04 dont 1 `slow`, 154 tests rapides au total, 0 saut) | `docs/evidence/C04/` |
| C07 | 2026-12-11, macOS arm64 | `pytest tests/evaluation` ; suite rapide + garde JUnit ; ruff ; check_cards | 0 partout (51 tests dans `tests/evaluation`, dont 37 nouveaux C07 ; 191 tests rapides au total, 0 saut) | `docs/evidence/C07/junit.xml`, `docs/PROTOCOL.md` |
| C08 | 2026-12-11, macOS arm64 | `pytest tests/features` (dont le test `slow` demo) ; `forge features build` demo ; `forge features doc --check` ; suite rapide + garde JUnit ; ruff ; check_cards | 0 partout (21 tests C08 dont 1 `slow` ; 211 tests rapides au total, 0 saut) ; demo : 24 005 cycles, 43 variables en 13,5 s | `docs/evidence/C08/`, `docs/FEATURES.md` |
| C09 | 2026-12-11, macOS arm64 | `pytest tests/models/test_baselines.py tests/monitoring/test_spc.py` ; `forge baselines evaluate` demo et drift ; `forge report table` ; suite rapide + garde JUnit ; ruff ; check_cards | 0 partout (11 tests C09 ; 222 tests rapides au total, 0 saut) | `docs/evidence/C09/` (rapports JSON demo et drift, tableaux générés) |
| C10 | 2026-12-11, macOS arm64 | `pytest tests/models/test_tabular.py` ; `forge train tabular` demo et drift (`--data`) ; `forge report table` ; suite rapide + garde JUnit ; ruff ; check_cards ; `doctor.py` ; `contracts doc --check` ; `features doc --check` | 0 partout (11 tests C10 ; 233 tests rapides au total, 0 saut) ; tests `slow` des cartes précédentes non relancés | `docs/evidence/C10/` (rapports JSON demo et drift, tableaux, figures) |
| C12 | 2026-12-11, macOS arm64 | `pytest tests/models/test_conformal.py` ; `forge train tabular` (demo, drift, rapports C10 reproduits à l'identique) puis `forge train conformal --base` demo et drift ; `forge report table` ; suite rapide + garde JUnit ; ruff ; doctor ; `contracts doc --check` ; `features doc --check` | 0 partout (18 tests C12 ; 251 tests rapides au total, 0 saut) ; tests `slow` des cartes précédentes non relancés | `docs/evidence/C12/` (rapports JSON demo et drift, tableaux, figures de couverture glissante) |
| C14 | 2026-12-12, macOS arm64 | `pytest tests/monitoring/test_drift.py` (dont le test `slow`) ; `forge monitor evaluate` drift, 10 graines ; `forge report table` ; suite rapide + garde JUnit ; ruff ; doctor ; `contracts doc --check` ; `features doc --check` ; check_cards | 0 partout (17 tests C14 ; 267 tests rapides au total, 0 saut) ; tests `slow` des cartes précédentes non relancés | `docs/evidence/C14/` (rapport JSON, tableaux, figure) |
| C05 | 2026-12-12, macOS arm64 | `forge datasets bosch download` (réel, 1 702 fichiers) ; `verify` ; `summary` ; `pytest tests/datasets` puis `-m external` ; suite rapide + garde JUnit ; ruff ; doctor ; `contracts doc --check` ; `features doc --check` | 0 partout (11 tests C05 dont 1 `external` sur les vraies données ; 277 tests rapides au total, 0 saut) ; `doctor --external` : 1 (données NASA absentes, carte C06) | `docs/evidence/C05/`, `docs/data/BOSCH.md` |
| C13 | 2026-12-12, macOS arm64 | `pytest tests/anomaly` puis `-m external` ; `forge train anomaly` BOSCH (deux passages, tableaux identiques) et SIM ; `forge report table` ; suite rapide + garde JUnit ; ruff ; doctor ; `contracts doc --check` ; `features doc --check` ; check_cards | 0 partout (12 tests C13, 1 `external` ; 288 tests rapides au total, 0 saut) | `docs/evidence/C13/` (rapports, tableaux, figures) |
| C16 | 2026-12-14, macOS arm64 | `pytest tests/decision` ; `forge decide evaluate` drift puis demo (`--params`), 20 graines ; `forge report table` ; suite rapide + garde JUnit ; ruff ; doctor ; `contracts doc --check` ; `features doc --check` ; check_cards | 0 partout (35 tests C16 ; 323 tests rapides au total, 0 saut ; 6 tests `slow`/`external` des autres cartes non relancés) | `docs/evidence/C16/` (rapports JSON, tableaux, figures) |
| C17 | 2026-12-18, macOS arm64 | Reprise des commits d14779b et 83490be du dépôt initial. Tests des motifs et contributions, garde JUnit, Ruff et cartes | 0. Mesures SIM du rapport initial conservées sans nouveau chronométrage | [Rapport](evidence/C17/README.md) · [Revue](evidence/C17/review.xml) |
| C11 | 2026-12-15, macOS 26.6.2 arm64 | `forge train cnn --config configs/train/cnn.yaml` sur demo, génération des tableaux et courbes, `pytest tests/models/test_cnn.py`, suite rapide et gardes JUnit, ruff, doctor, docs des contrats et variables, tableau local | 0 partout (5 tests C11, 328 tests rapides, 0 saut ; 6 tests slow/external des autres cartes non relancés) | `docs/evidence/C11/` |
| C18 | 2026-12-15, macOS arm64 | `forge train --config configs/train/demo.yaml`, `registry list/show/promote/verify`, tests du registre, suite rapide, gardes JUnit, Ruff, doctor, contrôles des contrats, variables et cartes locales | 0 partout (6 tests du registre, 334 tests rapides, 0 saut, 6 tests slow/external exclus) | [Manifeste](evidence/C18/manifest.json), [fiche](evidence/C18/MODEL.md), [JUnit](evidence/C18/junit.xml) |
| C19 | 2026-12-15, macOS arm64 | `pytest tests/serving`, Uvicorn et `scripts/load_test.py`, suite rapide avec `OMP_NUM_THREADS=1`, gardes JUnit, Ruff, doctor, contrats, variables et cartes locales | 0 partout, 7 tests API, 341 tests rapides réussis, 6 slow/external exclus, avertissement de dépréciation de httpx dans TestClient | [JUnit](evidence/C19/junit.xml), [latence](evidence/C19/latency.json), [API](API.md) |
| C21 | 2026-12-15, macOS arm64 | `pytest tests/replay`, rejeux HTTP `drift`, référence hors ligne C16, suite rapide, gardes JUnit, Ruff, doctor et cartes | 0 sur les deux rejeux complets et les validations, 5 tests C21, 346 tests rapides réussis, 6 slow/external exclus, avertissement TestClient sur httpx | [JUnit](evidence/C21/junit.xml), [ouvert](evidence/C21/drift_open.json), [fermé](evidence/C21/drift_closed.json) |
| C17 | 2026-12-17, macOS arm64 | `pytest -q tests/decision/test_explain.py` (20 tests), rejeu SIM via `evaluate` avec modèles et historique en cache, suite rapide (343 tests, aucun saut, 6 slow/external exclus), garde JUnit, Ruff, doctor et check_cards | 0 partout | [Explications, latence et concordance](evidence/C17/README.md) |
| C22 | 2026-12-17, macOS arm64 | Streamlit AppTest et rejeu SIM en mémoire | 0 : AppTest (4 tests), Streamlit + Uvicorn + rejeu `demo` à 60× en boucle fermée, captures Playwright des 5 pages et d'une vue 390 px | [JUnit](evidence/C22/junit.xml) · [Rejeu](evidence/C22/replay.json) |
| C24 | 2026-12-17, macOS arm64 | Génération, contrôle et tests ciblés | 0 sur C24, 1 sur la suite rapide (ports locaux) | [JUnit](evidence/C24/junit.xml) · [Cohérence](evidence/C24/coherence.md) |
| C29 | 2026-12-18, macOS arm64 | Transfert BOSCH et tests ciblés dont external | 0 sur C29, 1 sur la suite rapide (ports locaux) | [Rapport](evidence/C29/transfer.json) · [Figure](evidence/C29/transfer.png) · [JUnit](evidence/C29/junit.xml) · [External](evidence/C29/junit_external.xml) |
| C28 | 2026-12-18, macOS arm64 | Boucle fermée SIM sous dérive, correction Ridge conditionnée au gain mesuré, tests de promotion, garde JUnit, Ruff et cartes | 0 sur les contrôles ciblés | [Preuves](evidence/C28/) |
| C27 | 2026-12-18, macOS arm64 | `uv sync --extra industrial` (asyncua 2.2.0) ; `pytest tests/gateway` (3 tests dont l'intégration OPC UA sur boucle locale, sans chiffrement) | 0 : un cycle publié en OPC UA arrive scoré dans l'audit | [JUnit](evidence/C27/junit.xml) · [HTTP](evidence/C27/http.xml) |
| C26 | 2026-12-18, macOS arm64 | `uv sync --extra tf` (tensorflow 2.20.0, keras 3.16.0) ; `pytest tests/models/test_cnn_keras.py` (4 tests dont 2 `slow`) ; `python -m forge.models.cnn_keras` sur SIM | 0 : MAE Keras ≈ PyTorch, latence p95 Keras 4,5 ms contre 0,6 ms | [Tableau](evidence/C26/keras.md) · [JUnit](evidence/C26/junit_tf.xml) |
| C06 | 2026-12-18, macOS arm64 | `forge datasets nasa download` réel (repli data.nasa.gov, SHA-256 épinglé vérifié), `pytest tests/datasets/test_nasa_milling.py` (8 tests) puis `-m external` (1 test) | 0 : 16 cas, 167 runs, 146 avec VB | [Rapport](evidence/C06/runs_summary.json) · [JUnit](evidence/C06/junit.xml) · [JUnit external](evidence/C06/junit_external.xml) |
| C20 | 2026-12-18, macOS arm64 | Export ONNX sur le test SIM complet, garde JUnit, service en observation via TestClient et Ruff | 0 sur les contrôles ciblés | [Preuves](evidence/C20/) |
| C23 | 2026-12-18, macOS arm64, Docker 29.5.3 | `docker compose build`, `up`, `scripts/smoke_test.sh` depuis un clone vierge ; `pytest tests/demo` ; suite rapide | 0 : image 2,54 Go, tableau de bord en 37 s à froid (entraînement inclus), 9 s sans ; job CI défini, exécution distante non faite | [Fumée](evidence/C23/smoke.txt) |
| C15 | 2026-12-18, macOS arm64 | `pytest tests/models/test_wear.py` (3 tests) ; `forge train wear --config configs/train/wear_nasa.yaml` sur l'archive NASA réelle, deux passages (métriques identiques) | 0 : leave-one-case-out, 145 runs, CNN MAE 0,078 mm contre 0,142 mm pour rang+conditions ; un run corrompu écarté | [Rapport](evidence/C15/wear_nasa.json) · [Tableaux](evidence/C15/wear_nasa.md) · [JUnit](evidence/C15/junit.xml) |
| C25 | 2026-12-18, macOS arm64 | Clone du commit `627c50b` : `doctor --external`, ruff check et format, `check_cards`, `pytest` complet (extras dev, tf, industrial ; tests `slow` et `external` inclus, données BOSCH et NASA présentes), garde JUnit ; `docker compose up` + `smoke_test.sh` (C23) | 0 : 424 tests, aucun saut ni échec | [JUnit complet](evidence/C25/all-tests.xml) · [Commandes](evidence/C25/commands.txt) · [Recette](RELEASE_CHECKLIST.md) · [Démo](DEMO.md) |

### C01 — détails

- Clone vierge de `card/C01` : `uv sync --locked --extra dev` réussi sous Python 3.12.13 et 3.13.14 ; imports torch, onnxruntime, duckdb, h5py réussis ; 23 tests passés sous chaque version.
- `uv.lock` : torch `2.15.0+cpu` depuis l'index CPU PyTorch pour Linux, aucun paquet `nvidia-*` ; torch PyPI `2.15.0` sur macOS/Windows. Extras `tf` (tensorflow 2.20.0, keras 3.16.0) et `industrial` (asyncua 2.2.0) résolus, **non installés ni testés**.
- Installation sous Linux : vérifiée par la CI distante (ci-dessous), pas en local (Docker indisponible).

### C03 — détails

- `demo` (3 machines, 10 jours dont 9 ouvrés, passage à l'heure d'hiver) : 24 071 cycles, 64,0 Mo sur disque, 4,7 s de génération et 5,2 s de commande sur ce portable (Apple Silicon), 0,99 Go de mémoire résidente maximale ; limites de la carte : ≤ 150 Mo et < 3 min. `test` : 304 cycles, 0,9 Mo, 0,12 s (limites < 2 Mo, < 10 s). Source : `docs/evidence/C03/generation_timing.txt`, `docs/evidence/C03/manifest_demo.json`.
- Déterminisme : deux générations de `demo` donnent les mêmes empreintes de tables et les mêmes SHA-256 de fichiers bruts (vérifié à la main, et par test sur `test`, avec une graine différente qui change toutes les empreintes).
- Taux de non-conformité de `demo` (évaluation sur vérité simulée) : lu dans `manifest_demo.json` (`quality`), non ajusté.
- Figures générées depuis `data/sim/demo` : `docs/evidence/C03/sim_*.png`.

### C04 — détails

- Ingestion de `demo` (24 005 cycles gardés sur 24 071 simulés) : 1,2 s au premier passage, 0,44 s à la relance (aucun fichier d'acquisition relu) ; limite de la carte : < 1 min. Source : `docs/evidence/C04/ingest_timing.txt`, `docs/evidence/C04/data_quality_demo.json`.
- Oracle : `curated/` égale `reference/` privé des cycles perdus (trous et lignes tronquées, listés par le manifeste), à l'identique pour toutes les tables et voies, avec une tolérance relative de 1e-6 pour la puissance déclarée en kW ; rejets par raison égaux aux défauts injectés ; vérifié sur un petit scénario à trois machines (tests rapides) et sur `demo` (test `slow`).

### C11 — détails

- Sur le test de `demo` (SIM), le CNN avec contexte atteint **1,221 µm** de MAE sur la cote vraie, contre **1,222 µm** pour le tabulaire retenu et **1,406 µm** pour la référence d'usure. Les intervalles bootstrap se recouvrent. La variante signaux seuls atteint **1,613 µm**. [Comparatif C09/C10/C11](evidence/C11/cnn_demo.md)
- Le tabulaire présente une PR-AUC de **0,759**, contre **0,698** pour le CNN complet à la première graine. Le seuil du CNN a été choisi avec trois positifs mesurés en validation. [Résultats à trois graines](evidence/C11/cnn_seeds.md)
- Sur Apple M5, macOS 26.6.2 arm64 et un thread PyTorch, la latence du CNN complet est de **0,535 ms** au p50 et **0,595 ms** au p95, sur 200 prédictions individuelles. Les six entraînements CNN durent **55,8 s** au total. La commande complète prend **93,7 s**, comparaison avec les références comprise. [Rapport JSON](evidence/C11/cnn_demo.json) · [Courbes d'apprentissage](evidence/C11/cnn_demo_learning.png)
- Répéter l'entraînement avec les mêmes entrées et la même graine donne des prédictions identiques dans le test dédié. Le test vérifie l'égalité après rechargement et une tolérance absolue de 10⁻⁵ en passage lot → cycle.

- Le checkpoint de `demo` donne la même empreinte SHA-256 des prédictions sur 16 cycles dans deux processus Python distincts.

### C18 — détails

La commande complète de démonstration a duré 22,9 s au premier essai avec génération des exports, puis 18,4 s au commit `2f47c6a` avec réingestion isolée des exports existants. Durées affichées par la commande sur Apple M5, hors démarrage de Python. Les deux paquets ont rendu les mêmes décisions et entrées d'audit sur les 50 premiers cycles rejoués, identifiant de version exclu. Les tests comparent aussi les métriques et les scores à graine constante et vérifient le rechargement dans un processus neuf.

### C19 — détails

- Le test de parité rejoue le scénario SIM `test` depuis son début, y compris les résultats de contrôle reçus après un changement de partition. Chaque cycle est comparé au flux hors ligne pour les variables, les estimations et la décision.
- Essai HTTP sur Apple M5, macOS arm64, un processus Uvicorn sur la boucle locale avec audit SQLite. Le p95 du premier essai à trois machines était de 65,4 ms. Le service réutilise la prédiction de cote pour l’intervalle conforme et limite le parallélisme OpenMP dans le thread d’inférence. Le [rapport final](evidence/C19/latency.json) mesure 6,42 ms en séquentiel et 18,34 ms à trois machines au p95, sur 300 cycles par phase après préchauffage.
- Reproduction avec le paquet C18 actif et une session neuve via `uv run uvicorn forge.serving.api:app --port 8000` puis `uv run python scripts/load_test.py --url http://127.0.0.1:8000 --out docs/evidence/C19/latency.json`. Les temps de requêtes de mesure et d’événement sont exclus.

### C21 — détails

- Deux instances locales Uvicorn, une par rejeu, même paquet C18. Commande `uv run forge replay --scenario configs/scenarios/drift.yaml --api http://127.0.0.1:8000 --speed 6000x --mode closed`, puis variante `open` sur le port 8001. Le premier démarrage simultané a rencontré un verrou SQLite. Après correction et relance du mode fermé, les deux rejeux ont abouti. Le mode ouvert a démarré au commit `e186a63`, le mode fermé au commit `7363ea9`. Les rapports indiquent le commit présent à la fin de chaque exécution.
- Les bilans complets sont identiques à ceux de `run_closed_loop` pour `PracticePolicy()` et `ForgePolicy(bundle.models, bundle.params)` à la graine 43. Les séquences SQLite sont continues et les nombres de cycles et de mesures correspondent aux bilans. Le test sous Uvicorn redémarre le serveur après une réponse perdue et vérifie que chaque cycle produit une seule décision.
- Sur ce scénario SIM avec dérive, Forge livre 1 896 pièces non conformes sur 48 063, contre 1 637 sur 48 125 en pratique actuelle. Les contrôles supplémentaires de Forge atteignent 2 908. Cette comparaison porte sur une seule graine.
- L’accélération effective des deux rejeux complets atteint environ 4 494× en mode ouvert et 4 845× en mode fermé pour 6 000× demandés. Le débit HTTP limite le rattrapage. Pour le contrôle à 600×, le [relevé SQLite](evidence/C21/speed_600.json) donne 604× sur 1 733 cycles avant interruption volontaire du client (code 130). La tolérance de 2 % tient compte de la résolution d’une seconde sur 61 secondes de mesure. Le test à horloge contrôlée vérifie séparément une échéance à une microseconde près.

### CI distante

- 2026-12-18, `main` : les exécutions des fusions C15, C26 et C27 ont échoué (test du tableau de bord après publication de l'étude NASA, et job Docker sur des volumes montés non inscriptibles) ; corrigés au commit `d4d8dfb` (jobs Docker et Python 3.12 réussis, Python 3.13 aussi : exécution `50309571941` réussie).

- 2026-12-10, GitHub Actions `ubuntu-latest`, commit `73cb9b2` : jobs Python 3.12 et 3.13 réussis ; `torch==2.15.0+cpu` installé ; 23 tests, aucun saut. Exécution `48627804979`.
- Exécution précédente `48627634668` en échec : `astral-sh/setup-uv@v10` introuvable (l'action ne publie pas d'étiquette majeure), corrigé par épinglage sur `v10.4.2`.

### C22 — Tableau de bord

Code local sur `card/C22` depuis C21 (`ea9baf1`). Le dépôt principal interdit l’écriture des références Git et son main local précède Forge. Le clone conserve les cartes hors versionnement conformément au .gitignore.

- Code 0 pour la synchronisation verrouillée avec extra dev, doctor, Ruff (analyse et format), check_cards et les tests C22 avec leur garde JUnit.
- Suite rapide hors slow et external, code 1 pour pytest et check_junit. Les deux tests C21 de reprise et de boucle ouverte échouent sur sock.bind, opération interdite sur 127.0.0.1. Après cette campagne, le test C22 a été renforcé en mode attente opérateur et rejoué séparément.
- Inspection navigateur réalisée le 2026-12-18 (Chromium headless, rejeu `demo` à 60× en boucle fermée) : cinq pages et vue 390 px relues, aucune exception. Le [guide local](../dashboard/README.md) décrit le lancement.
- Les commandes suivantes régénèrent les preuves SIM avec le paquet de test. Le client FastAPI en mémoire utilise le vrai journal SQLite. Les pages sont examinées pendant le rejeu. Les tests de rapports vérifient aussi le refus d’une source incohérente.

```sh
FORGE_DASHBOARD_REPORT=docs/evidence/C22/replay.json uv run pytest -q tests/dashboard --junitxml=docs/evidence/C22/junit.xml
uv run python scripts/check_junit.py docs/evidence/C22/junit.xml
```

### C24 — Publication technique

Développement sur `card/C24` à partir de la copie locale C22, afin de comparer les limites présentées par le tableau de bord. Le main du dépôt initial est antérieur à Forge. La sous-commande est enregistrée dans le groupe `report` existant de `forge.evaluation.cli`.

- Retour 0 pour `uv sync --locked --extra dev`, doctor, Ruff (analyse et format), `uv run forge report build` et `uv run forge report build --check`. Les documents régénérés ont aussi été comparés octet par octet au commit `b8cea0a`.
- Retour 0 pour `uv run pytest -q tests/evaluation/test_report_build.py --junitxml=docs/evidence/C24/junit.xml` et la garde JUnit ciblée. [Tests](evidence/C24/junit.xml) et [contrôle des limites](evidence/C24/coherence.md).
- [Rapport technique](REPORT.md), [résumé anglais](REPORT_EN.md), [fiche du paquet SIM](MODEL_CARD.md). Le générateur utilise les preuves versionnées et ne charge aucun modèle sérialisé. Les études NASA et ONNX ne sont pas encore disponibles.
- Suite rapide hors slow et external sur la version finale, retour 1 pour pytest et la garde globale. Seuls les tests C21 de reprise et de boucle ouverte échouent sur l’ouverture du port local (`PermissionError`). Le contrôle des cartes réussit.

### C29 — Transfert des vibrations BOSCH vers M03

Travail dans le clone local Forge depuis C24. Le main initial précède Forge. Le répertoire BOSCH local provient de la copie de travail public. Le chargeur vérifie les empreintes des fichiers contre le manifeste du dépôt. Aucune substitution par SIM.

L’autoencodeur de C13 apprend sur les processus normaux de M01 et M02. La validation source détermine l’agrégation des erreurs par fichier. Les variantes utilisent les mêmes préfixes d’un tirage de processus normaux de M03. Le test commun est strictement postérieur à l’année d’adaptation. La comparaison SPC utilise les amplitudes RMS de C13. Le [rapport](evidence/C29/transfer.json) documente les paramètres, le tirage et les limites. La [figure](evidence/C29/transfer.png) montre les scores absolus et leurs écarts appariés par rapport au réseau source.

Depuis la racine du dépôt avec les données BOSCH de C05 disponibles localement, régénérer les preuves avec ces commandes.

```sh
uv run python -m forge.anomaly.transfer --out docs/evidence/C29
uv run pytest -q tests/anomaly/test_transfer.py --junitxml=docs/evidence/C29/junit.xml
uv run pytest -q -m external tests/anomaly/test_transfer.py --junitxml=docs/evidence/C29/junit_external.xml
```

Retour 0 pour les commandes ci-dessus, les gardes JUnit ciblées, la synchronisation verrouillée, doctor, Ruff et le contrôle des cartes. Le rapport indique un arbre modifié pendant le calcul, car les tests et la documentation étaient en cours de rédaction. Le calcul correspond au commit 730eece. Seul le dessin des courbes a ensuite changé pour distinguer recalage et ajustement fin. La figure a été régénérée depuis le JSON sans réévaluer les modèles.

Le faible avantage apparent de l’entraînement depuis zéro aux budgets les plus élevés reste compatible avec une absence de gain. Le nombre d’anomalies et le tirage unique ne permettent pas de recommander un budget minimal. La suite rapide et sa garde JUnit retournent 1 à cause des tests de reprise et de boucle ouverte C21, bloqués sur socket.bind.

### Revue C22 du 18 décembre 2026

Les vues Atelier et Décisions reprennent les motifs C17 avec leurs valeurs au moment du cycle. Études présente les comparaisons SIM sous dérive et ONNX, puis les données BOSCH de transfert. [Tests AppTest et rejeu](evidence/C22/review.xml) et garde JUnit réussis. Le [script de captures](../tests/dashboard/capture.py) a été exécuté le 2026-12-18 sur un rejeu réel ; captures sous `docs/evidence/C22/`. Pas de test de clic dans le navigateur : acquittement et refus restent couverts par AppTest.

### C15 — détails

- Source NASA, 16 cas. Le run 1 du cas 2 a des amplitudes jusqu'à 1e34 sur les six voies, alors que tous les autres runs restent sous 10 V (plage d'acquisition) : il est écarté par une règle écrite et listé dans le rapport (`metrics.excluded_runs`). Sans cet écart, Ridge et le CNN divergeaient (MAE de l'ordre de 1e28) : constaté, puis corrigé avant toute lecture de résultat exploitable.
- Résultats (MAE, leave-one-case-out, IC bootstrap par cas à 95 %) : moyenne 0,200 ; rang+conditions 0,142 [0,100 ; 0,185] ; Ridge 0,106 [0,078 ; 0,142] ; GBM 0,128 [0,096 ; 0,165] ; CNN 0,078 [0,063 ; 0,095]. Les intervalles de Ridge, GBM et rang+conditions se recouvrent largement ; seul le CNN se détache légèrement de la baseline, avec une seule graine.
- Limites : 16 cas dont 8 répétitions de réglages, hyperparamètres fixés sans recherche, variables temporelles seulement (fréquence d'échantillonnage inconnue). Aucune conclusion au-delà de ce jeu.
