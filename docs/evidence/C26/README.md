# SIM · portage Keras en attente de TensorFlow

Les contrôles de format des entrées passent avec et sans contexte. L’installation de l’extra tf échoue pendant la résolution DNS. Les tests de formation du réseau échouent par absence de TensorFlow. Aucun résultat de performance Keras n’a été mesuré.

Le code reprend la normalisation, les masques, la fonction de coût pondérée, les partitions et les métriques de C11. Le remplissage symétrique explicite de la convolution avec sous-échantillonnage vise à conserver les mêmes fenêtres. Les initialisations, permutations et arrondis flottants diffèrent entre les bibliothèques. La latence Keras inclut la conversion de format.

```sh
uv sync --locked --extra dev --extra tf
uv run --extra tf pytest -q tests/models/test_cnn_keras.py
uv run --extra tf python -m forge.models.cnn_keras
```
