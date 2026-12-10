# Forge — qualité prédictive des cycles d'usinage

Projet personnel préparé pour une candidature au stage « Ingénieur IA Industrielle (ML & DL) » de NTN Europe, Annecy (référence 2026-4750). **Aucune affiliation avec NTN, aucune donnée NTN.** Le projet reproduit, à petite échelle et avec des données publiques ou simulées, le travail décrit par l'offre.

## Le problème

Sur une ligne de finition de bagues de roulement (tournage dur de l'alésage), la machine de contrôle mesure les pièces **après** l'usinage, et seulement une pièce sur N. Entre deux mesures, l'usure de l'outil, l'échauffement de la broche ou un lot de matière plus dur font dériver la cote. Quand la dérive est vue, des pièces hors tolérance sont déjà produites.

Forge répond, pour chaque cycle d'usinage et dès sa fin :

1. **Quelle est la qualité probable de cette pièce ?** Écart de cote estimé en µm, avec un intervalle d'incertitude, et probabilité de non-conformité (métrologie virtuelle : régression + classification).
2. **Ce cycle est-il anormal ? La ligne dérive-t-elle ?** Détection d'anomalies sur les signaux et détection de dérive sur les données et les erreurs du modèle.
3. **Que faut-il faire ?** Accepter, envoyer la pièce au contrôle, corriger l'offset, changer l'outil, arrêter et appeler le régleur, selon des coûts explicites.
4. **En temps réel et avec traçabilité.** Service d'inférence au fil des cycles, latence mesurée, décisions journalisées, tableau de bord atelier.

## Correspondance avec l'offre

| Mission de l'offre | Ce que Forge démontre | Cartes |
|---|---|---|
| Collecte et structuration des données machines de production et de contrôle | Exports bruts hétérogènes (fuseaux, formats, doublons, trous) → entrepôt Parquet/DuckDB ; jointure pièce ↔ mesure « as-of » ; rapport qualité données | C02, C03, C04 |
| Algorithmes prédictifs ML/DL pour anticiper la qualité des cycles d'usinage | Métrologie virtuelle tabulaire et 1D-CNN sur signaux bruts, comparés à des baselines métier (SPC) | C09, C10, C11 |
| Modèles de détection et de prédiction | Anomalies sur **vibrations réelles de fraiseuses CNC (Bosch)** ; dérive et surveillance des résidus ; usure d'outil sur **données réelles NASA** | C13, C14, C15 |
| Classification et régression de phénomènes industriels | Écart de cote (régression), conformité (classification), usure VB (régression) | C10, C11, C15 |
| Réseaux de neurones pour la prédiction en temps réel | 1D-CNN et autoencodeur PyTorch, export ONNX, latence p95 mesurée par cycle | C11, C13, C19, C20 |
| Exploitation des données pour la robustesse et la détection des écarts qualité | Intervalles conformes, politique de décision évaluée en boucle fermée sur jumeau simplifié | C12, C16 |
| Prototypage, routines, scripts, validation | Protocole temporel anti-fuite, tests automatiques, rapports générés depuis les artefacts | C01, C07, C24 |
| Déploiement d'une solution IA intégrée | API FastAPI à état, rejeu de production, tableau de bord, Docker Compose | C18, C19, C21, C22, C23 |
| Compréhension des phénomènes physiques | Simulateur documenté (usure de Taylor, dilatation thermique, broutage), variables physiques justifiées et ablation | C03, C08 |
| TensorFlow, PyTorch, Scikit-learn | Scikit-learn et PyTorch au cœur ; portage Keras/TensorFlow en extension | C10, C11, C26 |
| Anglais professionnel | Résumé technique et pitch de démonstration en anglais | C24, C25 |

## Trois sources, jamais confondues

| Code | Nature | Rôle | Ce qu'on peut en conclure |
|---|---|---|---|
| `SIM` | Notre simulateur physique simplifié de ligne de tournage dur | Chaîne complète : données production + contrôle, horodatages, machines, dérives, boucle fermée de décision | Que la méthode et le logiciel fonctionnent. **Aucune performance industrielle.** |
| `BOSCH` | Vibrations réelles de 3 fraiseuses CNC en production, 15 opérations, 2019–2021, OK/NOK annotés (CC-BY-4.0) | Détection d'anomalies sur signaux réels, généralisation dans le temps et entre machines | Performance de détection sur ce jeu, avec peu d'anomalies : intervalles de confiance obligatoires |
| `NASA` | Essais de fraisage NASA/UC Berkeley, usure VB mesurée (16 cas) | Régression d'usure sur signaux réels | Faisabilité sur très peu de cas : validation croisée par cas |

## Utilisateurs de la démonstration

- **Recruteur ou ingénieur NTN** : comprend en 5 minutes le problème, voit la ligne simulée tourner, une dérive apparaître, l'alerte et la décision recommandée, puis les résultats sur données réelles.
- **Régleur / technicien qualité (persona simulé)** : voit l'état de chaque machine, la cote estimée des pièces non mesurées, l'action proposée et sa justification ; acquitte ou refuse.
- **Ingénieur data (persona)** : relance un entraînement, compare les modèles, inspecte la traçabilité d'une décision.

## Démonstration cible (5 minutes)

1. `docker compose up` : service, rejeu de production et tableau de bord démarrent.
2. Trois machines produisent ; les cotes estimées suivent les cotes mesurées ; intervalles visibles.
3. Un lot de matière plus dur arrive sur M2 : l'usure accélère, la dérive est détectée, Forge recommande un changement d'outil avant les rebuts. La politique actuelle (changement à fréquence fixe) est comparée sur le même scénario.
4. Une ébréchure d'outil sur M3 : anomalie vibratoire immédiate, recommandation d'arrêt.
5. Onglet Études : résultats réels Bosch et NASA, limites, latence mesurée.

## Critères de succès

- Chaque chiffre affiché provient d'un artefact régénérable par une commande documentée.
- Les modèles sont comparés à des baselines métier ; un modèle qui ne bat pas la baseline reste visible.
- Aucune fuite : protocole temporel, règle « as-of », tests de perturbation.
- La démonstration complète démarre en une commande depuis un clone vierge.
- Les limites sont écrites au même endroit que les résultats.

## Hors périmètre

Connexion à une machine réelle, commande automatique d'une machine, revendication de gains chez NTN, prédiction de durée de vie résiduelle de roulements, service multi-utilisateur sécurisé. Les extensions P2 (TensorFlow, OPC UA/MQTT, ré-entraînement, transfert inter-machines) ne conditionnent pas la recette.
