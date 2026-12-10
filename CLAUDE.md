# Forge — consignes pour Claude et les sous-agents

## Mission

Construire un démonstrateur de **qualité prédictive des cycles d'usinage**, aligné sur le stage « Ingénieur IA Industrielle (ML & DL) » de NTN Europe, Annecy : structurer les données machine et contrôle, prédire la qualité des pièces, détecter anomalies et dérives, recommander une décision, servir le tout en temps réel. Le propriétaire attend du développement vérifiable et des preuves honnêtes. Ses instructions explicites restent prioritaires sur ce fichier.

## Lecture initiale

1. `docs/PRODUCT_BRIEF.md` : problème, correspondance avec l'offre, démo cible.
2. `docs/ARCHITECTURE.md` : modules, contrats de tables, règles transverses. **Référence commune de toutes les cartes.**
3. `docs/VERIFICATION.md` : ce qui a réellement été exécuté.
4. `docs/cards/README.md` puis `docs/cards/board.json` : vagues, dépendances, états.
5. La carte choisie et le code des cartes dont elle dépend.

## Invariants

- **Trois sources, jamais confondues** : `SIM` (notre simulateur), `BOSCH` (vibrations réelles CC-BY-4.0), `NASA` (usure réelle). Chaque rapport, figure et page affiche sa source. Aucune substitution silencieuse si un téléchargement échoue.
- **Aucune donnée ni affiliation NTN.** Aucun logo, aucune spécification présentée comme celle de NTN. Les gains de décision sont « simulés sous hypothèses de coûts ».
- **As-of** : une variable du cycle `c` n'utilise que ce qui est disponible à `end_ts(c)` ; la date utile d'une mesure est `measured_ts`.
- **Vérité cachée** : `truth/` du simulateur ne sert qu'à l'évaluation et à l'analyse d'erreurs, jamais en entrée d'un modèle ou du service. `reference/` ne sert qu'aux tests d'ingestion et aux fixtures.
- **Protocole** : splits temporels ou par groupes ; prétraitement ajusté sur train ; modèles, hyperparamètres et seuils choisis sur validation ; quantiles conformes sur calibration ; test évalué une fois. Split aléatoire uniquement pour montrer l'optimisme qu'il produit.
- **Baselines métier** (SPC, pratique actuelle) présentes dans toute comparaison ; un modèle moins bon reste publié.
- **Une seule implémentation** des variables, des moniteurs et de la décision pour le batch et le temps réel ; test de parité obligatoire.
- **Incertitudes** : intervalles bootstrap par blocs (temps), par fichier (BOSCH), par cas (NASA). Les scores ne sont pas des probabilités calibrées sauf démonstration. Les importances ne sont pas causales.
- **Aucune valeur inventée** : un capteur absent donne `signal_status = missing` et un mode dégradé explicite.
- **Chiffres** : tout nombre de la documentation est généré depuis un rapport JSON (`ReportEnvelope`) régénérable par une commande.
- **Tests** : une dépendance obligatoire manquante fait échouer les tests ; un test `external` sélectionné sans données échoue ; tests `slow` et `external` exécutés au moins une fois par la carte qui les crée, ou consignés non exécutés dans `VERIFICATION.md`.
- `NO_ALERT_THRESHOLD` (premier flottant au-dessus de 1) reste la politique « aucune alerte » de `evaluation/thresholds.py`.

## Exécution d'une carte

1. `git status` ; préserver les changements existants. Travailler sur `card/<ID>` dans un worktree depuis `main`.
2. Passer la carte en `in_progress` seulement si toutes ses dépendances sont `done`.
3. Rester dans ses **fichiers possédés** (exceptions dans `docs/cards/README.md`). Un contrat qui change se modifie dans `ARCHITECTURE.md` dans le même commit.
4. Tester, conserver les preuves sous `docs/evidence/<ID>/`, les référencer dans `board.json`, exécuter `python scripts/check_cards.py`.
5. `done` = tous les critères satisfaits et prouvés. Un code écrit sans exécution ne suffit pas.

L'orchestrateur relit les preuves, puis fusionne la branche dans `main`.

## Validation

```sh
uv sync --locked --extra dev
uv run python scripts/doctor.py
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_cards.py
uv run pytest -q -m "not slow and not external" --junitxml=artifacts/tests.xml
uv run python scripts/check_junit.py artifacts/tests.xml
```

Avant C01, `uv.lock` n'existe pas : C01 le crée, ensuite `--locked` est obligatoire.

## Compte rendu de chaque carte

Problème résolu ; fichiers ; tests et codes retour ; chemins des preuves ; limites ; commit. Les documents de candidature et le CV exigent les informations réelles du candidat : ne jamais convertir une fonctionnalité du dépôt en compétence acquise par son propriétaire.
