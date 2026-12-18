# Architecture et contrats

Ce document est la référence partagée par toutes les cartes. Une carte qui doit s'écarter d'un contrat le modifie **ici** dans le même commit et le signale dans son compte rendu. Les valeurs physiques sont des hypothèses illustratives, pas des spécifications NTN.

## Vue d'ensemble

```text
            ┌──────────── SIM : simulateur de ligne (C03) ────────────┐
            │ machines M1..M3 · outil · thermique · lots · défauts     │
            │ step(actions) ⇄ boucle fermée de décision (C16, C21)     │
            └──────┬───────────────────────────────┬──────────────────┘
                   │ exports bruts hétérogènes      │ vérité cachée (truth/)
                   ▼                                │ évaluation seulement
   BOSCH (C05) ─┐  ingestion + qualité (C04)        │
   NASA  (C06) ─┼─► couche curated (Parquet, DuckDB) │
                │                                   │
                ▼                                   ▼
        features (C08) : signal + état machine « as-of », une seule implémentation
                │
        protocole (C07) : splits temporels, métriques, tests de fuite, rapports
                │
   ┌────────────┼──────────────┬──────────────────┬───────────────┐
   ▼            ▼              ▼                  ▼               ▼
 baselines   tabulaire       1D-CNN           anomalies       usure NASA
 SPC (C09)   (C10)           (C11)            Bosch (C13)     (C15)
                └──────┬───────┘                  │
                 incertitude conforme (C12)  dérive & monitoring (C14)
                       └─────────────┬────────────┘
                          décision coûts (C16) + explications (C17)
                                     │
                          registre d'artefacts (C18)
                                     │
             service FastAPI à état (C19) ── ONNX (C20)
                    ▲            │ journal d'audit (SQLite)
       rejeu (C21) ─┘            ▼
                          tableau de bord atelier (C22) ── Docker Compose (C23)
```

## Arborescence cible

```text
src/forge/
  cli.py                 point d'entrée `forge` ; chaque carte enregistre son sous-groupe en une ligne
  config.py              chargement YAML + validation Pydantic
  contracts/             C02 : schémas des tables, unités, validation
  sim/                   C03 : physique, ligne pas à pas, scénarios, exports bruts
  ingest/                C04 : parseurs bruts, normalisation, qualité, entrepôt
  datasets/              C05, C06 : téléchargement épinglé, sommes de contrôle, chargeurs
  features/              C08 : features signal, état machine incrémental, construction batch
  evaluation/            C07 : splits, métriques, seuils (reprend pmai/evaluation.py), fuites, rapports
  models/                C09 baselines, C10 tabulaire, C11 cnn, C12 conformal, C15 usure
  anomaly/               C13
  monitoring/            C09 spc, C14 drift/state
  decision/              C16 politique et coûts, boucle fermée ; C17 explications
  registry/              C18
  serving/               C19 API, état en ligne, audit ; C20 ONNX
  replay/                C21
dashboard/app.py         C22 (Streamlit, pages dans dashboard/pages/)
configs/scenarios/       test.yaml, demo.yaml, drift.yaml
configs/costs.yaml       coûts hypothétiques de décision
configs/train/           configurations d'entraînement
data/                    jamais versionné (sauf README) ; voir ci-dessous
artifacts/               sorties locales, non versionnées
docs/evidence/<carte>/   preuves conservées (JSON, JUnit, PNG ≤ 1 Mio chacun)
tests/                   tests par module ; fixtures générées, jamais de gros fichiers
```

Le package historique `pmai` est renommé `forge` par C01 ; `pmai/evaluation.py` (seuil sous coût, sentinelle « aucune alerte ») est conservé et déplacé dans `forge/evaluation/thresholds.py` avec ses tests.

## Disposition des données

