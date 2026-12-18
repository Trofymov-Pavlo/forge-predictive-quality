# NASA · Milling Data Set

**État de validation** — Archive réelle téléchargée et vérifiée le 18 décembre 2026. L’URL S3 de la carte répond 403 depuis cette date ; `forge datasets nasa download` bascule alors, en le signalant sur stderr, sur la copie `https://data.nasa.gov/docs/legacy/mill.zip`, acceptée seulement si son SHA-256 est celui épinglé de `mill.zip` (`de9c8685…e35d27`, vérifié). Les effectifs ci-dessous sont générés depuis [le rapport](../evidence/C06/runs_summary.json) et contrôlés par un test `external`.

## Contenu relevé dans Readme.pdf et dans le fichier

- Structure MATLAB `mill` de 1×167 entrées, 16 cas ; champs `case, run, VB, time, DOC, feed, material, smcAC, smcDC, vib_table, vib_spindle, AE_table, AE_spindle`. Générés : **16 cas, 167 runs, 146 runs avec VB mesuré** (21 sans mesure : `Readme.pdf` indique que VB n’a pas été mesuré après chaque run ; ils restent nuls, jamais imputés).
- Fraiseuse Matsuura MC-510V, plaquettes KC710, vitesse de coupe 200 m/min (826 tr/min), profondeur de passe 1,5 ou 0,75 mm, avance 0,5 ou 0,25 mm/tr, fonte ou acier. Huit réglages, répétés avec un second jeu de plaquettes : les cas 9 à 16 répètent les cas 1 à 8. Les conditions varient d’un cas à l’autre : les modèles doivent valider par cas.
- Capteurs : émission acoustique et vibrations (table et broche), courants de broche AC et DC. Acquisition à 100 kHz au maximum selon le Readme ; la fréquence réelle par run n’est pas un champ du fichier et n’est pas supposée ici.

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
