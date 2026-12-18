# SIM · correction de l’écart d’alésage sous dérive

[Comparaison](comparison.md) · [Rapport](retrain.json) · [Tests](junit.xml)

Chaque machine conserve les mesures valides dans leur ordre de réception. Lors d’une alerte du moniteur de dérive, une régression Ridge estime le résidu de cote en fonction de la prédiction de référence et de l’âge de la plaquette. Elle est ajustée uniquement après renouvellement de la fenêtre d’apprentissage.

Le candidat prédit ensuite en parallèle du modèle en place. Les mesures tardives portant sur des prédictions antérieures à l’ajustement ne participent pas à la comparaison. À fenêtre complète, seule une baisse stricte de l’erreur absolue moyenne autorise une promotion locale. Les égalités et mesures non finies ne permettent aucune promotion. Le registre de production reste intact.

Les références figées sont les exécutions archivées de C16 sélectionnées sur les mêmes graines. Le script contrôle le scénario, l’empreinte de l’historique et les paramètres de la politique. Le rapport donne l’intervalle bootstrap de la différence de coût appariée entre la correction adaptative et Forge figé. Le coût diminue dans cette simulation mais les contrôles supplémentaires et les corrections augmentent. L’échantillon est restreint et le maintien de la couverture des intervalles après décalage n’est pas garanti. Aucun gain industriel n’est établi.

Avec le paquet SIM demo actif, régénérer depuis la racine.

```sh
uv run python -m forge.registry.retrain
uv run forge report table docs/evidence/C28/retrain.json > docs/evidence/C28/comparison.md
uv run pytest -q tests/registry/test_retrain.py --junitxml=docs/evidence/C28/junit.xml
```
