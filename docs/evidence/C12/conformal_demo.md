## table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `e4887889da17`

| méthode | pièces mesurées | couverture mesurées | IC 95 % couverture | couverture vérité | largeur moyenne (µm) | intervalles infinis |
|---|---|---|---|---|---|---|
| split | 532 | 0.9474 | [0.914 ; 0.976] | 0.974 | 6.925 | 0 |
| mondrian | 532 | 0.9323 | [0.890 ; 0.970] | 0.9612 | 7.504 | 0 |
| cqr | 532 | 0.9135 | [0.886 ; 0.939] | 0.9453 | 6.142 | 0 |
| aci (γ=0.01) | 532 | 0.9323 | [0.896 ; 0.962] | 0.9586 | 6.346 | 0 |

## drift_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `e4887889da17`

| méthode | groupe | pièces mesurées | couverture mesurées | IC 95 % couverture | couverture vérité | largeur moyenne (µm) |
|---|---|---|---|---|---|---|
| split | avant dérive | 532 | 0.9474 | [0.914 ; 0.976] | 0.974 | 6.925 |
| mondrian | avant dérive | 532 | 0.9323 | [0.890 ; 0.970] | 0.9612 | 7.504 |
| cqr | avant dérive | 532 | 0.9135 | [0.886 ; 0.939] | 0.9453 | 6.142 |
| aci (γ=0.01) | avant dérive | 532 | 0.9323 | [0.896 ; 0.962] | 0.9586 | 6.346 |

## machine_drift_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `e4887889da17`

| méthode | machine | groupe | pièces mesurées | couverture mesurées | IC 95 % couverture | largeur moyenne (µm) |
|---|---|---|---|---|---|---|
| split | M1 | avant dérive | 183 | 0.9344 | [0.875 ; 0.983] | 6.925 |
| split | M2 | avant dérive | 181 | 0.9779 | [0.951 ; 1.000] | 6.925 |
| split | M3 | avant dérive | 168 | 0.9286 | [0.850 ; 0.976] | 6.925 |
| mondrian | M1 | avant dérive | 183 | 0.8962 | [0.837 ; 0.945] | 6.182 |
| mondrian | M2 | avant dérive | 181 | 0.9945 | [0.983 ; 1.000] | 9.894 |
| mondrian | M3 | avant dérive | 168 | 0.9048 | [0.810 ; 0.953] | 6.349 |
| cqr | M1 | avant dérive | 183 | 0.9399 | [0.934 ; 0.951] | 6.18 |
| cqr | M2 | avant dérive | 181 | 0.9337 | [0.911 ; 0.978] | 6.11 |
| cqr | M3 | avant dérive | 168 | 0.8631 | [0.828 ; 0.893] | 6.137 |
| aci (γ=0.01) | M1 | avant dérive | 183 | 0.918 | [0.858 ; 0.956] | 6.569 |
| aci (γ=0.01) | M2 | avant dérive | 181 | 0.9669 | [0.945 ; 0.989] | 6.017 |
| aci (γ=0.01) | M3 | avant dérive | 168 | 0.9107 | [0.827 ; 0.953] | 6.462 |

## machine_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `e4887889da17`

| méthode | machine | pièces mesurées | couverture mesurées | IC 95 % couverture | largeur moyenne (µm) |
|---|---|---|---|---|---|
| split | M1 | 183 | 0.9344 | [0.875 ; 0.983] | 6.925 |
| split | M2 | 181 | 0.9779 | [0.951 ; 1.000] | 6.925 |
| split | M3 | 168 | 0.9286 | [0.850 ; 0.976] | 6.925 |
| mondrian | M1 | 183 | 0.8962 | [0.837 ; 0.945] | 6.182 |
| mondrian | M2 | 181 | 0.9945 | [0.983 ; 1.000] | 9.894 |
| mondrian | M3 | 168 | 0.9048 | [0.810 ; 0.953] | 6.349 |
| cqr | M1 | 183 | 0.9399 | [0.934 ; 0.951] | 6.18 |
| cqr | M2 | 181 | 0.9337 | [0.911 ; 0.978] | 6.11 |
| cqr | M3 | 168 | 0.8631 | [0.828 ; 0.893] | 6.137 |
| aci (γ=0.01) | M1 | 183 | 0.918 | [0.858 ; 0.956] | 6.569 |
| aci (γ=0.01) | M2 | 181 | 0.9669 | [0.945 ; 0.989] | 6.017 |
| aci (γ=0.01) | M3 | 168 | 0.9107 | [0.827 ; 0.953] | 6.462 |

## states_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `e4887889da17`

| méthode | état | pièces | part des pièces | hors tolérance de cote (vérité) |
|---|---|---|---|---|
| split | conforme_sur | 5219 | 0.9772 | 0.003832 |
| split | incertain | 122 | 0.02284 | 0.1803 |
| split | non_conforme_probable | 0 | 0 | — |
| mondrian | conforme_sur | 5176 | 0.9691 | 0.00483 |
| mondrian | incertain | 165 | 0.03089 | 0.103 |
| mondrian | non_conforme_probable | 0 | 0 | — |
| cqr | conforme_sur | 5269 | 0.9865 | 0.006073 |
| cqr | incertain | 72 | 0.01348 | 0.1389 |
| cqr | non_conforme_probable | 0 | 0 | — |
| aci (γ=0.01) | conforme_sur | 5240 | 0.9811 | 0.004771 |
| aci (γ=0.01) | incertain | 101 | 0.01891 | 0.1683 |
| aci (γ=0.01) | non_conforme_probable | 0 | 0 | — |

## gamma_table

Source : **SIM** · données `37945a2a7e27` · graine 0 · commit `e4887889da17`

| γ | rôle | groupe | couverture mesurées | largeur moyenne (µm) | intervalles infinis |
|---|---|---|---|---|---|
| 0.01 | a priori (résultat) | tout le test | 0.9323 | 6.346 | 0 |
| 0.005 | sensibilité | tout le test | 0.9417 | 6.604 | 0 |
| 0.02 | sensibilité | tout le test | 0.9173 | 6.01 | 0 |
| 0.05 | sensibilité | tout le test | 0.9098 | 5.753 | 0 |

