Source : **SIM** · données `81e59a2a8424` · graine 2001 · commit `84f227a0177f`

| politique | coût /1000 pièces | IC 95 % | coût total | pièces | NC produites /1000 | NC livrées /1000 | rebuts /1000 | contrôles ajoutés /1000 | plaquettes | corrections | arrêts | arrêt (min) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P0 pratique actuelle | 16641 | [15895 ; 17355] | 800932 | 48130 | 35.78 | 32.82 | 3.19 | 0 | 142.1 | 310.1 | 0 | 0 |
| P0 réglée | 5102 | [4526 ; 5761] | 243980 | 47817 | 10.26 | 9.73 | 0.69 | 0 | 318.4 | 289.5 | 0 | 0 |
| P0 + contrôle 100 % | 8169 | [7932 ; 8413] | 393170 | 48128 | 27.25 | 5.19 | 24 | 900 | 143.4 | 605.9 | 0 | 0 |
| P0 réglée + contrôle 100 % | 6639 | [6347 ; 6967] | 317442 | 47815 | 7.72 | 3.38 | 5.6 | 900 | 319.2 | 631.4 | 0 | 0 |
| P1 SPC (EWMA) | 15487 | [14672 ; 16259] | 745411 | 48131 | 33.27 | 30.54 | 3.04 | 0 | 142.2 | 175.6 | 0 | 0 |
| P2 Forge | 21555 | [21020 ; 22039] | 1036113 | 48070 | 50.78 | 41.4 | 10.09 | 63.5 | 157.7 | 586.1 | 2.7 | 40 |

## paired_table

Source : **SIM** · données `81e59a2a8424` · graine 2001 · commit `84f227a0177f`

| comparaison | Δ coût /1000 pièces | IC 95 % | graines où Forge coûte moins |
|---|---|---|---|
| P2 Forge − P0 pratique actuelle | 4914 | [4050 ; 5818] | 0/20 |
| P2 Forge − P0 réglée | 16452 | [15620 ; 17205] | 0/20 |
| P2 Forge − P0 + contrôle 100 % | 13385 | [12743 ; 13969] | 0/20 |
| P2 Forge − P0 réglée + contrôle 100 % | 14916 | [14228 ; 15520] | 0/20 |
| P2 Forge − P1 SPC (EWMA) | 6067 | [5021 ; 7147] | 0/20 |

## breakeven_table

Source : **SIM** · données `81e59a2a8424` · graine 2001 · commit `84f227a0177f`

| coût modifié | facteurs essayés | Forge n'est plus le moins cher pour |
|---|---|---|
| escaped_nonconforming | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P1 SPC (EWMA)), ×0.02 (P0 réglée), ×0.05 (P0 réglée), ×0.1 (P0 réglée), ×0.2 (P0 réglée), ×0.5 (P0 réglée), ×1 (P0 réglée), ×2 (P0 réglée + contrôle 100 %), ×5 (P0 réglée + contrôle 100 %), ×10 (P0 réglée + contrôle 100 %) |
| scrap | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P0 réglée), ×0.02 (P0 réglée), ×0.05 (P0 réglée), ×0.1 (P0 réglée), ×0.2 (P0 réglée), ×0.5 (P0 réglée), ×1 (P0 réglée), ×2 (P0 réglée), ×5 (P0 réglée), ×10 (P0 réglée) |
| inspection | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P0 réglée + contrôle 100 %), ×0.02 (P0 réglée + contrôle 100 %), ×0.05 (P0 réglée + contrôle 100 %), ×0.1 (P0 réglée + contrôle 100 %), ×0.2 (P0 réglée + contrôle 100 %), ×0.5 (P0 réglée + contrôle 100 %), ×1 (P0 réglée), ×2 (P0 réglée), ×5 (P0 réglée), ×10 (P0 réglée) |
| tool_change | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P0 réglée), ×0.02 (P0 réglée), ×0.05 (P0 réglée), ×0.1 (P0 réglée), ×0.2 (P0 réglée), ×0.5 (P0 réglée), ×1 (P0 réglée), ×2 (P0 réglée), ×5 (P0 réglée), ×10 (P0 réglée) |
| stop_per_min | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P0 réglée), ×0.02 (P0 réglée), ×0.05 (P0 réglée), ×0.1 (P0 réglée), ×0.2 (P0 réglée), ×0.5 (P0 réglée), ×1 (P0 réglée), ×2 (P0 réglée), ×5 (P0 réglée), ×10 (P0 réglée) |
| offset_correction | 0, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10 | ×0 (P0 réglée), ×0.02 (P0 réglée), ×0.05 (P0 réglée), ×0.1 (P0 réglée), ×0.2 (P0 réglée), ×0.5 (P0 réglée), ×1 (P0 réglée), ×2 (P0 réglée), ×5 (P0 réglée), ×10 (P0 réglée) |

