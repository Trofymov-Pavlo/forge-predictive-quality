Source : **SIM** · données `0d659de14204` · graine 2001 · commit `84f227a0177f`

| politique | coût /1000 pièces | IC 95 % | coût total | pièces | NC produites /1000 | NC livrées /1000 | rebuts /1000 | contrôles ajoutés /1000 | plaquettes | corrections | arrêts | arrêt (min) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P0 pratique actuelle | 12553 | [11640 ; 13617] | 302134 | 24069 | 26.81 | 24.72 | 2.3 | 0 | 69 | 148.2 | 0 | 0 |
| P0 réglée | 5433 | [4801 ; 6089] | 129901 | 23909 | 10.89 | 10.39 | 0.65 | 0 | 158.4 | 138.8 | 0 | 0 |
| P0 + contrôle 100 % | 7825 | [7556 ; 8097] | 188337 | 24068 | 20.76 | 5.04 | 17.39 | 900 | 69.7 | 296.6 | 0 | 0 |
| P0 réglée + contrôle 100 % | 6957 | [6574 ; 7355] | 166322 | 23908 | 8.2 | 4.04 | 5.24 | 900.1 | 158.8 | 311.4 | 0 | 0 |
| P1 SPC (EWMA) | 11361 | [10418 ; 12409] | 273454 | 24069 | 24.16 | 22.37 | 2.05 | 0 | 69.3 | 85.8 | 0 | 0 |
| P2 Forge | 1363 | [1218 ; 1501] | 32759 | 24040 | 5.24 | 1.68 | 4.11 | 46.3 | 75.9 | 292.4 | 1.4 | 20 |

## paired_table

Source : **SIM** · données `0d659de14204` · graine 2001 · commit `84f227a0177f`

| comparaison | Δ coût /1000 pièces | IC 95 % | graines où Forge coûte moins |
|---|---|---|---|
| P2 Forge − P0 pratique actuelle | -11190 | [-12215 ; -10322] | 20/20 |
| P2 Forge − P0 réglée | -4070 | [-4713 ; -3450] | 20/20 |
| P2 Forge − P0 + contrôle 100 % | -6462 | [-6770 ; -6142] | 20/20 |
| P2 Forge − P0 réglée + contrôle 100 % | -5594 | [-5991 ; -5233] | 20/20 |
| P2 Forge − P1 SPC (EWMA) | -9999 | [-10960 ; -9112] | 20/20 |

## breakeven_table

Source : **SIM** · données `0d659de14204` · graine 2001 · commit `84f227a0177f`

| coût modifié | facteurs essayés | Forge n'est plus le moins cher pour |
|---|---|---|
| escaped_nonconforming | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P1 SPC (EWMA)), ×0.02 (P0 réglée), ×0.05 (P0 réglée) |
| scrap | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | aucun facteur essayé |
| inspection | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | aucun facteur essayé |
| tool_change | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | aucun facteur essayé |
| stop_per_min | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | aucun facteur essayé |
| offset_correction | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | aucun facteur essayé |

## sensitivity_table

Source : **SIM** · données `0d659de14204` · graine 2001 · commit `84f227a0177f`

