# data/

Jamais versionné, sauf ce fichier. Disposition complète : [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md#disposition-des-données).

- `sim/<scenario>/` : sorties du simulateur (`raw/`, `reference/`, `curated/`, `truth/`, `manifest.json`).
- `external/bosch_cnc/` : vibrations réelles Bosch CNC (CC-BY-4.0), téléchargées par `forge datasets bosch download` (C05).
- `external/nasa_milling/` : usure réelle NASA Milling, téléchargée par `forge datasets nasa download` (C06).

`uv run python scripts/doctor.py --external` vérifie la présence des deux jeux externes.