```text
data/sim/<scenario>/raw/          exports bruts simulés (ce que les machines produiraient)
data/sim/<scenario>/reference/    oracle propre émis par le simulateur : sert UNIQUEMENT aux tests de C04 et aux fixtures
data/sim/<scenario>/curated/      tables reconstruites par l'ingestion (C04) : seule entrée des pipelines
data/sim/<scenario>/truth/        vérité cachée du simulateur : JAMAIS en entrée d'un modèle
data/sim/<scenario>/manifest.json graine, configuration, version du simulateur, dates de début des dérives
data/external/bosch_cnc/          copie épinglée du dépôt Bosch + checksums
data/external/nasa_milling/       archive NASA + checksums
```

## Domaine simulé (C03)

Finition de l'alésage d'une bague par tournage dur, trois machines, deux équipes par jour. Phénomènes modélisés, chacun avec ses paramètres dans le scénario YAML :

| Phénomène | Modèle simplifié | Effet observable |
|---|---|---|
| Usure en dépouille VB | croissance de type Taylor, vitesse aléatoire par plaquette, accélérée par la dureté du lot | cote d'alésage qui diminue, puissance broche et vibration qui augmentent, Ra qui augmente |
| Changement de plaquette | VB remis à 0, décalage aléatoire de position de plaquette | saut de cote |
| Dilatation thermique | montée exponentielle après démarrage ou pause, refroidissement pendant les arrêts | dérive de cote en début d'équipe |
| Lot de matière | dureté HRC aléatoire par lot | puissance, vitesse d'usure |
| Broutage | composante vibratoire vers 300 Hz quand l'usure ou la dureté dépasse un seuil | circularité et Ra dégradées |
| Ébréchure | événement rare, saut d'usure et impulsions vibratoires | pièces non conformes immédiates |
| Défauts capteur | coupure, signal figé, pics | données à rejeter, pas une pièce défectueuse |
| Correction d'offset | règle opérateur actuelle à partir des pièces mesurées, ou action de la politique | saut de cote voulu |
| Contrôle | 1 pièce sur N mesurée (défaut N = 10), délai de mesure, bruit de jauge | étiquettes rares et retardées |

Équations, paramètres, limites et format des exports `raw/` : [SIMULATOR.md](SIMULATOR.md). Le simulateur expose deux modes : génération batch d'un scénario complet et `LineSimulator.step(actions)` pas à pas, déterministe à graine égale, utilisé par la boucle fermée.

## Contrats des tables curated (C02)

Horodatages : `timestamp[us, UTC]`. Identifiants : chaînes. Unités dans le nom de colonne.

Référence exacte (types Arrow, nullabilité, bornes, clés) : [DATA_CONTRACT.md](DATA_CONTRACT.md), généré depuis `src/forge/contracts/schema.py` par `forge contracts doc`. Précisions fixées par C02 : clé de `signals` = (`cycle_id`, `channel`) ; `coolant_temp_c` et `ambient_temp_c` sont nullables (capteur absent, jamais de valeur inventée) ; `truth.fault` vaut `none` hors défaut ; les colonnes de valeur de `truth` n'existent dans aucune autre table (testé).

**cycles**

| Colonne | Type | Description |
|---|---|---|
| cycle_id | str | unique, `"{machine_id}-{seq:07d}"` |
| part_id | str | numéro de série de la pièce, unique |
| machine_id | str | `M1`, `M2`, `M3` (SIM) |
| tool_id | str | plaquette active |
| program_id | str | référence pièce / programme |
| material_lot | str | lot matière |
| material_hrc_cert | float | dureté du certificat matière (connue avant usinage, bruitée par rapport à la vraie dureté) |
| start_ts, end_ts | timestamp UTC | début et fin du cycle ; `end_ts` = instant de décision |
| setpoint_offset_um | float | compensation active pendant le cycle |
| spindle_speed_rpm, feed_mm_rev | float | consignes |
| cycle_time_s | float | durée mesurée |
| coolant_temp_c, ambient_temp_c | float | températures |
| signal_status | str | `ok`, `missing`, `degraded` |

**signals** (partitionné par `machine_id` et date)

| Colonne | Type | Description |
|---|---|---|
| cycle_id | str | clé vers cycles |
| channel | str | `spindle_power_w` (250 Hz), `vib_accel_g` (1 kHz) en SIM, sur la passe de finition seulement (1 s et 0,512 s, voir [SIMULATOR.md](SIMULATOR.md)) |
| sample_rate_hz | float | fréquence d'échantillonnage |
| values | list<float32> | échantillons du cycle |

