# SIM · inférence CNN en observation

[Parité et chronométrage](latency.md) · [Rapport](onnx_parity.json) · [Tests](junit.xml)

Depuis la racine, avec les données SIM demo ingérées, le paquet demo actif et le checkpoint C11.

```sh
uv run forge export onnx --bundle current
uv run forge report table artifacts/reports/onnx_parity.json
FORGE_CNN_BACKEND=onnxruntime uv run uvicorn forge.serving.onnx_backend:factory --factory
```

Le CNN est exporté à côté du paquet immuable dans `artifacts/onnx/<bundle_id>`. L’export TorchScript utilise l’opset 18 et un axe de lot dynamique. Cette voie d’export, disponible dans le verrou actuel, est dépréciée par PyTorch. Le graphe renvoie la cote et le logit. La normalisation et la sigmoïde restent celles de C11 en Python.

Après un cycle accepté par `POST /v1/cycles`, interroger `GET /v1/decisions/{decision_id}/cnn`. La réponse relit les signaux et les variables journalisées par C19 à la fin du cycle. Pour comparer, démarrer la même application avec `FORGE_CNN_BACKEND=torch`. Une erreur de chargement bloque le démarrage. La décision tabulaire reste inchangée.

Les temps du tableau couvrent la prédiction seule. Le rejeu C28 tournait simultanément. Aucun délai garanti et aucun gain industriel revendiqué. La taille du checkpoint inclut les métadonnées, celle du graphe exclut le prétraitement. Le contrôle HTTP a été exécuté en mémoire avec TestClient.
