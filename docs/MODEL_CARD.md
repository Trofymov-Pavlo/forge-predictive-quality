# Forge · fiche du paquet SIM

[Manifeste](evidence/C18/manifest.json) · [Fiche originale](evidence/C18/MODEL.md) · [Évaluation](REPORT.md)

**Identifiant du paquet** `0606519af0f1da23319b056acc668c2d2c53a3771513a097fb9228c472cf2336`

Le service estime l’écart d’alésage en fin de cycle. Il propose un contrôle, une correction ou une intervention à valider par un opérateur. Ce paquet sert à la démonstration sur données simulées. Aucune affiliation avec NTN, aucune donnée NTN.

| Composant | Valeur |
|---|---|
| Scénario | demo |
| Régression | ridge |
| Erreur absolue moyenne sur les mesures de validation | 1.127 µm |
| Origine du score de non-conformité | classifier |
| Détecteur d’anomalies | rms_spc |
| Seuil d’anomalie | 2.46 |
| Pièces de calibration | 268 |
| Couverture marginale visée | 0.9 |

## Conditions d’utilisation

Seules les mesures disponibles à la fin du cycle alimentent la prédiction. Un signal absent déclenche un contrôle en mode dégradé. Le score classe les pièces par risque et ne constitue pas une probabilité calibrée. La couverture peut baisser sous dérive.

Les [coûts sous dérive](evidence/C16/decision_drift.json) interdisent de conclure à un gain industriel. Avant tout essai en atelier, vérifier les capteurs, recalibrer les intervalles et comparer les recommandations à la pratique locale en observation seule.