**measurements**

| Colonne | Type | Description |
|---|---|---|
| measurement_id | str | unique |
| part_id, cycle_id | str | pièce mesurée et cycle qui l'a produite |
| station_id | str | machine de contrôle |
| measured_ts | timestamp UTC | instant où le résultat devient **disponible** |
| bore_dev_um | float | cote mesurée − nominale |
| roundness_um, ra_um | float | circularité, rugosité ; peuvent être absentes |
| gauge_status | str | `ok` ou `rejected` |

**events**

| Colonne | Type | Description |
|---|---|---|
| event_id | str | unique |
| machine_id | str | machine concernée |
| ts | timestamp UTC | instant de l'événement |
| event_type | str | `tool_change`, `offset_correction`, `warmup_start`, `stop`, `restart`, `alarm` |
| tool_id | str ou nul | plaquette concernée |
| value | float ou nul | ex. Δ offset en µm |
| source | str | `operator`, `automatic`, `policy` |

**truth** (SIM seulement) : `cycle_id, vb_mm, thermal_um, insert_offset_um, true_bore_dev_um, true_roundness_um, true_ra_um, fault, conforming`.

**Spécification qualité** (`configs/scenarios/*.yaml`) : tolérance d'écart de cote, circularité maximale, Ra maximal. Une pièce est conforme si les trois critères sont respectés.

## Règles transverses

**As-of.** Une variable du cycle `c` n'utilise que des informations disponibles à `end_ts(c)` : signaux de `c`, événements de `ts ≤ end_ts(c)`, mesures de `measured_ts ≤ end_ts(c)`. Pour une mesure, la date utile est sa disponibilité, pas la date de production de la pièce.

**Une seule implémentation des features.** `features.state.MachineState` est mis à jour événement par événement ; la construction batch (entraînement) et le service en ligne utilisent la même classe. Un test de parité batch ↔ en ligne est obligatoire. Variables, unités, groupes d'ablation et règles de disponibilité : [FEATURES.md](FEATURES.md).

**Splits.** SIM : blocs de jours calendaires consécutifs `train / validation / calibration / test`, dans cet ordre, définis dans le scénario (`splits`, somme = `calendar.days`) et recopiés dans le manifeste. Choix des modèles, hyperparamètres et seuils sur validation ; quantiles conformes sur calibration ; test évalué une fois. Un split aléatoire n'est autorisé que comme analyse montrant l'optimisme qu'il produit.

**Étiquettes.** Les modèles s'entraînent sur les pièces mesurées seulement. Une pièce mesurée est non conforme dès qu'un critère mesuré est violé ; circularité ou Ra absents signifient « non contrôlé » et la pièce est acceptée sur le reste (`models.tabular.nonconforming_label`). La vérité SIM sert à évaluer aussi les pièces non mesurées, avec un libellé explicite « évaluation sur vérité simulée ».

**Rapports.** Tout rapport JSON contient : `schema_version`, source (`SIM`/`BOSCH`/`NASA`), empreinte SHA-256 des données, graine, commit git, versions des bibliothèques, configuration, partitions, métriques, limites. Les tableaux de la documentation sont générés depuis ces rapports.

**Interfaces de modèles.** Tout prédicteur de qualité expose `fit(train_frame, validation_frame)`, `predict(frame) -> DataFrame[cycle_id, pred_bore_dev_um, p_nonconforming]`, `save(dir)`, `load(dir)`. Tout détecteur expose `fit`, `score(frame) -> DataFrame[cycle_id, anomaly_score]`. Les cartes C10–C13 respectent ces signatures pour être interchangeables dans C16, C18 et C19. `TabularQualityModel` ajoute `predict_quantiles(frame) -> DataFrame[cycle_id, q05_um, q50_um, q95_um]` (C12). Les cartes d'entraînement ajoutent leur modèle sous la commande partagée `forge train <modèle>` via `models.tabular.train_commands`. `models.conformal.ConformalWrapper(predictor, method)` (`split`, `mondrian`, `cqr`) enveloppe tout prédicteur de cette interface : `calibrate(frame)` (pièces mesurées de la partition calibration seulement), `predict_interval(frame) -> DataFrame[cycle_id, lo_um, hi_um, state]` avec `state` ∈ {`conforme_sur`, `incertain`, `non_conforme_probable`} (tolérance de cote seulement). `AdaptiveConformal` (ACI) est mis à jour en ligne : `interval(point, key)`, `update(y_true, interval, key)` ; `replay_adaptive` rejoue un flux dans l'ordre de disponibilité, comme le fera C19.