| coût modifié | facteur | coût unitaire | Forge /1000 | meilleure référence | référence /1000 | Δ Forge − référence | Forge meilleur |
|---|---|---|---|---|---|---|---|
| escaped_nonconforming | 0 | 0 | 523 | P1 SPC (EWMA) | 176 | 348 | non |
| escaped_nonconforming | 0.02 | 10 | 540 | P0 réglée | 340 | 200 | non |
| escaped_nonconforming | 0.05 | 25 | 565 | P0 réglée | 496 | 69 | non |
| escaped_nonconforming | 0.1 | 50 | 607 | P0 réglée | 756 | -149 | oui |
| escaped_nonconforming | 0.2 | 100 | 691 | P0 réglée | 1276 | -584 | oui |
| escaped_nonconforming | 0.5 | 250 | 943 | P0 réglée | 2835 | -1892 | oui |
| escaped_nonconforming | 1 | 500 | 1363 | P0 réglée | 5433 | -4070 | oui |
| escaped_nonconforming | 2 | 1000 | 2202 | P0 réglée + contrôle 100 % | 8978 | -6776 | oui |
| escaped_nonconforming | 5 | 2500 | 4720 | P0 réglée + contrôle 100 % | 15042 | -10322 | oui |
| escaped_nonconforming | 10 | 5000 | 8916 | P0 réglée + contrôle 100 % | 25148 | -16232 | oui |
| scrap | 0 | 0 | 1198 | P0 réglée | 5407 | -4209 | oui |
| scrap | 0.02 | 0.8 | 1201 | P0 réglée | 5408 | -4206 | oui |
| scrap | 0.05 | 2 | 1206 | P0 réglée | 5409 | -4202 | oui |
| scrap | 0.1 | 4 | 1215 | P0 réglée | 5410 | -4195 | oui |
| scrap | 0.2 | 8 | 1231 | P0 réglée | 5412 | -4181 | oui |
| scrap | 0.5 | 20 | 1280 | P0 réglée | 5420 | -4140 | oui |
| scrap | 1 | 40 | 1363 | P0 réglée | 5433 | -4070 | oui |
| scrap | 2 | 80 | 1527 | P0 réglée | 5459 | -3932 | oui |
| scrap | 5 | 200 | 2021 | P0 réglée | 5537 | -3516 | oui |
| scrap | 10 | 400 | 2844 | P0 réglée | 5667 | -2823 | oui |
| inspection | 0 | 0 | 1131 | P0 réglée + contrôle 100 % | 2456 | -1325 | oui |
| inspection | 0.02 | 0.1 | 1136 | P0 réglée + contrôle 100 % | 2546 | -1410 | oui |
| inspection | 0.05 | 0.25 | 1143 | P0 réglée + contrôle 100 % | 2681 | -1538 | oui |
| inspection | 0.1 | 0.5 | 1154 | P0 réglée + contrôle 100 % | 2906 | -1752 | oui |
| inspection | 0.2 | 1 | 1178 | P0 réglée + contrôle 100 % | 3356 | -2179 | oui |
| inspection | 0.5 | 2.5 | 1247 | P0 réglée + contrôle 100 % | 4707 | -3459 | oui |
| inspection | 1 | 5 | 1363 | P0 réglée | 5433 | -4070 | oui |
| inspection | 2 | 10 | 1594 | P0 réglée | 5433 | -3839 | oui |
| inspection | 5 | 25 | 2288 | P0 réglée | 5433 | -3145 | oui |
| inspection | 10 | 50 | 3446 | P0 réglée | 5433 | -1988 | oui |
| tool_change | 0 | 0 | 1268 | P0 réglée | 5234 | -3966 | oui |
| tool_change | 0.02 | 0.6 | 1270 | P0 réglée | 5238 | -3968 | oui |
| tool_change | 0.05 | 1.5 | 1273 | P0 réglée | 5244 | -3972 | oui |
| tool_change | 0.1 | 3 | 1278 | P0 réglée | 5254 | -3977 | oui |
| tool_change | 0.2 | 6 | 1287 | P0 réglée | 5274 | -3987 | oui |
| tool_change | 0.5 | 15 | 1315 | P0 réglée | 5334 | -4018 | oui |
| tool_change | 1 | 30 | 1363 | P0 réglée | 5433 | -4070 | oui |
| tool_change | 2 | 60 | 1457 | P0 réglée | 5632 | -4175 | oui |
| tool_change | 5 | 150 | 1742 | P0 réglée | 6228 | -4487 | oui |
| tool_change | 10 | 300 | 2215 | P0 réglée | 7223 | -5007 | oui |
| stop_per_min | 0 | 0 | 1354 | P0 réglée | 5433 | -4079 | oui |
| stop_per_min | 0.02 | 0.2 | 1355 | P0 réglée | 5433 | -4079 | oui |
| stop_per_min | 0.05 | 0.5 | 1355 | P0 réglée | 5433 | -4078 | oui |
| stop_per_min | 0.1 | 1 | 1355 | P0 réglée | 5433 | -4078 | oui |
| stop_per_min | 0.2 | 2 | 1356 | P0 réglée | 5433 | -4077 | oui |
| stop_per_min | 0.5 | 5 | 1359 | P0 réglée | 5433 | -4075 | oui |
| stop_per_min | 1 | 10 | 1363 | P0 réglée | 5433 | -4070 | oui |
| stop_per_min | 2 | 20 | 1371 | P0 réglée | 5433 | -4062 | oui |
| stop_per_min | 5 | 50 | 1396 | P0 réglée | 5433 | -4037 | oui |
| stop_per_min | 10 | 100 | 1439 | P0 réglée | 5433 | -3995 | oui |
| offset_correction | 0 | 0 | 1338 | P0 réglée | 5422 | -4083 | oui |
| offset_correction | 0.02 | 0.04 | 1339 | P0 réglée | 5422 | -4083 | oui |
| offset_correction | 0.05 | 0.1 | 1340 | P0 réglée | 5422 | -4082 | oui |
| offset_correction | 0.1 | 0.2 | 1341 | P0 réglée | 5423 | -4082 | oui |
| offset_correction | 0.2 | 0.4 | 1343 | P0 réglée | 5424 | -4081 | oui |
| offset_correction | 0.5 | 1 | 1351 | P0 réglée | 5427 | -4077 | oui |
| offset_correction | 1 | 2 | 1363 | P0 réglée | 5433 | -4070 | oui |
| offset_correction | 2 | 4 | 1387 | P0 réglée | 5445 | -4058 | oui |
| offset_correction | 5 | 10 | 1460 | P0 réglée | 5480 | -4020 | oui |
| offset_correction | 10 | 20 | 1582 | P0 réglée | 5538 | -3956 | oui |
