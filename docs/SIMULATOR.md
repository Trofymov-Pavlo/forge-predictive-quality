# Simulateur de ligne de tournage dur (source SIM)

Le simulateur (`src/forge/sim/`, carte C03) produit des données machine et contrôle horodatées pour une ligne de finition d'alésage de bagues. Il sert à démontrer toute la chaîne : ingestion de formats hétérogènes, variables « as-of », modèles, détection de dérive et surtout l'évaluation **en boucle fermée** d'une politique de décision.

**Ce qu'il n'est pas** : un jumeau numérique calibré. Aucune valeur ne vient d'une machine NTN ni d'une spécification NTN ; les ordres de grandeur sont ceux de la littérature générale sur le tournage dur, choisis pour être plausibles et documentés. Toute figure ou tout rapport issu de ces données porte la mention `SIM`.

Commande : `uv run forge sim generate --scenario configs/scenarios/demo.yaml --out data/sim/demo`. Les tailles, temps, comptes et taux de non-conformité d'un scénario se lisent dans son `manifest.json` ; ceux de `demo` sont conservés dans [evidence/C03/manifest_demo.json](evidence/C03/manifest_demo.json).

## Domaine simulé

Trois machines (`M1`, `M2`, `M3` dans `demo`) usinent en finition l'alésage de bagues en acier trempé avec des plaquettes CBN, en deux équipes (06:00-14:00, 14:00-22:00, heure de Paris) avec deux pauses de 20 minutes. Chaque cycle produit une pièce ; une pièce sur N (N = `control.sample_every_n`, 10 par défaut) est mesurée par une machine de contrôle, avec un délai.

## Équations

Notations : `n` rang de la pièce sur la plaquette active, `VB` usure en dépouille (mm), `HRC` dureté vraie du lot, `T` contribution thermique à la cote (µm). Les docstrings de `physics.py` répètent ces équations avec leurs unités.

| Phénomène | Modèle | Paramètres (YAML ou constante de `physics.py`) |
|---|---|---|
| Usure | `ΔVB = 0,02 (e^{-n/15} − e^{-(n+1)/15}) + r · h · (1 + 3 · clip(VB/VB_lim − 0,6, 0, 0,4)²)` : rodage, phase linéaire, accélération plafonnée | `wear.rate_mm_per_cycle` (r moyen), `wear.rate_cv` (dispersion log-normale par plaquette), `wear.vb_limit_mm` |
| Effet dureté sur l'usure | `h = (1 + s)^(HRC − HRC_moy)` | `wear.hardness_sensitivity`, `material.hrc_mean` |
| Critère de fin de vie | VB = 0,3 mm, critère usuel d'usure en dépouille de l'ISO 3685, cité comme référence | `wear.vb_limit_mm` |
| Écart de cote vrai | `Δd = offset + δ_plaquette + k_VB · VB + T − 0,5 (HRC − HRC_moy) − 2 · ébréchée + ε`, `ε ~ N(0, 1 µm)` | `wear.bore_um_per_mm` (k_VB < 0), `insert_change.position_sd_um` (δ) |
| Thermique | `T(t+Δt) = T∞ + (T(t) − T∞) e^{−Δt/τ}` ; en marche `T∞ = A`, τ = montée ; à l'arrêt `T∞ = 0`, τ = refroidissement | `thermal.amplitude_um`, `thermal.warmup_tau_min`, `thermal.cooldown_tau_min` |
| Défaut de liquide de coupe | `A × (1 + intensité)`, liquide + 4 °C × intensité | faute `thermal_drift` |
| Rugosité | `Ra = f²/(32 r_ε) · (1 + 0,8 VB/VB_lim) + 0,3 · s_broutage + 0,6 · ébréchée`, r_ε = 1,2 mm | avance de la machine |
| Circularité | `1,2 + 1,0 VB/VB_lim + g · s_broutage + 1,5 · ébréchée` µm | `chatter.roundness_gain_um` (g) |
| Broutage | indice `I = (VB/VB_c)(1 + 0,1 (HRC − HRC_c))`, sévérité `s = min(1, 4 (I − 1))` si `I > 1` ; sinusoïde vers `f_c` (± 5 Hz par plaquette) d'amplitude 0,4 g · s | `chatter.vb_threshold_mm`, `chatter.hrc_threshold`, `chatter.frequency_hz` ; faute `chatter` (sévérité imposée) |
| Ébréchure | événement de probabilité p par cycle : saut de VB, arête ébréchée jusqu'au changement, impulsions vibratoires à chaque tour | `chipping.probability_per_cycle`, `chipping.wear_jump_mm` ; faute `chipping` (p × intensité) |
| Puissance broche | `P = 600 + 900 (N/2000)(f/0,10)(1 + 0,6 VB/VB_lim)(1 + 0,03 (HRC − HRC_moy))` W, rampe d'entrée 0,1 s, ondulation 1 % au tour, bruit 15 W | vitesse et avance de la machine |
| Vibration | `σ(VB) ε(t) + 0,02 sin(2π f_rot t) + broutage + impulsions`, `σ = 0,05 (1 + 1,5 VB/VB_lim)` g | — |
| Matière | dureté vraie par lot `N(HRC_moy, σ) + décalage` ; certificat = vraie + `N(0, σ_cert)` arrondi à 0,1 ; **seul le certificat sort du simulateur** | `material.*` ; faute `hardness_shift` (lots ouverts après la date) |
| Usure accélérée | `r × intensité` pendant la fenêtre | faute `accelerated_wear` |
| Capteurs | coupure (acquisition absente, `signal_status = missing`), gel (vibration constante, `degraded`), pics (3 échantillons à pleine échelle, `degraded`) | `sensors.*_probability` ; fautes `sensor_*` (probabilité = intensité) |
| Contrôle | mesure = vraie + `N(0, σ_jauge)` arrondie à 0,1 µm ; délai `max(5 min, N(μ, σ))` ; 0,5 % de mesures rejetées (erreur grossière, `gauge_status = rejected`) ; Ra mesuré sur une pièce contrôlée sur cinq | `control.*` |