**CNN de métrologie (C11).** `models.cnn.CNNQualityModel` suit l'interface de prédiction commune. Chaque ligne ajoute une colonne `signals` au format de `FeatureStream` ({voie → (échantillons, fréquence)}). Les deux branches exploitent les fenêtres fixes de puissance et d'accélération. La variante complète concatène les variables du groupe C08 `context`. Les voies indisponibles sont masquées avec un indicateur par voie. La normalisation est ajustée sur les pièces mesurées de train. Le point de sauvegarde et le seuil d'alerte sont choisis sur validation. La commande `forge train cnn` évalue les variantes sur les mêmes partitions que C09/C10 et écrit le modèle complet de la première graine dans `cnn.pt`. `CNNQualityModel.load(dir)` charge les poids et la normalisation sur CPU.

**Données BOSCH (C05).** `datasets.bosch.download_bosch(dest)`, `verify_bosch(dest)`, `BoschIndex.load(dest)` (une ligne par fichier : `file, machine, operation, label, timeframe, period_start, n_samples, duration_s, bytes, sha256, path` ; vérifie toutes les sommes de contrôle avant de répondre) et `load_signal(row) -> ndarray (n, 3) float32`, qui revérifie le fichier lu. Le manifeste SHA-256 est versionné ; aucune donnée ne l'est.

**Détecteurs d'anomalies (C13).** `anomaly.detectors.AnomalyDetector(method, features, group)` (`rms_spc`, `iforest`, `mahalanobis`) et `anomaly.autoencoder.AutoencoderDetector` : `fit`, `score(frame) -> DataFrame[cycle_id, anomaly_score]`, `save`, `load`. Un cycle sans variables exploitables a un score NaN. L'artefact pour C16 est `artifacts/models/anomaly_sim/anomaly.joblib` (variables signal de C08, groupes par machine) ; les seuils à 1 % et 5 % de fausses alertes sont dans `metrics.thresholds` du rapport `anomaly_sim.json`. Commande : `forge train anomaly --config configs/train/anomaly_{bosch,sim}.yaml`.

**Moniteur de dérive (C14).** `monitoring.drift.DriftMonitor(config).fit(features_train, predictions_train)` garde, par machine, la référence d'entraînement. `update(cycle_features, prediction) -> DriftStatus` à la fin d'un cycle, `update_measurement(cycle_id, machine_id, bore_dev_um) -> DriftStatus` quand la mesure devient disponible (`measured_ts`) ; `DriftStatus(machine_id, state, reasons, kind, scores)` avec `state` ∈ {`ok`, `surveillance`, `alerte`} (`monitoring.state.DriftState`), `kind` ∈ {`aucune`, `procédé`, `modèle`, `procédé+modèle`, `données`}. Indicateurs : PSI et KS par variable et PSI de la prédiction sur fenêtre glissante, AUC d'un classifieur de domaine, EWMA/CUSUM des résidus (C09), couverture glissante d'un intervalle conforme (C12), part de cycles dont `signal_status` n'est pas `ok`. Les seuils ne sont jamais fixés à la main : `end_calibration()` les fixe sur un tronçon sans dérive rejoué d'abord en mode calibration (première moitié de la validation) ; tailles de fenêtre, persistance et niveau de quantile sont fixés a priori dans `DriftConfig`. `run_stream` rejoue cycles et mesures dans l'ordre de disponibilité (mesure d'abord à égalité d'horodatage) : le batch est ce rejeu, le service temps réel appelle les mêmes `update*` (test de parité). `forge monitor evaluate --scenario <yaml> --seeds N` rapporte, par dérive injectée, détection et délai (minutes, pièces) et, hors dérive, les épisodes de fausse alerte par 1000 cycles (ARL0), intervalles bootstrap par exécution.

