# Contrat des données curated

<!-- Généré par `uv run forge contracts doc` depuis src/forge/contracts/schema.py. Ne pas modifier à la main. -->

Version du schéma : 1. Horodatages `timestamp[us, UTC]` : un horodatage sans fuseau ou dans un autre fuseau est refusé. Colonnes inconnues refusées. NaN interdit hors colonnes nullables.

## cycles

Un cycle d'usinage = une pièce. `end_ts` est l'instant de décision.

Clé : `cycle_id`.
Uniques : `part_id`.
Contrainte : `start_ts ≤ end_ts`.

| Colonne | Type Arrow | Unité | Nullable | Domaine | Description |
|---|---|---|---|---|---|
| cycle_id | `string` |  | non |  | Identifiant `"{machine_id}-{seq:07d}"` |
| part_id | `string` |  | non |  | Numéro de série de la pièce |
| machine_id | `string` |  | non |  | Machine de production |
| tool_id | `string` |  | non |  | Plaquette active |
| program_id | `string` |  | non |  | Référence pièce / programme |
| material_lot | `string` |  | non |  | Lot matière |
| material_hrc_cert | `double` | HRC | non | [20, 75] | Dureté du certificat matière, connue avant usinage |
| start_ts | `timestamp[us, tz=UTC]` | UTC | non |  | Début du cycle |
| end_ts | `timestamp[us, tz=UTC]` | UTC | non |  | Fin du cycle, instant de décision |
| setpoint_offset_um | `double` | µm | non | [-500, 500] | Compensation active pendant le cycle |
| spindle_speed_rpm | `double` | tr/min | non | [0, +∞] | Consigne de vitesse broche |
| feed_mm_rev | `double` | mm/tr | non | [0, +∞] | Consigne d'avance |
| cycle_time_s | `double` | s | non | [0, +∞] | Durée mesurée du cycle |
| coolant_temp_c | `double` | °C | oui | [-20, 100] | Température du liquide de coupe ; absente si capteur absent |
| ambient_temp_c | `double` | °C | oui | [-20, 60] | Température ambiante ; absente si capteur absent |
| signal_status | `string` |  | non | `ok`, `missing`, `degraded` | État des signaux du cycle |

## signals

Signaux bruts d'un cycle, une ligne par voie (partitionné par machine et date).

Clé : `cycle_id, channel`.

| Colonne | Type Arrow | Unité | Nullable | Domaine | Description |
|---|---|---|---|---|---|
| cycle_id | `string` |  | non |  | Clé vers `cycles` |
| channel | `string` |  | non | `spindle_power_w`, `vib_accel_g` | Voie : puissance broche (250 Hz) ou accélération (1 kHz) en SIM |
| sample_rate_hz | `double` | Hz | non | [0, +∞] | Fréquence d'échantillonnage |
| values | `list<item: float>` | unité de la voie | non |  | Échantillons du cycle, finis, au moins un |

## measurements

Résultats de la machine de contrôle ; seule une pièce sur N est mesurée.

Clé : `measurement_id`.

| Colonne | Type Arrow | Unité | Nullable | Domaine | Description |
|---|---|---|---|---|---|
| measurement_id | `string` |  | non |  | Identifiant de mesure |
| part_id | `string` |  | non |  | Pièce mesurée |
| cycle_id | `string` |  | non |  | Cycle qui a produit la pièce |
| station_id | `string` |  | non |  | Machine de contrôle |
| measured_ts | `timestamp[us, tz=UTC]` | UTC | non |  | Instant où le résultat devient disponible |
| bore_dev_um | `double` | µm | non | [-1000, 1000] | Cote mesurée − nominale |
| roundness_um | `double` | µm | oui | [0, 1000] | Circularité |
| ra_um | `double` | µm | oui | [0, 100] | Rugosité Ra |
| gauge_status | `string` |  | non | `ok`, `rejected` | Validité de la mesure |

## events

Événements machine et opérateur.

Clé : `event_id`.

| Colonne | Type Arrow | Unité | Nullable | Domaine | Description |
|---|---|---|---|---|---|
| event_id | `string` |  | non |  | Identifiant d'événement |
| machine_id | `string` |  | non |  | Machine concernée |
| ts | `timestamp[us, tz=UTC]` | UTC | non |  | Instant de l'événement |
| event_type | `string` |  | non | `tool_change`, `offset_correction`, `warmup_start`, `stop`, `restart`, `alarm` | Type d'événement |
| tool_id | `string` |  | oui |  | Plaquette concernée |
| value | `double` |  | oui |  | Valeur associée, ex. Δ offset en µm |
| source | `string` |  | non | `operator`, `automatic`, `policy` | Origine de l'événement |

## truth

Vérité cachée du simulateur : évaluation et analyse d'erreurs uniquement, jamais en entrée d'un modèle ou du service.

Clé : `cycle_id`.
SIM seulement. Ses colonnes de valeur n'apparaissent dans aucune autre table.

| Colonne | Type Arrow | Unité | Nullable | Domaine | Description |
|---|---|---|---|---|---|
| cycle_id | `string` |  | non |  | Clé vers `cycles` |
| vb_mm | `double` | mm | non | [0, 5] | Usure en dépouille VB |
| thermal_um | `double` | µm | non |  | Contribution thermique à la cote |
| insert_offset_um | `double` | µm | non |  | Décalage de position de plaquette |
| true_bore_dev_um | `double` | µm | non | [-1000, 1000] | Écart de cote réel, sans bruit de jauge |
| true_roundness_um | `double` | µm | non | [0, +∞] | Circularité réelle |
| true_ra_um | `double` | µm | non | [0, +∞] | Rugosité Ra réelle |
| fault | `string` |  | non |  | Défaut actif pendant le cycle, `none` sinon |
| conforming | `bool` |  | non |  | Pièce conforme aux trois critères qualité |
