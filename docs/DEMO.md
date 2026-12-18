# Démonstration de 5 minutes

Données simulées ou publiques — aucune donnée NTN. Tout chiffre cité ci-dessous est lisible dans un rapport versionné ; les liens sont donnés.

## Avant de commencer

```sh
docker compose up --build       # une commande ; tableau de bord prêt en environ 40 s à froid (mesuré, voir C23)
```

Ouvrir http://localhost:8501. Le rejeu `demo` tourne déjà. Pour la partie dérive (étape 3), après l'étape 2 :

```sh
docker compose run --rm replay replay --scenario configs/scenarios/drift.yaml --api http://api:8000 --mode closed --speed 600x
```

## Déroulé

| Minute | Écran | Ce qu'on montre | Discours (FR) | Talking points (EN) |
|---|---|---|---|---|
| 0:00 | README | Problème et périmètre | « Pour chaque pièce, estimer la cote avant le contrôle, avec un intervalle, détecter une dérive, recommander une action. Tout est simulé ou public. » | "For each machined part, estimate the bore deviation before inspection, with an interval, flag drift, recommend an action. Everything is simulated or public data." |
| 0:30 | Atelier | Trois machines, cote prédite, bande de tolérance, points mesurés | « La ligne jaune pointillée est la tolérance ; les points sont les mesures arrivées plus tard. » | "Dotted lines are the tolerance; dots are measurements that arrive later." |
| 1:30 | Atelier, état de dérive | Moniteur de dérive en « surveillance » ou « alerte » | « La dérive est détectée sur les écarts, pas seulement sur les signaux. » | "Drift is monitored on residuals as well as inputs." |
| 2:00 | Décisions | Trace d'un cycle : entrées, paquet, motifs | « Chaque décision est auditée : quel modèle, quelles variables, quelle raison. » | "Every decision is audited: which bundle, which features, which reason." |
| 3:00 | Études, SIM | Comparaison sous dérive avec la pratique actuelle | Voir « Résultat à ne pas cacher » ci-dessous. | See "Result not to hide" below. |
| 4:00 | Études, BOSCH puis NASA | Anomalies réelles, usure réelle, limites | « Sur de vraies vibrations de fraiseuses, les seuils appris en 2019 se dégradent en 2020-2021. Sur l'usure NASA, le CNN fait mieux que la baseline, avec 16 cas seulement. » | "On real milling vibrations, thresholds learned in 2019 degrade later. On NASA wear, the CNN beats the baseline, with only 16 cases." |
| 4:45 | README, limites | Ce qui ne marche pas | « Je montre aussi ce qui échoue. » | "I show what fails too." |

## Résultat à ne pas cacher

Sous dérive simulée, la politique Forge **coûte plus cher** que toutes les références (0 graine sur 20 où elle coûte moins, [rapport](evidence/C16/decision_drift.md)) et livre plus de pièces non conformes que la pratique actuelle sur le rejeu HTTP (1 896 sur 48 063 contre 1 637 sur 48 125, une graine, [journal](VERIFICATION.md#c21--détails)). Elle ne doit pas piloter une machine en l'état. Les gains et pertes sont simulés sous hypothèses de coûts.

## Questions probables

- **Y a-t-il de la fuite d'information ?** Splits temporels, variables « as-of » (seul ce qui est connu à la fin du cycle), test de perturbation, vérité cachée du simulateur jamais fournie aux modèles ; split aléatoire présenté seulement pour montrer l'optimisme qu'il produit ([protocole](PROTOCOL.md)).
- **Pourquoi des données simulées ?** Aucune donnée d'usine n'est disponible ; le simulateur permet une vérité connue et des dérives contrôlées. Ses résultats valident la méthode, pas une performance industrielle. Les données réelles Bosch (vibrations) et NASA (usure) sont traitées séparément, jamais mélangées.
- **Pourquoi pas un modèle plus gros ?** Le gain du CNN sur le tabulaire est faible sur SIM ([comparatif](evidence/C11/cnn_demo.md)) ; les modèles simples sont des baselines honnêtes, et le goulot est la dérive, pas la capacité.
- **Et TensorFlow ?** Portage Keras 3 comparé à PyTorch : qualité voisine, latence plus élevée ([tableau](evidence/C26/keras.md)).
- **Que ferais-je chez NTN ?** Je commencerais par cartographier les exports machine et contrôle existants, mesurer la qualité des données, puis reproduire la baseline SPC actuelle avant tout modèle. Cette réponse décrit une intention, pas une compétence acquise sur des données NTN.

## Répétition

Durée mesurée de la partie technique (démarrage à froid, entraînement du paquet inclus, jusqu'au tableau de bord) : 37 s ; sans entraînement : 9 s ([preuve](evidence/C23/smoke.txt)). Le déroulé ci-dessus est un script de 5 minutes ; il n'a pas été chronométré à voix haute par le propriétaire du dépôt : à répéter avant usage.