Valeurs du scénario `demo` (illustratives) : r = 0,00075 mm/pièce, VB_lim = 0,3 mm, k_VB = −20 µm/mm, A = 5 µm, τ = 30 min en montée et 60 min au refroidissement, HRC moyen 60, tolérance ±8 µm, circularité ≤ 4 µm, Ra ≤ 0,8 µm.

### Acquisition

Les signaux ne couvrent que la **passe de finition** : 1 s de puissance broche (250 Hz, 250 échantillons) et 0,512 s d'accélération (1 kHz, 512 échantillons, résolution spectrale ≈ 2 Hz). Les valeurs sont numérisées en `int16` (pleine échelle 10 kW et ±16 g) ; `reference/signals` contient les valeurs déquantifiées en float32, exactement `comptes × échelle`.

## Pratique actuelle et décisions

`CurrentPracticePolicy` modélise la pratique d'atelier et sert de baseline à C16 :

- changement de plaquette tous les `operator.tool_life_parts` pièces ;
- changement de plaquette dès qu'une pièce mesurée sort en circularité ou en Ra ;
- correction d'offset quand une pièce mesurée dépasse `operator.correction_threshold_um` (la moitié de la tolérance) : l'opérateur applique moins la moyenne des `window_parts` dernières mesures valides, en ignorant les pièces produites avant le dernier réglage.

Faiblesse volontairement conservée : le matin, l'opérateur reçoit les mesures des dernières pièces de la veille (machine chaude) et peut corriger une machine froide. C'est l'un des gains possibles d'une politique prédictive.

