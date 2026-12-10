# État réel de vérification

Une ligne par carte, ajoutée par la carte elle-même : date, commande, code retour, preuve. Un contrôle non exécuté est écrit comme tel.

## 18 novembre 2026 — refonte de conception

Le projet a été recentré de la classification de pannes AI4I vers la qualité prédictive des cycles d'usinage. L'ancien code AI4I (données, benchmark, API, interface, Docker) a été supprimé avant la publication de ce dépôt. Conservés : `src/pmai/evaluation.py` et ses tests, garde JUnit, validateur de cartes, `doctor.py`, CI réduite.

| Contrôle | Résultat | Remarque |
|---|---|---|
| `python scripts/check_cards.py` | réussi, 30 cartes | vagues, priorités, dépendances, cycles |
| Tests conservés (`test_evaluation.py`, `test_release_gates.py`) | 20 passés, 0 échec | `uv run --no-project --with pytest`, Python 3.12, hors environnement verrouillé |
| Ruff check et format | réussis | |
| Accès PyPI | réussi (HTTP 200) | le blocage réseau de la version précédente est levé |
| Dépôt Bosch, commit `d60581d` | accessible, 1 702 fichiers HDF5, 952 Mo | via l'API GitHub, non téléchargé |
| Archive NASA Milling | téléchargée hors dépôt, SHA-256 relevés | contenu listé, non chargé |

Non exécutés à cette date : tout le reste. `uv.lock` n'existait pas encore (créé par C01). La CI distante n'a jamais tourné (aucun dépôt distant).

## Cartes

| Carte | Date | Commande | Code retour | Preuve |
|---|---|---|---|---|
| C01 | 2026-12-09, macOS 26.6.2 arm64, uv 0.11.21 | `uv sync --locked --extra dev` ; `forge --version` ; doctor ; ruff check/format ; check_cards ; pytest `not slow and not external` + garde JUnit | 0 partout (23 tests passés, 0 saut) ; `doctor --external` = 1 attendu (données absentes) | `docs/evidence/C01/` |
| C02 | 2026-12-10, macOS 26.6.2 arm64 | `pytest tests/contracts tests/test_config.py` ; `forge contracts doc --check` ; suite rapide + garde JUnit ; ruff | 0 partout (80 tests C02, 103 au total, 0 saut) | `docs/evidence/C02/junit.xml`, `docs/DATA_CONTRACT.md` |

### C01 — détails

- Clone vierge de `card/C01` : `uv sync --locked --extra dev` réussi sous Python 3.12.13 et 3.13.14 ; imports torch, onnxruntime, duckdb, h5py réussis ; 23 tests passés sous chaque version.
- `uv.lock` : torch `2.15.0+cpu` depuis l'index CPU PyTorch pour Linux, aucun paquet `nvidia-*` ; torch PyPI `2.15.0` sur macOS/Windows. Extras `tf` (tensorflow 2.20.0, keras 3.16.0) et `industrial` (asyncua 2.2.0) résolus, **non installés ni testés**.
- Installation sous Linux : vérifiée par la CI distante (ci-dessous), pas en local (Docker indisponible).

### CI distante

- 2026-12-10, GitHub Actions `ubuntu-latest`, commit `73cb9b2` : jobs Python 3.12 et 3.13 réussis ; `torch==2.15.0+cpu` installé ; 23 tests, aucun saut. Exécution `48627804979`.
- Exécution précédente `48627634668` en échec : `astral-sh/setup-uv@v10` introuvable (l'action ne publie pas d'étiquette majeure), corrigé par épinglage sur `v10.4.2`.
