# Forge · qualité prédictive des cycles d’usinage

[Résumé anglais](REPORT_EN.md) · [Paquet évalué](MODEL_CARD.md) · Génération par `uv run forge report build`

**SIM · Sous dérive, Forge coûte plus cher que la pratique actuelle.** Pour 1000 pièces, Forge coûte 1363 contre 12553 pour la pratique actuelle dans le scénario de démonstration. Sous dérive, ces coûts passent à 21555 et 16641. Les gains et pertes sont simulés sous hypothèses de coûts. La politique doit rester en observation, sans piloter une machine.

Projet indépendant, sans affiliation avec NTN et sans donnée NTN.

## Que sait-on quand la pièce sort de la machine ?

Sur la ligne de [tournage simulée](SIMULATOR.md), le contrôle mesure une partie des pièces après usinage. Forge estime l’écart d’alésage dès la fin du cycle. Une mesure antérieure ne devient utilisable qu’à sa date de disponibilité. La vérité du simulateur reste réservée à l’évaluation.

Le [protocole](PROTOCOL.md) sépare les périodes d’entraînement, de validation, de calibration et de test. Le prétraitement est ajusté sur l’entraînement. La validation fixe modèles et seuils, la calibration fixe les quantiles conformes. Le test reste réservé au bilan. Les intervalles des scores prédictifs SIM utilisent un bootstrap par blocs temporels.

## SIM · Prédiction et contrôle

[baselines_demo](evidence/C09/baselines_demo.json) · [tabular_demo](evidence/C10/tabular_demo.json) · [cnn_demo](evidence/C11/cnn_demo.json)

La MAE est l’erreur absolue moyenne. La colonne « mesurées » porte sur les pièces contrôlées. La colonne « vérité » et son intervalle de confiance utilisent les cotes simulées de toutes les pièces du test. La PR-AUC évalue le classement des non-conformités sur la vérité simulée. Le score de risque reste non calibré. Les importances de variables ne prouvent aucune causalité.

| modèle | MAE mesurées (µm) | MAE vérité (µm) | IC 95 % MAE | PR-AUC vérité | IC 95 % PR-AUC |
| --- | --- | --- | --- | --- | --- |
| mean | 1.949 | 1.82 | [1.64 ; 2.00] | 0.02891 | [0.011 ; 0.051] |
| persistence | 2.407 | 2.237 | [1.97 ; 2.52] | 0.05024 | [0.021 ; 0.090] |
| wear_trend | 1.595 | 1.406 | [1.32 ; 1.50] | 0.1647 | [0.033 ; 0.537] |
| ridge | 1.348 | 1.222 | [1.09 ; 1.36] | 0.1109 | [0.053 ; 0.278] |
| hgb | 1.366 | 1.212 | [1.10 ; 1.36] | 0.09784 | [0.052 ; 0.213] |
| tabular (retenu) | 1.348 | 1.222 | [1.09 ; 1.36] | 0.7588 | [0.456 ; 0.903] |
| classifieur HGB seul | — | — | — | 0.7588 | [0.456 ; 0.903] |
| CNN + contexte | 1.365 | 1.221 | [1.11 ; 1.34] | 0.698 | [0.446 ; 0.828] |
| CNN signaux seuls | 1.739 | 1.613 | [1.46 ; 1.78] | 0.6919 | [0.358 ; 0.864] |

Le modèle tabulaire associe la régression ridge à un score distinct. Le CNN avec contexte atteint une MAE mesurée de 1.365 µm contre 1.348 µm pour le modèle tabulaire. Le choix reste fragile. Note du rapport — source du score choisie sur validation (3 non-conformes).

Les cartes SPC suivent les mesures reçues. Les colonnes donnent les fréquences d’alarme en validation et hors défaut.

| Carte | Validation | Hors défaut |
| --- | --- | --- |
| shewhart | 0.007547 | 0.02375 |
| ewma | 0.007547 | 0.02875 |
| cusum | 0.007547 | 0.02625 |

