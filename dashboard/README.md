# Forge · supervision d’usinage

Depuis la racine du dépôt, avec le paquet actif de C18, lancer chaque commande dans un terminal séparé.

```sh
uv run uvicorn forge.serving.api:app --host 127.0.0.1 --port 8000
uv run streamlit run dashboard/app.py
uv run forge replay --scenario configs/scenarios/test.yaml --api http://127.0.0.1:8000 --speed 12000x --mode closed --wait-ack --out artifacts/reports/atelier.json
```

Ouvrir [Atelier](http://localhost:8501), renseigner le nom de l’opérateur puis acquitter ou refuser les interventions. Avec `--wait-ack`, le simulateur attend chaque réponse. Sans cette option, une réponse reste une annotation du journal et ne modifie pas les cycles produits. Les propositions concernent uniquement le simulateur.

- **Atelier** suit le dernier cycle de chaque machine et les cent derniers écarts. Les lignes pointillées délimitent la tolérance. Les points indiquent les mesures validées, rattachées au cycle d’origine dès réception.
- **Qualité** affiche l’historique de la machine et distingue les estimations sans mesure validée.
- **Décisions** filtre les cycles et donne la prédiction complète, le paquet, les variables, les motifs et la réponse enregistrée.
- **Études** et **Données** lisent des rapports publiés indépendants du rejeu en cours. Un rapport absent reste signalé comme tel.

Les trois vues de production relisent le journal toutes les cinq secondes. Elles affichent le dernier rejeu ayant produit un cycle, même après l’arrêt du service. Le journal reste en lecture seule. Seule l’API traite les réponses. Pour un déploiement séparé, partager le répertoire SQLite avec ses fichiers WAL et SHM et pointer les deux processus vers la même instance.

| Variable | Valeur par défaut | Utilisation |
| --- | --- | --- |
| `FORGE_AUDIT` | `artifacts/audit.sqlite` | Journal du service |
| `FORGE_API` | `http://127.0.0.1:8000` | API des décisions |
| `FORGE_EVIDENCE` | `docs/evidence` | Répertoire des rapports |

## Contrôle visuel du rejeu

Depuis la racine, une fois le service et Streamlit lancés, exécuter un rejeu continu sans attente opérateur. Utiliser un journal dédié à cet essai. Ouvrir un autre terminal pendant le rejeu.

```sh
uv run forge replay --scenario configs/scenarios/demo.yaml --api http://127.0.0.1:8000 --speed 60x --mode closed
```

Dans l’autre terminal, avec Chromium installé pour Playwright, lancer la capture.

```sh
uv run --with playwright python tests/dashboard/capture.py
```

La commande vérifie la progression du rejeu et attend les graphiques ou tableaux avant d’enregistrer les pages dans `docs/evidence/C22`. Contrôler ensuite les images et la lisibilité sur petit écran. Le script ne répond à aucune décision.
