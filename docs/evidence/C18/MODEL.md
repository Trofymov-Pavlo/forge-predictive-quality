# Forge · métrologie virtuelle · SIM

Scénario **demo**, graine d'entraînement 0.
Code `2f47c6a6fcd7c33b1a4bdc0632a75d62c87367d4`. Données simulées, sans affiliation ni données NTN.

Le modèle estime la cote à la fin du cycle. La décision utilise aussi un intervalle
conforme par machine, la détection d'anomalies et le suivi de dérive.

| Indicateur | Valeur |
|---|---|
| Régression retenue sur validation | ridge |
| MAE sur pièces mesurées de validation | 1.1273 µm |
| Pièces mesurées de calibration | 268 |
| Couverture cible | 90% |
| Seuil d'anomalie | 2.46025 |

Le score de non-conformité sert au classement. La couverture peut diminuer sous dérive.
Les paramètres de décision proviennent du rapport SIM `decision_demo.json`.
Les coûts sont hypothétiques et les actions demandent une validation en atelier.
