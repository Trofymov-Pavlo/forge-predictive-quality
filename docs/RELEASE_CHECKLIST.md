# Liste de recette v1.0.0

Exécutée le 2026-12-18 sur macOS arm64 (Docker 29.5.3) depuis un clone du dépôt, sauf mention contraire. « Non fait » signifie non exécuté.

| # | Contrôle | Résultat | Preuve |
|---|---|---|---|
| 1 | `uv sync --locked --extra dev --extra tf --extra industrial` depuis un clone | réussi | [JUnit complet](evidence/C25/all-tests.xml) |
| 2 | Suite complète `pytest` (tests `slow` et `external` inclus, données BOSCH et NASA présentes) | voir ligne C25 de [VERIFICATION.md](VERIFICATION.md) | [JUnit complet](evidence/C25/all-tests.xml) |
| 3 | Ruff `check` et `format --check` | réussis | VERIFICATION.md |
| 4 | `scripts/check_cards.py` | cartes P0 `done`, preuves présentes | VERIFICATION.md |
| 5 | `docker compose up` depuis un clone vierge + `scripts/smoke_test.sh` | réussi, tableau de bord en 37 s à froid | [smoke.txt](evidence/C23/smoke.txt) |
| 6 | Tableau de bord inspecté pendant un rejeu réel, captures | réussi | [captures](evidence/C22/) |
| 7 | Cinq pages et vue 390 px | relues | [mobile](evidence/C22/atelier_mobile.png) |
| 8 | Chaque nombre du README renvoie à un rapport | contrôlé à la main, liens ci-dessous | README |
| 9 | Aucune donnée ni marque NTN | recherche textuelle `grep -ri` : seules des mentions de l'offre et de la candidature | — |
| 10 | CI distante GitHub Actions sur `main` | voir [VERIFICATION.md](VERIFICATION.md#ci-distante) | gh run list |
| 11 | Image Docker x86-64 / Linux amd64 | **non fait** (arm64 seulement) | — |
| 12 | Démonstration chronométrée à voix haute | **non fait** | [DEMO.md](DEMO.md) |