## SIM · Incertitude et dérive

La couverture mesure la fraction des cotes mesurées contenues dans l’intervalle. Elle ne garantit rien pour une pièce individuelle.

**Démonstration** · [conformal_demo](evidence/C12/conformal_demo.json)

| méthode | pièces mesurées | couverture mesurées | IC 95 % couverture | largeur moyenne (µm) |
| --- | --- | --- | --- | --- |
| split | 532 | 0.9474 | [0.914 ; 0.976] | 6.925 |
| mondrian | 532 | 0.9323 | [0.890 ; 0.970] | 7.504 |
| cqr | 532 | 0.9135 | [0.886 ; 0.939] | 6.142 |
| aci (γ=0.01) | 532 | 0.9323 | [0.896 ; 0.962] | 6.346 |

**Sous dérive** · [conformal_drift](evidence/C12/conformal_drift.json)

| méthode | pièces mesurées | couverture mesurées | IC 95 % couverture | largeur moyenne (µm) |
| --- | --- | --- | --- | --- |
| split | 1061 | 0.885 | [0.865 ; 0.906] | 5.365 |
| mondrian | 1061 | 0.8775 | [0.850 ; 0.903] | 5.254 |
| cqr | 1061 | 0.8831 | [0.859 ; 0.908] | 5.576 |
| aci (γ=0.01) | 1061 | 0.8954 | [0.880 ; 0.912] | 5.562 |

**Surveillance** · [drift_demo](evidence/C14/drift_demo.json)

Les alertes déjà actives au début d’une dérive sont exclues du calcul de détection. Un tiret indique une estimation indisponible. Le nombre de fausses alertes hors dérive limite l’usage en atelier.

| dérive | exécutions retenues alerte | détection alerte | IC 95 % détection alerte | délai médian alerte (min) |
| --- | --- | --- | --- | --- |
| accelerated_wear | 0 | — | — | — |
| hardness_shift | 7 | 0.5714 | [0.14 ; 0.86] | 1830 |
| sensor_frozen | 9 | 1 | [1.00 ; 1.00] | 525.6 |
| thermal_drift | 6 | 1 | [1.00 ; 1.00] | 468.6 |

| machine | cycles sans dérive | épisodes alerte | épisodes / 1000 cycles (alerte) | IC 95 % (alerte) |
| --- | --- | --- | --- | --- |
| toutes machines | 74287 | 100 | 1.346 | [0.98 ; 1.71] |
| M1 | 22769 | 35 | 1.537 | [0.79 ; 2.33] |
| M2 | 13648 | 23 | 1.685 | [0.29 ; 3.37] |
| M3 | 37870 | 42 | 1.109 | [0.58 ; 1.69] |

## SIM · Décisions en boucle fermée

Chaque politique modifie la suite de la production. Les comparaisons utilisent les mêmes graines de simulation. NC désigne les pièces non conformes. La capacité de contrôle est supposée illimitée et la pièce reste isolée jusqu’au résultat.

**Démonstration** · [decision_demo](evidence/C16/decision_demo.json)

| politique | coût /1000 pièces | IC 95 % | NC livrées /1000 | contrôles ajoutés /1000 |
| --- | --- | --- | --- | --- |
| P0 pratique actuelle | 12553 | [11640 ; 13617] | 24.72 | 0 |
| P0 réglée | 5433 | [4801 ; 6089] | 10.39 | 0 |
| P0 + contrôle 100 % | 7825 | [7556 ; 8097] | 5.04 | 900 |
| P0 réglée + contrôle 100 % | 6957 | [6574 ; 7355] | 4.04 | 900.1 |
| P1 SPC (EWMA) | 11361 | [10418 ; 12409] | 22.37 | 0 |
| P2 Forge | 1363 | [1218 ; 1501] | 1.68 | 46.3 |

**Sous dérive** · [decision_drift](evidence/C16/decision_drift.json)

