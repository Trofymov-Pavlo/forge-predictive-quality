## table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| modèle | MAE mesurées (µm) | MAE vérité (µm) | IC 95 % MAE | PR-AUC vérité | IC 95 % PR-AUC | rappel au seuil (vérité) | taux d'alerte (vérité) | Δ MAE vs wear_trend (µm) | IC 95 % Δ |
|---|---|---|---|---|---|---|---|---|---|
| mean | 1.968 | 1.827 | [1.72 ; 1.94] | 0.0536 | [0.037 ; 0.074] | 0 | 0 | 0.2374 | [0.12 ; 0.36] |
| persistence | 2.469 | 2.378 | [2.21 ; 2.55] | 0.05914 | [0.039 ; 0.091] | 0 | 0.005813 | 0.7879 | [0.63 ; 0.96] |
| wear_trend | 1.71 | 1.59 | [1.50 ; 1.70] | 0.09734 | [0.056 ; 0.166] | 0.05116 | 0.009844 | — | — |
| ridge | 2.893 | 2.748 | [1.70 ; 3.87] | 0.06829 | [0.045 ; 0.112] | 0.203 | 0.2116 | 1.158 | [0.19 ; 2.20] |
| hgb | 1.383 | 1.278 | [1.18 ; 1.38] | 0.1632 | [0.096 ; 0.271] | 0.0462 | 0.005625 | -0.312 | [-0.41 ; -0.22] |
| tabular (retenu) | 1.383 | 1.278 | [1.18 ; 1.38] | 0.8761 | [0.792 ; 0.936] | 0.764 | 0.05035 | -0.312 | [-0.41 ; -0.22] |
| classifieur HGB seul | — | — | — | 0.8761 | [0.792 ; 0.936] | 0.764 | 0.05035 | — | — |

## ablation_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| variables | colonnes | régresseur retenu | MAE validation (µm) | MAE mesurées (µm) | MAE vérité (µm) | IC 95 % MAE | Δ MAE vs contexte + mesures (µm) | IC 95 % Δ MAE | PR-AUC vérité | Δ PR-AUC vs contexte + mesures | IC 95 % Δ PR-AUC |
|---|---|---|---|---|---|---|---|---|---|---|---|
| signal seul | 20 | hgb | 1.801 | 1.741 | 1.598 | [1.50 ; 1.69] | 0.2971 | [0.20 ; 0.40] | 0.8408 | 0.6726 | [0.497 ; 0.778] |
| contexte seul | 18 | hgb | 1.434 | 1.561 | 1.453 | [1.36 ; 1.54] | 0.1524 | [0.11 ; 0.20] | 0.197 | 0.02877 | [-0.000 ; 0.065] |
| contexte + mesures retardées | 26 | hgb | 1.329 | 1.415 | 1.301 | [1.21 ; 1.40] | — | — | 0.1682 | — | — |
| signal + contexte + mesures retardées | 46 | hgb | 1.321 | 1.383 | 1.278 | [1.18 ; 1.38] | -0.02275 | [-0.07 ; 0.03] | 0.8761 | 0.7079 | [0.565 ; 0.797] |

## optimism_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| modèle | MAE split temporel (µm) | MAE split aléatoire (µm) | optimisme (µm) |
|---|---|---|---|
| ridge | 1.361 | 1.295 | 0.06628 |
| hgb | 1.295 | 1.209 | 0.08662 |

## errors_cause_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| défaut réel | non conformes | signalés | rappel |
|---|---|---|---|
| hors tolérance de cote | 118 | 33 | 0.2797 |
| circularité ou Ra seulement | 488 | 430 | 0.8811 |

## errors_machine_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|
| M1 | 3637 | 1.177 | 0.2019 |
| M2 | 3654 | 1.223 | 0.4984 |
| M3 | 3375 | 1.445 | -0.5957 |

## errors_wear_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|
| VB ≤ 0,1 mm | 3096 | 1.672 | 0.08647 |
| 0,1 < VB ≤ 0,2 mm | 3963 | 1.09 | 0.01848 |
| VB > 0,2 mm | 3607 | 1.145 | 0.05662 |

## errors_insert_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|
| 1 à 25 pièces | 804 | 2.249 | 0.06158 |
| 26 à 150 pièces | 4093 | 1.316 | 0.1154 |
| plus de 150 pièces | 5769 | 1.115 | 0.004023 |

## errors_drift_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| dérive | machine | groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|---|---|
| hardness_shift | M2 | après | 5445 | 1.205 | 0.3246 |
| accelerated_wear | M1 | avant | 1826 | 1.239 | 0.3209 |
| accelerated_wear | M1 | après | 3637 | 1.177 | 0.2019 |
| thermal_drift | M3 | avant | 2532 | 1.02 | 0.1431 |
| thermal_drift | M3 | après | 2531 | 1.57 | -0.9738 |
| sensor_frozen | M1 | avant | 913 | 1.099 | 0.5288 |
| sensor_frozen | M1 | après | 4550 | 1.218 | 0.1841 |

## importance_table

Source : **SIM** · données `d6fdde43de1a` · graine 0 · commit `4bd0255f5000`

| variable | hausse de MAE (µm) | écart-type (µm) |
|---|---|---|
| setpoint_offset_um | 0.3204 | 0.02851 |
| last_offset_correction_um | 0.1144 | 0.009141 |
| minutes_since_tool_change | 0.06301 | 0.01193 |
| meas_ewma_um | 0.06212 | 0.007855 |
| minutes_since_offset_correction | 0.05103 | 0.008368 |
| last_meas_bore_um_1 | 0.03607 | 0.00721 |
| minutes_since_start | 0.03136 | 0.00589 |
| offset_change_since_last_meas_um | 0.03092 | 0.004853 |
| last_meas_same_insert | 0.02999 | 0.005498 |
| last_meas_age_min | 0.01632 | 0.005018 |
| parts_since_tool_change | 0.01272 | 0.004673 |
| minutes_since_warmup | 0.01155 | 0.003625 |