Actions acceptées par `LineSimulator.step(actions)` : `offset_correction(machine, delta_um)`, `tool_change(machine)` (2 minutes d'arrêt), `stop(machine, minutes)` (la machine refroidit), `inspect(part_id)` (mesure hors échantillonnage), ou aucune. Les actions s'appliquent à `end_ts` du dernier cycle rendu ; si le cycle suivant de la machine visée a déjà commencé, l'action est appliquée juste après lui.

## Déterminisme et nombres aléatoires communs

Chaque machine possède ses propres générateurs, dérivés de `SeedSequence([graine, rang_machine])`, un par usage : durées de cycle, bruit de procédé, plaquettes, lots, jauge. Chaque cycle consomme le même nombre de tirages quoi qu'il arrive. Deux politiques rejouées sur la même graine voient donc les mêmes lots, les mêmes plaquettes et le même bruit, et ne diffèrent que par leurs actions : la comparaison de C16 n'est pas brouillée par le hasard. La corruption des exports bruts utilise un générateur séparé (`SeedSequence([graine, 10000])`).

La génération batch est la boucle pas à pas pilotée par `CurrentPracticePolicy` : un test vérifie que le rejeu pas à pas redonne les mêmes empreintes que `generate`.

## Calendrier

Jours ouvrés `calendar.working_weekdays` (du lundi au samedi dans `demo`), postes contigus fusionnés, pauses retirées. Les heures locales sont converties en UTC par `zoneinfo` : `demo` traverse le passage à l'heure d'hiver du dimanche 25 octobre 2026, et 06:00 local vaut 04:00 UTC avant, 05:00 UTC après. Aucune production n'a lieu pendant l'heure ambiguë (02:00-03:00 local). Événements : `warmup_start` à l'ouverture du jour, `stop` (source `automatic`) à chaque pause et fin de poste, `restart` à la reprise.

## Sorties

```text
data/sim/<scénario>/
  manifest.json
  reference/cycles.parquet, measurements.parquet, events.parquet
  reference/signals/machine_id=<M>/date=<AAAA-MM-JJ local>/part-0.parquet
  truth/truth.parquet
  raw/machines/<M>_cycles.csv
  raw/station/<station>_measurements.csv
  raw/mes/events.jsonl
  raw/signals/<M>/<AAAA-MM-JJ local>.npz
```

`reference/` et `truth/` suivent exactement les contrats C02 ([DATA_CONTRACT.md](DATA_CONTRACT.md)). `reference/` est l'oracle des tests d'ingestion (C04) et des fixtures ; `truth/` ne sert qu'à l'évaluation. Aucune colonne de `truth` n'apparaît dans `reference/` ni dans `raw/` (testé).

## Format `raw/` (contrat pour C04)

Les horodatages bruts ont une résolution de la milliseconde. Toutes les valeurs numériques brutes redonnent exactement celles de `reference/` (arrondis faits dans le simulateur).

### CSV machine, un dialecte par machine

Une ligne d'en-tête, puis une ligne par cycle. `cycle_no` est le compteur de la machine : `cycle_id = "{machine}-{cycle_no:07d}"`. Cellule vide = valeur absente.

| Champ (contrat) | `M1` : `csv-en` | `M2` : `csv-fr` | `M3` : `csv-iso-offset` |
|---|---|---|---|
| séparateur / décimale | `,` / `.` | `;` / `,` | `,` / `.` |
| compteur de cycle | `cycle_no` | `N_cycle` | `CycleNo` |
| `part_id` | `serial` | `N_serie` | `PartSN` |
| `tool_id` | `tool` | `Plaquette` | `ToolID` |
| `program_id` | `program` | `Programme` | `Prog` |
| `material_lot` | `lot` | `Lot_matiere` | `Lot` |
| `material_hrc_cert` | `hrc_cert` | `Durete_cert_HRC` | `HRC` |
| `start_ts`, `end_ts` | `start_local`, `end_local` : `2026-10-19 06:00:12.345`, heure locale **sans fuseau** | `Debut`, `Fin` : `19/10/2026 06:00:12,345`, heure locale **sans fuseau** | `StartTime`, `EndTime` : `2026-10-19T06:00:12.345+02:00` |
| `setpoint_offset_um` | `offset_um` (µm) | `Correcteur_um` (µm) | `Offset_mm` (**mm**, 4 décimales) |
| `spindle_speed_rpm` | `speed_rpm` | `Vitesse_tr_min` | `RPM` |
| `feed_mm_rev` | `feed_mm_rev` | `Avance_mm_tr` | `Feed` |
| `cycle_time_s` | `cycle_s` (s) | `Duree_s` (s) | `Duration_ms` (**ms**, entier) |
| `coolant_temp_c` | `coolant_c` | `T_liquide_C` | `CoolantTemp` |
| `ambient_temp_c` | `ambient_c` | `T_ambiante_C` | **absent** : pas de capteur, `null` dans `reference` |

Le dialecte suit le rang de la machine dans le scénario (cyclique au-delà de trois). L'heure locale sans fuseau se convertit avec le fuseau du scénario (`Europe/Paris`) ; elle n'est jamais ambiguë puisque la ligne ne produit pas entre 02:00 et 03:00. `signal_status` n'est pas exporté : il se déduit des fichiers de signaux (cycle absent = `missing`, voie figée ou saturée = `degraded`).

### CSV de la machine de contrôle

`raw/station/G1_measurements.csv`, séparateur `,`, indexé par numéro de série (pas de `cycle_id` : la jointure se fait par `part_id`). Colonnes : `serial, measure_time_utc` (`2026-10-19T04:28:02.234Z`, instant de **disponibilité** = `measured_ts`), `meas_no` (`measurement_id`), `station, bore_dev_um, roundness_um, ra_um` (vide si non mesuré), `status` (`OK` → `ok`, `REJ` → `rejected`).

### Événements MES

`raw/mes/events.jsonl`, un objet JSON par ligne : `id` (`event_id`), `machine`, `utc` (ISO 8601 en `Z`), `type` (`TOOL_CHANGE`, `OFFSET_CORR`, `WARMUP`, `STOP`, `RESTART`, `ALARM` → `tool_change`, `offset_correction`, `warmup_start`, `stop`, `restart`, `alarm`), `tool` (ou `null`), `value` (Δ offset en µm ou `null`), `origin` (`source`).

### Signaux

Un fichier `.npz` (lisible par `numpy.load` sans pickle) par machine et par jour de production local. Entrées :

- `header` : chaîne JSON avec `format` (`forge-sim-acquisition`), `format_version` (1), `machine`, `local_date`, `timezone`, `window`, et pour chaque voie (`spindle_power`, `vibration`) : `unit`, `scale_per_count`, `sample_rate_hz`, `full_scale_counts` ;
- `cycle_no` : compteurs des cycles présents (un cycle en coupure d'acquisition est absent) ;
- `<voie>_counts` (int16, concaténés) et `<voie>_offsets` (int64, `n + 1` bornes) : les échantillons du cycle `i` sont `counts[offsets[i]:offsets[i+1]]`.

Valeur physique = `counts × scale_per_count` dans l'unité `unit`. La puissance de `M3` est déclarée en **kW** (contrat : W). Une saturation à ±`full_scale_counts` signale un pic capteur. Les fichiers zip ont des dates fixes : mêmes données, mêmes octets.

### Défauts injectés et comptés

Tirés d'un générateur séparé et listés dans `manifest.json` (`raw_defects`) :

- CSV machine : lignes dupliquées à l'identique (`duplicated_rows`), lignes tronquées en cours d'écriture, donc avec moins de champs (`truncated_cycle_ids`), trous d'enregistrement de 5 à 20 cycles consécutifs, un par tranche de cinq jours ouvrés et au moins un (`hole_cycle_ids`) ;
- contrôle : lignes dupliquées ; MES : lignes dupliquées.

Un cycle tronqué ou dans un trou existe dans `reference/` mais ne peut pas être reconstruit depuis le CSV machine : C04 compare sa reconstruction à `reference/` privé de ces identifiants.

## Manifeste

`manifest.json` : source, scénario, graine, version du simulateur, commit, empreinte SHA-256 de la configuration et configuration complète, calendrier (premiers et derniers cycles, jours ouvrés), bornes des partitions en jours et en UTC (minuit local), fautes injectées avec leur date de début en UTC, comptes (cycles, signaux, mesures, événements par type), cycles affectés par type de défaut et statuts des signaux, qualité (taux de non-conformité global, par machine et par partition, libellé « évaluation sur vérité simulée », fraction mesurée), empreintes des tables (`forge.contracts.fingerprint`), SHA-256 de chaque fichier brut, défauts bruts, tailles et temps de génération.

Le taux de non-conformité résulte de la physique et de la configuration ; il n'est pas ajusté pour favoriser un modèle.

## Figures

`uv run python scripts/plot_simulator.py data/sim/demo docs/evidence/C03` produit :

- `sim_vb_per_part.png` : VB par pièce sur `M1`, changements de plaquette, critère 0,3 mm ;
- `sim_bore_over_time.png` : écart de cote vrai, pièces mesurées, mesures rejetées, changements d'outil et corrections ;
- `sim_chatter_spectrum.png` : spectre d'un cycle avec broutage comparé à un cycle normal ;
- `sim_thermal_shift_start.png` : dilatation en début d'équipe, refroidissement pendant les pauses, température du liquide.

## Ce qui est grossier

- Usure : une seule loi empirique pour toutes les plaquettes, sans cratère ni usure en entaille ; pas de lien explicite avec la vitesse de coupe (Taylor complet).
- Thermique : un seul état du premier ordre par machine, sans gradient ni effet de l'ambiance ; pas de dérive lente sur plusieurs jours.
- Broutage : sinusoïde à fréquence fixe déclenchée par un seuil ; aucune dynamique de stabilité (lobes de stabilité) ni dépendance à la vitesse.
- Signaux : fenêtre courte sur la passe de finition ; spectre vibratoire blanc en dehors des composantes modélisées.
- Contrôle : pas de file d'attente à la machine de contrôle, pas de dérive de jauge.
- Matière : lots par machine, dureté homogène dans le lot.
- Opérateur : règles fixes, sans erreur humaine ni décision contextuelle.

## Ce que de vraies données apporteraient

Des historiques réels de cycles et de contrôle remplaceraient les lois ci-dessus par des distributions observées : vitesses d'usure par nuance de plaquette et par matière, constantes thermiques par machine, fréquence et signature réelles du broutage, taux de défauts capteurs, délais et répétabilité de la jauge, et surtout la vraie pratique opérateur. Les pipelines (C04 à C21) sont conçus pour consommer ces données à la place des sorties `raw/` simulées, sans changer de contrats.
