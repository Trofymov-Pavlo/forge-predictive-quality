# SIM · portage Keras 3 / TensorFlow (tensorflow 2.20.0, keras 3.16.0)

Tableau PyTorch contre Keras : [keras.md](keras.md), généré depuis [keras.json](keras.json). Tests : [junit_tf.xml](junit_tf.xml) (4 tests, dont 2 `slow` qui vérifient que le nombre de paramètres Keras égale celui du réseau PyTorch).

Sur le jeu SIM de test, les deux bibliothèques donnent des MAE voisines (CNN + contexte : 1,365 µm PyTorch, 1,401 µm Keras ; signaux seuls : 1,739 contre 1,723) avec des intervalles qui se recouvrent largement, une seule graine par tableau. La latence p95 Keras (4,5 ms) est environ sept fois celle de PyTorch (0,6 ms) et inclut la conversion de format ; l'entraînement Keras est un peu plus lent (13,2 s contre 10,4 s). Initialisations, permutations et arrondis float32 diffèrent : les écarts de rappel au seuil sont à lire comme du bruit d'entraînement, non comme une supériorité.

```sh
uv sync --locked --extra dev --extra tf
uv run pytest -q tests/models/test_cnn_keras.py
uv run python -m forge.models.cnn_keras
```
