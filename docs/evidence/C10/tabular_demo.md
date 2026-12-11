## table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| modèle | MAE mesurées (µm) | MAE vérité (µm) | IC 95 % MAE | PR-AUC vérité | IC 95 % PR-AUC | rappel au seuil (vérité) | taux d'alerte (vérité) | Δ MAE vs wear_trend (µm) | IC 95 % Δ |
|---|---|---|---|---|---|---|---|---|---|
| mean | 1.949 | 1.82 | [1.64 ; 2.00] | 0.02891 | [0.011 ; 0.051] | 0 | 0 | 0.4141 | [0.22 ; 0.62] |
| persistence | 2.407 | 2.237 | [1.97 ; 2.52] | 0.05024 | [0.021 ; 0.090] | 0 | 0 | 0.8311 | [0.60 ; 1.09] |
| wear_trend | 1.595 | 1.406 | [1.32 ; 1.50] | 0.1647 | [0.033 ; 0.537] | 0 | 0 | — | — |
| ridge | 1.348 | 1.222 | [1.09 ; 1.36] | 0.1109 | [0.053 ; 0.278] | 0 | 0 | -0.184 | [-0.33 ; -0.03] |
| hgb | 1.366 | 1.212 | [1.10 ; 1.36] | 0.09784 | [0.052 ; 0.213] | 0 | 0 | -0.1944 | [-0.29 ; -0.07] |
| tabular (retenu) | 1.348 | 1.222 | [1.09 ; 1.36] | 0.7588 | [0.456 ; 0.903] | 0.4172 | 0.01329 | -0.184 | [-0.33 ; -0.03] |
| classifieur HGB seul | — | — | — | 0.7588 | [0.456 ; 0.903] | 0.4172 | 0.01329 | — | — |

## ablation_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| variables | colonnes | régresseur retenu | MAE validation (µm) | MAE mesurées (µm) | MAE vérité (µm) | IC 95 % MAE | Δ MAE vs contexte + mesures (µm) | IC 95 % Δ MAE | PR-AUC vérité | Δ PR-AUC vs contexte + mesures | IC 95 % Δ PR-AUC |
|---|---|---|---|---|---|---|---|---|---|---|---|
| signal seul | 20 | hgb | 1.619 | 1.701 | 1.554 | [1.44 ; 1.68] | 0.3139 | [0.12 ; 0.50] | 0.7258 | 0.59 | [0.230 ; 0.776] |
| contexte seul | 18 | hgb | 1.206 | 1.448 | 1.334 | [1.23 ; 1.45] | 0.0943 | [-0.02 ; 0.20] | 0.06804 | -0.06781 | [-0.188 ; 0.011] |
| contexte + mesures retardées | 26 | ridge | 1.106 | 1.36 | 1.24 | [1.10 ; 1.40] | — | — | 0.1359 | — | — |
| signal + contexte + mesures retardées | 46 | ridge | 1.127 | 1.348 | 1.222 | [1.09 ; 1.36] | -0.01731 | [-0.06 ; 0.01] | 0.7588 | 0.623 | [0.307 ; 0.802] |

## optimism_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| modèle | MAE split temporel (µm) | MAE split aléatoire (µm) | optimisme (µm) |
|---|---|---|---|
| ridge | 1.435 | 1.303 | 0.132 |
| hgb | 1.356 | 1.232 | 0.1239 |

## errors_cause_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| défaut réel | non conformes | signalés | rappel |
|---|---|---|---|
| hors tolérance de cote | 42 | 0 | 0 |
| circularité ou Ra seulement | 121 | 68 | 0.562 |

## errors_machine_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|
| M1 | 1828 | 1.369 | 1.016 |
| M2 | 1826 | 1.009 | -0.1996 |
| M3 | 1687 | 1.294 | -0.1029 |

## errors_wear_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|
| VB ≤ 0,1 mm | 1570 | 1.355 | 0.07729 |
| 0,1 < VB ≤ 0,2 mm | 2021 | 1.197 | 0.2301 |
| VB > 0,2 mm | 1750 | 1.133 | 0.4185 |

## errors_insert_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| groupe | pièces | MAE (µm) | biais (µm) |
|---|---|---|---|
| 1 à 25 pièces | 375 | 1.966 | -0.3134 |
| 26 à 150 pièces | 1917 | 1.151 | 0.2627 |
| plus de 150 pièces | 3049 | 1.176 | 0.3059 |

## importance_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `4bd0255f5000`

| variable | hausse de MAE (µm) | écart-type (µm) |
|---|---|---|
| power_peak_w | 0.2854 | 0.05694 |
| parts_since_tool_change | 0.2417 | 0.02505 |
| offset_change_since_last_meas_um | 0.2039 | 0.02216 |
| last_meas_same_insert | 0.1788 | 0.01695 |
| last_offset_correction_um | 0.09555 | 0.0294 |
| setpoint_offset_um | 0.09371 | 0.02023 |
| last_meas_bore_um_1 | 0.08547 | 0.01094 |
| material_hrc_cert | 0.08374 | 0.0182 |
| last_meas_age_min | 0.05985 | 0.01851 |
| meas_ewma_um | 0.05479 | 0.01132 |
| power_rms_w | 0.0425 | 0.01212 |
| power_energy_kj | 0.04121 | 0.01196 |

