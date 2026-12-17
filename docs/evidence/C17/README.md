# C17 — Explications opérateur · SIM

Le [rapport JSON](explanations.json) contient les phrases par action, le classement global par permutation sur validation, les temps par cycle et la concordance avec la vérité simulée. [Tests des motifs et des effets locaux](junit.xml).

## Lecture des résultats

Sur les 1 200 premiers cycles du rejeu indépendant, le temps moyen de formulation et de calcul des effets locaux est de 1,40 ms, le 95ᵉ percentile de 1,98 ms et le maximum de 3,30 ms. Ces mesures locales excluent l’inférence initiale de la politique et le transport réseau.

| Effet de l’usure sur la cote simulée | Cycles | Mention « usure possible » | Fréquence |
|---|---:|---:|---:|
| Dominant | 106 | 18 | 17,0 % |
| Autre | 1 094 | 30 | 2,7 % |

L’explication cite plus souvent l’usure quand son effet domine, mais elle omet 88 de ces 106 cas. Sur 48 mentions, 30 surviennent alors qu’un autre terme est au moins aussi important. L’indice est insuffisant pour diagnostiquer une cause ou déclencher seul un changement de plaquette. La décision C16 reste inchangée.

La dominance compare les amplitudes des termes de la cote. Le résidu regroupe dureté, ébréchure et bruit, qui peuvent se compenser. Cette définition et une seule graine limitent la portée des résultats.

## Utilisation

`explain(decision, context)` restitue les motifs C16 en français. Pour ajouter les sensibilités locales, construire une fois `LocalEffects(frame, models.quality.predict_point)` puis appeler `describe(row)` sur la ligne de variables C08 du cycle. Chaque effet est la prédiction initiale moins celle obtenue en remplaçant un groupe par ses médianes d’entraînement à machine constante. Ces effets sont non causaux.

## Reproduction depuis la racine

```sh
uv sync --locked --extra dev
uv run --locked forge sim generate --scenario configs/scenarios/demo.yaml --out data/sim/demo
uv run --locked forge ingest --raw data/sim/demo/raw --out data/sim/demo/curated
uv run --locked python -m forge.decision.explain
uv run --locked pytest -q tests/decision/test_explain.py --junitxml=docs/evidence/C17/junit.xml
```

Pour la mesure publiée, les données demo locales ont été réutilisées. Les objets produits par `fit_models` et `load_history` ont été mis en cache localement avant l’appel à `evaluate`. La commande ci-dessus les recalcule. Les temps dépendent de la machine et de la charge.
