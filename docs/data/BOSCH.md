# Données BOSCH : vibrations de fraisage en production

<!-- Généré par `forge datasets bosch summary` ; ne pas modifier à la main. -->

Source : **BOSCH** (données réelles, non simulées) · empreinte du manifeste `e4f6119a6c73`

## Provenance

- Dépôt : <https://github.com/boschresearch/CNC_Machining>, commit `d60581d6a3ab6015dcc5488c3d76112bb8e1bcb1`.
- Licence des données : **CC-BY-4.0** (Robert Bosch GmbH). Ce dépôt ne les redistribue pas.
- Citation : Tnani, Feil, Diepold. *Smart Data Collection System for Brownfield CNC Milling Machines: A New Benchmark Dataset for Data-Driven Machine Monitoring*. Procedia CIRP 107 (2022) 131–136, doi:10.1016/j.procir.2022.04.022.
- Format : un fichier HDF5 par processus, clé `vibration_data`, tableau `(n, 3)` (axes X, Y, Z), 2000 Hz. L'étiquette `good`/`bad` porte sur le processus entier.

## Contenu

| Total | Anomalies | Durée | Taille |
|---|---|---|---|
| 1702 fichiers | 70 `bad` | 24.8 h | 952 Mo |

### Par machine

| machine | good | bad | durée médiane (s) | durée totale (h) |
|---|---|---|---|---|
| M01 | 485 | 34 | 44.5 | 7.79 |
| M02 | 617 | 27 | 43.5 | 9.22 |
| M03 | 530 | 9 | 43.0 | 7.79 |

### Par opération

| operation | good | bad | durée médiane (s) | durée totale (h) |
|---|---|---|---|---|
| OP00 | 83 | 1 | 134.1 | 3.12 |
| OP01 | 136 | 7 | 29.2 | 1.14 |
| OP02 | 148 | 4 | 44.0 | 1.85 |
| OP03 | 68 | 2 | 79.9 | 1.59 |
| OP04 | 105 | 7 | 66.8 | 2.03 |
| OP05 | 114 | 6 | 21.0 | 0.7 |
| OP06 | 84 | 4 | 93.4 | 2.25 |
| OP07 | 148 | 10 | 24.6 | 1.07 |
| OP08 | 112 | 7 | 37.9 | 1.24 |
| OP09 | 113 | 1 | 105.0 | 3.33 |
| OP10 | 112 | 7 | 48.1 | 1.57 |
| OP11 | 68 | 6 | 58.9 | 1.2 |
| OP12 | 118 | 5 | 48.1 | 1.63 |
| OP13 | 142 | 0 | 33.3 | 1.31 |
| OP14 | 81 | 3 | 33.3 | 0.78 |

### Par période

| timeframe | good | bad | durée médiane (s) | durée totale (h) |
|---|---|---|---|---|
| Feb_2019 | 85 | 39 | 42.1 | 1.64 |
| Aug_2019 | 724 | 14 | 45.1 | 11.17 |
| Feb_2020 | 272 | 0 | 43.5 | 3.93 |
| Aug_2020 | 99 | 0 | 42.0 | 1.3 |
| Feb_2021 | 341 | 8 | 42.0 | 4.94 |
| Aug_2021 | 111 | 9 | 43.0 | 1.82 |

## Utilisation

```sh
uv run forge datasets bosch download --dest data/external/bosch_cnc
uv run forge datasets bosch verify --dest data/external/bosch_cnc
```

## Limites

- Peu d'anomalies, et leur nature n'est pas détaillée fichier par fichier.
- Les opérations diffèrent (outil, durée, niveau de vibration) : les comparer entre elles n'a pas de sens sans conditionner sur l'opération.
- Le dépôt ne dit pas si le mois du nom de fichier ouvre ou ferme la période de six mois : `period_start` (1er jour de ce mois) sert à ordonner, pas à dater.
- Ni conditions de coupe, ni mesures dimensionnelles, ni usure d'outil : ces données ne valident aucune prédiction de cote.
