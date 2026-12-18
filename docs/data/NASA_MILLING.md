# NASA · Milling Data Set

**État de validation** — Le connecteur est testé sur des structures MATLAB de test. L’archive réelle n’a pas pu être téléchargée dans cet environnement. Les effectifs, les unités, la fréquence d’échantillonnage et les anomalies du fichier source restent à vérifier dans Readme.pdf. Aucun résultat expérimental NASA n’est publié.

## Provenance et usage

Le [répertoire NASA Ames PCoE](https://www.nasa.gov/ames/intelligent-systems/pcoe/datasets/) et la [fiche Milling Wear](https://data.nasa.gov/dataset/milling-wear), consultés le 18 décembre 2026, décrivent des essais de fraisage avec variation des conditions de coupe et mesure de l’usure VB. Le fournisseur est le BEST Lab de l’Université de Californie à Berkeley.

Le répertoire demande de créditer le fournisseur et le dépôt lors de toute publication. La NASA et les contributeurs déclinent toute responsabilité quant à l’usage des données et aux systèmes qui en découlent. Le catalogue classe le jeu en accès public et renvoie à [Government works](https://www.usa.gov/government-works). Forge ne redistribue pas les fichiers.

Référence proposée par le dépôt — A. Agogino et K. Goebel (2007), *Milling Data Set*, BEST Lab, UC Berkeley, NASA Prognostics Data Repository, NASA Ames Research Center.

## Reproduction

```sh
uv run forge datasets nasa download --dest data/external/nasa_milling --out docs/evidence/C06/runs_summary.json
uv run pytest -q -m external tests/datasets/test_nasa_milling.py
```

L’option `--archive` accepte la copie locale de l’archive externe complète. Les deux empreintes du [manifeste](../../src/forge/datasets/manifests/nasa_milling.sha256) sont obligatoires. Les valeurs de VB absentes restent nulles. L’identifiant d’un essai combine le cas et le rang du run. Les modèles devront garder les cas séparés.
