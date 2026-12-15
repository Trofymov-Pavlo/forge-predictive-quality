# API Forge · qualité prédictive SIM

Généré par `uv run python -m forge.serving.doc` depuis OpenAPI.

Service local sans authentification. Démarrer un seul processus avec `uv run uvicorn forge.serving.api:app --host 127.0.0.1 --port 8000`.
Chaque démarrage crée une session en mémoire et charge le paquet actif. Le journal SQLite en ajout seul se trouve dans `artifacts/audit.sqlite`.

Envoyer les messages par machine dans l’ordre UTC. À instant égal, envoyer les mesures, puis le cycle terminé, puis les événements. Une mesure doit référencer un cycle et une pièce de la session. Une décision accepte un seul acquittement.

Les voies utilisent les fréquences du scénario actif. Une voie absente ou nulle entraîne le statut `missing` et un contrôle. Les variables indisponibles valent `null`. La réponse contient les estimations dans `decision.inputs` et les actions et motifs dans `decision.actions` et `decision.reasons`. La latence interne exclut le journal et le transport.

Le rejeu envoie les en-têtes `X-Forge-Run` (UUID) et `X-Forge-Sequence` (entier à partir de zéro). Une répétition identique retrouve la réponse enregistrée. Un contenu différent pour le même numéro ou une rupture de séquence donne 409. Après redémarrage, utiliser le même paquet et le même fichier SQLite.

Pour une décision, GET sur la route d’acquittement renvoie `accepted: null` pendant l’attente, puis la réponse booléenne et le nom de l’opérateur.

| Route | Entrée | Réponse | Codes |
|---|---|---|---|
| `GET /health` | — | objet | 200, 503 |
| `GET /v1/model` | — | objet | 200, 503 |
| `GET /v1/machines/{machine_id}/state` | — | objet | 200, 503, 422 |
| `POST /v1/events` | Event | objet | 200, 503, 409, 422 |
| `POST /v1/measurements` | Measurement | objet | 200, 503, 409, 422 |
| `POST /v1/cycles` | Cycle | Prediction | 200, 503, 409, 422 |
| `POST /v1/decisions/{decision_id}/ack` | Acknowledgement | objet | 200, 503, 409, 404, 422 |
| `GET /v1/decisions/{decision_id}/ack` | — | objet | 200, 503, 404, 422 |

Une requête invalide reçoit 422, un conflit d’ordre ou un doublon 409, une décision inconnue 404 et un modèle indisponible 503.

## Acknowledgement

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `accepted` | boolean | oui |  |
| `operator` | string | oui | maxLength 128, minLength 1 |

## Cycle

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `cycle_id` | string | oui | maxLength 128, minLength 1 |
| `machine_id` | string | oui | maxLength 128, minLength 1 |
| `part_id` | string | oui | maxLength 128, minLength 1 |
| `program_id` | string | oui | maxLength 128, minLength 1 |
| `tool_id` | string | oui | maxLength 128, minLength 1 |
| `material_lot` | string | oui | maxLength 128, minLength 1 |
| `material_hrc_cert` | number | oui | maximum 75.0, minimum 20.0 |
| `start_ts` | date-time | oui |  |
| `end_ts` | date-time | oui |  |
| `setpoint_offset_um` | number | oui | maximum 500.0, minimum -500.0 |
| `spindle_speed_rpm` | number | oui | maximum 100000.0, minimum 0.0 |
| `feed_mm_rev` | number | oui | maximum 100.0, minimum 0.0 |
| `cycle_time_s` | number | oui | maximum 86400.0, exclusiveMinimum 0.0 |
| `coolant_temp_c` | number ou null | oui | maximum 100.0, minimum -20.0 |
| `ambient_temp_c` | number ou null | oui | maximum 60.0, minimum -20.0 |
| `signal_status` | ok, missing, degraded | oui |  |
| `signals` | Signals ou null | oui |  |

## DecisionRecord

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `cycle_id` | string | oui |  |
| `machine_id` | string | oui |  |
| `part_id` | string | oui |  |
| `decided_at` | date-time | oui |  |
| `inputs` | object | oui |  |
| `actions` | liste de string | oui |  |
| `offset_delta_um` | number ou null | oui |  |
| `stop_minutes` | number ou null | oui |  |
| `reasons` | liste de string | oui |  |
| `model_version` | string | oui |  |

## Event

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `event_id` | string | oui | maxLength 128, minLength 1 |
| `machine_id` | string | oui | maxLength 128, minLength 1 |
| `ts` | date-time | oui |  |
| `event_type` | tool_change, offset_correction, warmup_start, stop, restart, alarm | oui |  |
| `tool_id` | string ou null | oui | maxLength 128, minLength 1 |
| `value` | number ou null | oui |  |
| `source` | operator, automatic, policy | oui |  |

## Measurement

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `measurement_id` | string | oui | maxLength 128, minLength 1 |
| `cycle_id` | string | oui | maxLength 128, minLength 1 |
| `part_id` | string | oui | maxLength 128, minLength 1 |
| `station_id` | string | oui | maxLength 128, minLength 1 |
| `measured_ts` | date-time | oui |  |
| `bore_dev_um` | number | oui | maximum 1000.0, minimum -1000.0 |
| `roundness_um` | number ou null | oui | maximum 1000.0, minimum 0.0 |
| `ra_um` | number ou null | oui | maximum 100.0, minimum 0.0 |
| `gauge_status` | ok, rejected | oui |  |

## Prediction

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `decision_id` | string | oui |  |
| `bundle_id` | string | oui |  |
| `decision` | DecisionRecord | oui |  |
| `features` | object | oui |  |
| `latency_ms` | number | oui |  |

## Signals

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| `spindle_power_w` | liste de number ou null | non | maxItems 4096, minItems 4 |
| `vib_accel_g` | liste de number ou null | non | maxItems 4096, minItems 4 |
