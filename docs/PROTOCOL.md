# Protocole d'évaluation

Outils communs : `src/forge/evaluation/` (carte C07). Toute carte qui entraîne, compare ou décide les utilise ; un résultat obtenu hors de ce protocole n'est pas publié.

## Quelle partition sert à quoi

| Partition | Sert à | Ne sert jamais à |
|---|---|---|
| `train` | ajuster les modèles et **tout prétraitement** (normalisation, imputation, sélection de variables) | choisir un modèle |
| `validation` | choisir le modèle, les hyperparamètres, les seuils d'alerte (`thresholds.choose_threshold`) | ajuster un prétraitement |
| `calibration` | fixer les quantiles conformes (C12) | choisir un modèle ou un seuil |
| `test` | évaluer **une fois** les choix figés | revenir en arrière après lecture |

**SIM** : blocs de jours calendaires consécutifs, dans cet ordre, lus dans le manifeste du simulateur (`bounds_from_manifest`) : chaque bloc est `[minuit local, minuit local)` converti en UTC, le passage à l'heure d'hiver compris. Un cycle appartient au bloc qui contient son `end_ts` (`temporal_split`). Un **embargo** optionnel retire le début de chaque bloc après le premier : une étiquette disponible tard (mesure arrivée après la frontière) ne relie alors pas deux partitions.

**NASA** : par cas d'usure (une plaquette suivie jusqu'à usure), jamais par mesure. **BOSCH** : par machine ou par période d'enregistrement, jamais par fenêtre de signal. `group_split` affecte des groupes entiers, explicitement ou par fractions avec une graine.

`assert_disjoint` refuse deux partitions qui partagent un cycle, une pièce, un groupe, ou dont les intervalles de temps se chevauchent. Un split aléatoire n'est permis que pour mesurer l'optimisme qu'il produit (`optimism_report`), jamais comme résultat.

## Métriques

- **Régression** (écart de cote, µm) : MAE, RMSE, biais (prédiction − vérité), globalement et par machine ou par groupe (`regression_metrics`).
- **Classification** (pièce non conforme) : PR-AUC, adapté à une classe rare ; rappel à taux de fausses alertes fixé ; rappel à budget d'alertes fixé (fraction des pièces qu'on accepte d'arrêter ou de contrôler) ; Brier si les scores sont dans [0, 1] ; au seuil choisi sur validation, matrice de confusion par `thresholds.confusion` et coût **hypothétique** (`classification_metrics`).
- Les scores sont des scores de classement : ils ne sont pas présentés comme des probabilités calibrées sans démonstration (le Brier mesure justement cet écart).

Les fonctions sont écrites en numpy et vérifiées contre scikit-learn sur des cas de référence, ex-aequo compris.

## Pourquoi le bootstrap par blocs

Les pièces d'une même journée ne sont pas indépendantes : même plaquette, même lot, même état thermique. Rééchantillonner les pièces une à une ferait comme si chaque pièce apportait une information neuve, et donnerait des intervalles trop étroits. `block_bootstrap_ci` rééchantillonne des **blocs entiers** avec remise : le jour ou l'équipe pour les données SIM, le fichier pour BOSCH, le cas pour NASA. Les lignes d'un bloc restent ensemble, la dépendance interne est conservée. Intervalle par percentiles, graine fixée, nombre de blocs rapporté (peu de blocs = intervalle peu fiable, à dire).

Tests : sur une série AR(1) (φ = 0,9), l'intervalle par blocs est plus de deux fois plus large que l'intervalle iid ; sur des données iid, la couverture de l'intervalle à 95 % reste entre 88 et 99 % sur 200 répétitions.

## Garde-fous contre les fuites

- **Invariance as-of** (`assert_asof_invariant`) : on modifie toutes les informations disponibles après une coupure (valeurs changées, la moitié des lignes supprimées : cycles et signaux après leur `end_ts`, mesures après leur `measured_ts`, événements après leur `ts`) et on reconstruit les variables. Celles des cycles terminés avant la coupure ne doivent pas changer. Le test attrape une jointure sur la mesure de la pièce elle-même (disponible 20 minutes plus tard), une moyenne glissante centrée et une normalisation calculée sur toutes les données. C08 l'applique à son constructeur de variables.
- **Étiquettes permutées** (`label_shuffle_check`) : des modèles entraînés sur des étiquettes mélangées doivent rester au niveau du hasard. Utiliser une métrique symétrique autour du hasard (ROC-AUC, baseline 0,5 ; −MAE, baseline de la moyenne) et moyenner plusieurs permutations : un modèle sur étiquettes permutées prend une direction aléatoire, et le PR-AUC moyen de directions opposées dépasse la prévalence même sans fuite.
- **Optimisme du split aléatoire** (`optimism_report`) : même modèle, même taille de test, split aléatoire contre split temporel. Sur des données qui dérivent, l'écart montre ce qu'un split aléatoire aurait fait croire.

## Évaluation sur vérité simulée

Les modèles s'entraînent sur les seules pièces **mesurées** (une sur N), comme en atelier. Le simulateur connaît en plus la vérité de chaque pièce (`truth/`) : elle sert à évaluer aussi les pièces non mesurées, ce qu'aucune usine ne peut faire. Tout chiffre obtenu ainsi porte le libellé « évaluation sur vérité simulée » et la source `SIM`. Il dit ce que vaudrait la méthode si le monde ressemblait au simulateur, pas ce qu'elle vaudrait sur une ligne réelle.

## Rapports

Tout résultat est écrit dans une `ReportEnvelope` (`write_report`, `read_report`) : source, empreinte des données, graine, commit, versions, configuration, partitions, métriques, limites. Les tableaux de la documentation sont générés par `forge report table <rapport.json>` : la clé `metrics.table`, si elle existe, est une liste de lignes rendue en tableau ; sinon les métriques sont aplaties en `clé.pointée | valeur`.