## sensitivity_table

Source : **SIM** · données `81e59a2a8424` · graine 2001 · commit `84f227a0177f`

| coût modifié | facteur | coût unitaire | Forge /1000 | meilleure référence | référence /1000 | Δ Forge − référence | Forge meilleur |
|---|---|---|---|---|---|---|---|
| escaped_nonconforming | 0 | 0 | 852 | P1 SPC (EWMA) | 217 | 635 | non |
| escaped_nonconforming | 0.02 | 10 | 1266 | P0 réglée | 337 | 929 | non |
| escaped_nonconforming | 0.05 | 25 | 1887 | P0 réglée | 483 | 1405 | non |
| escaped_nonconforming | 0.1 | 50 | 2922 | P0 réglée | 726 | 2197 | non |
| escaped_nonconforming | 0.2 | 100 | 4993 | P0 réglée | 1212 | 3781 | non |
| escaped_nonconforming | 0.5 | 250 | 11203 | P0 réglée | 2671 | 8532 | non |
| escaped_nonconforming | 1 | 500 | 21555 | P0 réglée | 5102 | 16452 | non |
| escaped_nonconforming | 2 | 1000 | 42257 | P0 réglée + contrôle 100 % | 8327 | 33930 | non |
| escaped_nonconforming | 5 | 2500 | 104364 | P0 réglée + contrôle 100 % | 13392 | 90972 | non |
| escaped_nonconforming | 10 | 5000 | 207875 | P0 réglée + contrôle 100 % | 21834 | 186042 | non |
| scrap | 0 | 0 | 21151 | P0 réglée | 5075 | 16076 | non |
| scrap | 0.02 | 0.8 | 21159 | P0 réglée | 5075 | 16084 | non |
| scrap | 0.05 | 2 | 21171 | P0 réglée | 5076 | 16095 | non |
| scrap | 0.1 | 4 | 21191 | P0 réglée | 5077 | 16114 | non |
| scrap | 0.2 | 8 | 21232 | P0 réglée | 5080 | 16151 | non |
| scrap | 0.5 | 20 | 21353 | P0 réglée | 5088 | 16264 | non |
| scrap | 1 | 40 | 21555 | P0 réglée | 5102 | 16452 | non |
| scrap | 2 | 80 | 21958 | P0 réglée | 5130 | 16828 | non |
| scrap | 5 | 200 | 23169 | P0 réglée | 5213 | 17956 | non |
| scrap | 10 | 400 | 25187 | P0 réglée | 5352 | 19835 | non |
| inspection | 0 | 0 | 21237 | P0 réglée + contrôle 100 % | 2139 | 19098 | non |
| inspection | 0.02 | 0.1 | 21243 | P0 réglée + contrôle 100 % | 2229 | 19015 | non |
| inspection | 0.05 | 0.25 | 21253 | P0 réglée + contrôle 100 % | 2364 | 18889 | non |
| inspection | 0.1 | 0.5 | 21269 | P0 réglée + contrôle 100 % | 2589 | 18680 | non |
| inspection | 0.2 | 1 | 21301 | P0 réglée + contrôle 100 % | 3039 | 18262 | non |
| inspection | 0.5 | 2.5 | 21396 | P0 réglée + contrôle 100 % | 4389 | 17007 | non |
| inspection | 1 | 5 | 21555 | P0 réglée | 5102 | 16452 | non |
| inspection | 2 | 10 | 21872 | P0 réglée | 5102 | 16770 | non |
| inspection | 5 | 25 | 22824 | P0 réglée | 5102 | 17722 | non |
| inspection | 10 | 50 | 24411 | P0 réglée | 5102 | 19309 | non |
| tool_change | 0 | 0 | 21456 | P0 réglée | 4903 | 16554 | non |
| tool_change | 0.02 | 0.6 | 21458 | P0 réglée | 4907 | 16551 | non |
| tool_change | 0.05 | 1.5 | 21461 | P0 réglée | 4913 | 16548 | non |
| tool_change | 0.1 | 3 | 21466 | P0 réglée | 4923 | 16543 | non |
| tool_change | 0.2 | 6 | 21476 | P0 réglée | 4943 | 16533 | non |
| tool_change | 0.5 | 15 | 21505 | P0 réglée | 5002 | 16503 | non |
| tool_change | 1 | 30 | 21555 | P0 réglée | 5102 | 16452 | non |
| tool_change | 2 | 60 | 21653 | P0 réglée | 5302 | 16351 | non |
| tool_change | 5 | 150 | 21948 | P0 réglée | 5901 | 16047 | non |
| tool_change | 10 | 300 | 22440 | P0 réglée | 6900 | 15540 | non |
| stop_per_min | 0 | 0 | 21546 | P0 réglée | 5102 | 16444 | non |
| stop_per_min | 0.02 | 0.2 | 21546 | P0 réglée | 5102 | 16444 | non |
| stop_per_min | 0.05 | 0.5 | 21547 | P0 réglée | 5102 | 16444 | non |
| stop_per_min | 0.1 | 1 | 21547 | P0 réglée | 5102 | 16445 | non |
| stop_per_min | 0.2 | 2 | 21548 | P0 réglée | 5102 | 16445 | non |
| stop_per_min | 0.5 | 5 | 21550 | P0 réglée | 5102 | 16448 | non |
| stop_per_min | 1 | 10 | 21555 | P0 réglée | 5102 | 16452 | non |
| stop_per_min | 2 | 20 | 21563 | P0 réglée | 5102 | 16461 | non |
| stop_per_min | 5 | 50 | 21588 | P0 réglée | 5102 | 16486 | non |
| stop_per_min | 10 | 100 | 21630 | P0 réglée | 5102 | 16528 | non |
| offset_correction | 0 | 0 | 21530 | P0 réglée | 5090 | 16440 | non |
| offset_correction | 0.02 | 0.04 | 21531 | P0 réglée | 5090 | 16440 | non |
| offset_correction | 0.05 | 0.1 | 21531 | P0 réglée | 5091 | 16441 | non |
| offset_correction | 0.1 | 0.2 | 21533 | P0 réglée | 5091 | 16441 | non |
| offset_correction | 0.2 | 0.4 | 21535 | P0 réglée | 5093 | 16442 | non |
| offset_correction | 0.5 | 1 | 21542 | P0 réglée | 5096 | 16446 | non |
| offset_correction | 1 | 2 | 21555 | P0 réglée | 5102 | 16452 | non |
| offset_correction | 2 | 4 | 21579 | P0 réglée | 5114 | 16464 | non |
| offset_correction | 5 | 10 | 21652 | P0 réglée | 5151 | 16501 | non |
| offset_correction | 10 | 20 | 21774 | P0 réglée | 5211 | 16563 | non |