**Décision (C16).** `decision.decide(context: DecisionContext, params: DecisionParams) -> Decision` est une fonction pure, sans état : pièce (`accepter`, `controler`), machine (`corriger_offset`, `changer_plaquette`, `arreter_regleur`), avec codes raison. `DecisionRecord` (`cycle_id`, résumé des entrées, actions, raisons, version du modèle) est le schéma d'audit repris par C19. Les politiques comparées (`decision.runs.Policy` : pratique actuelle, SPC, Forge) gardent la mémoire d'une exécution ; `decision.loop.run_closed_loop(policy, scenario, seeds)` les fait agir sur le simulateur avec des nombres aléatoires communs. La vérité est retirée des sorties avant qu'une politique les voie. `forge decide evaluate --scenario <yaml> --seeds N --out <rapport>` règle les paramètres sur des graines de réglage, juge sur d'autres, et rapporte coûts, différences appariées et sensibilité (`--params` reprend les réglages d'un rapport).

**Registre local (C18).** `forge train --config configs/train/demo.yaml` reprend la chaîne tabulaire de C16. Chaque exécution ingère les exports vérifiés dans un répertoire temporaire indépendant. Le registre publie le paquet par renommage après contrôle du manifeste, de la fiche Markdown et du modèle sérialisé. L'identifiant dépend des métadonnées, dont la date de création, et des empreintes des fichiers. La promotion remplace atomiquement le pointeur `current`. Les empreintes détectent les modifications accidentelles. Le registre doit rester de confiance pour charger Joblib.

`forge.registry.Bundle.load(path)` et `current_bundle()` créent chacun un flux indépendant. Pour chaque `CycleOutput` en ordre chronologique, `bundle.score_cycle(output)` traite les événements et les mesures disponibles, puis renvoie un `DecisionRecord` dont `model_version` identifie le paquet. Seuls les événements observés confirment les actions de l'opérateur. Le service appelant gère l'ordre et la déduplication des messages.

**Rejeu SIM (C21).** `forge replay` attribue un UUID à la simulation et numérote les messages à partir de zéro. Le client conserve une seule requête en attente. En cas de coupure, il la renvoie avec une temporisation exponentielle de 250 ms à 5 s. Le serveur inscrit le numéro et la référence à la réponse dans la même transaction SQLite que la décision. Il vérifie le contenu d’une tentative répétée avant de restituer sa réponse. Chaque processus Uvicorn traite une seule simulation à la fois.

Au redémarrage du serveur, la première requête du client encore actif déclenche la reconstruction des états machine, des moniteurs et des acquittements. Cette reconstruction lit l’historique dans l’ordre et vérifie que les décisions recalculées correspondent à celles du journal. Un changement de paquet ou une divergence interrompt la reprise. La durée de reconstruction dépend de la longueur du rejeu.

## Décisions techniques

| Sujet | Choix | Raison |
|---|---|---|
| Langage, outillage | Python 3.12, uv, ruff, pytest | reproductible, rapide |
| Stockage | Parquet (pyarrow) + DuckDB pour les jointures as-of | standard data, SQL lisible, sans serveur |
| ML tabulaire | scikit-learn (HistGradientBoosting, linéaire) | demandé par l'offre, suffisant |
| DL | PyTorch CPU, dépendance obligatoire | demandé par l'offre, cœur du projet |
| Interopérabilité | ONNX + onnxruntime | déploiement industriel courant |
| API | FastAPI + Pydantic, état en mémoire, audit SQLite | simple et traçable |
| UI | Streamlit + Plotly | rapide, déjà connu du projet |
| Configuration | YAML validé par Pydantic | scénarios et coûts lisibles par un non-développeur |
| Livraison | Docker Compose | démonstration en une commande |