| politique | coût /1000 pièces | IC 95 % | NC livrées /1000 | contrôles ajoutés /1000 |
| --- | --- | --- | --- | --- |
| P0 pratique actuelle | 16641 | [15895 ; 17355] | 32.82 | 0 |
| P0 réglée | 5102 | [4526 ; 5761] | 9.73 | 0 |
| P0 + contrôle 100 % | 8169 | [7932 ; 8413] | 5.19 | 900 |
| P0 réglée + contrôle 100 % | 6639 | [6347 ; 6967] | 3.38 | 900 |
| P1 SPC (EWMA) | 15487 | [14672 ; 16259] | 30.54 | 0 |
| P2 Forge | 21555 | [21020 ; 22039] | 41.4 | 63.5 |

**Écart de coût entre Forge et la pratique actuelle**

Les paramètres ont été réglés sans dérive injectée. Une différence positive indique un surcoût. Les intervalles reposent sur les écarts appariés par graine.

| Scénario | Δ coût /1000 pièces | IC 95 % | graines où Forge coûte moins |
| --- | --- | --- | --- |
| Démonstration | -11190 | [-12215 ; -10322] | 20/20 |
| Dérive | 4914 | [4050 ; 5818] | 0/20 |

## BOSCH · Vibrations réelles de fraisage

[Fiche et attribution](data/BOSCH.md) · [index_summary](evidence/C05/index_summary.json) · [anomaly_bosch](evidence/C13/anomaly_bosch.json)

Les étiquettes concernent des processus entiers. Elles ne renseignent ni la cote des bagues SIM ni la cause d’une anomalie. Le test couvre une période postérieure à la validation. Le bootstrap par fichier peut sous-estimer l’incertitude si plusieurs fichiers proviennent de la même séance.

| méthode | n | anomalies | PR-AUC | rappel (seuil 1% FA) | FA réalisées (seuil 1%) |
| --- | --- | --- | --- | --- | --- |
| rms_spc | 840 | 17 | 0.11 [0.05 ; 0.25] | 0.18 [0.00 ; 0.39] | 0.04 [0.03 ; 0.06] |
| iforest (retenue) | 840 | 17 | 0.14 [0.08 ; 0.28] | 0.82 [0.62 ; 1.00] | 0.16 [0.13 ; 0.18] |
| mahalanobis | 840 | 17 | 0.10 [0.04 ; 0.26] | 0.06 [0.00 ; 0.20] | 0.01 [0.00 ; 0.02] |
| autoencoder | 840 | 17 | 0.38 [0.17 ; 0.60] | 0.53 [0.27 ; 0.76] | 0.06 [0.04 ; 0.07] |

FA désigne les fausses alertes. Pour la méthode retenue, leur fréquence dépasse la cible sur la période de test. La méthode retenue en validation reste publiée même si l’autoencodeur obtient une meilleure PR-AUC en test.

## SIM · Latence du service

[latency](evidence/C19/latency.json) · Durées HTTP en boucle locale, journal SQLite compris. Mesures et événements sont envoyés hors chronométrage. Ces durées ne garantissent pas un délai en usine.

| Charge | cycles | p50_ms | p95_ms | p99_ms |
| --- | --- | --- | --- | --- |
| sequential | 300 | 4.854 | 6.423 | 7.679 |
| concurrent | 300 | 13.77 | 18.34 | 45.91 |

## Avec des données NTN

Quelle cote ou combinaison de défauts définit le rebut ? À quelle fréquence contrôle-t-on les pièces et avec quel délai ? Quels capteurs restent disponibles en production ? Comment synchroniser les horloges et relier une pièce à son cycle, à sa plaquette et à sa mesure ? Combien coûte une pièce non conforme livrée ?

Je vérifierais les jointures et la répétabilité des contrôles avant de reconstruire les variables. Je réserverais des périodes et des machines inédites pour la validation finale. Je réestimerais les coûts et les seuils avec les régleurs, puis je mesurerais en observation seule les défauts manqués, la charge de contrôle et les fausses alertes avant toute décision de déploiement.
