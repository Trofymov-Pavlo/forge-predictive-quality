"""Build the publication from versioned evidence, independent of local training state."""

import json
import sys
from pathlib import Path

from forge.evaluation.reports import read_report
from forge.registry import digest, identifier

FILES = {
    "index": "C05/index_summary",
    "baseline": "C09/baselines_demo",
    "tabular": "C10/tabular_demo",
    "cnn": "C11/cnn_demo",
    "interval": "C12/conformal_demo",
    "shift": "C12/conformal_drift",
    "bosch": "C13/anomaly_bosch",
    "drift": "C14/drift_demo",
    "normal": "C16/decision_demo",
    "stress": "C16/decision_drift",
    "http": "C19/latency",
}


def load(docs):
    reports = {}
    for name, file in FILES.items():
        report = read_report(docs / "evidence" / f"{file}.json")
        expected = "BOSCH" if name in {"index", "bosch"} else "SIM"
        if report.source != expected:
            raise ValueError(f"{file} : source attendue {expected}")
        reports[name] = report
    if reports["index"].data_sha256 != reports["bosch"].data_sha256:
        raise ValueError("Manifestes BOSCH différents")
    for name in ("baseline", "cnn", "interval"):
        if reports[name].partitions != reports["tabular"].partitions:
            raise ValueError(f"Partitions SIM incompatibles : {name}")
    for row in reports["tabular"].metrics["table"]:
        if row not in reports["cnn"].metrics["table"]:
            raise ValueError("Comparaison tabulaire et CNN incohérente")
    for path, tokens in [
        ("SIMULATOR.md", ["SIM", "NTN"]),
        ("data/BOSCH.md", ["CC-BY-4.0", reports["index"].data_sha256[:12], "Tnani"]),
    ]:
        text = (docs / path).read_text(encoding="utf-8")
        if not all(token in text for token in tokens):
            raise ValueError(f"Fiche incohérente : {path}")
    return {name: r.metrics for name, r in reports.items()}


def model_card(docs):
    folder = docs / "evidence/C18"
    metadata = json.loads((folder / "manifest.json").read_bytes())
    bundle = metadata.pop("bundle_id")
    if metadata["source"] != "SIM" or identifier(metadata) != bundle:
        raise ValueError("Manifeste SIM invalide")
    latency = read_report(docs / "evidence" / (FILES["http"] + ".json"))
    if latency.config["bundle_id"] != bundle:
        raise ValueError("Paquet du test de latence incompatible")
    if digest((folder / "MODEL.md").read_bytes()) != metadata["files"]["MODEL.md"]:
        raise ValueError("Fiche du paquet modifiée")
    decision = docs / "evidence" / (FILES["normal"] + ".json")
    if digest(decision.read_bytes()) != metadata["decision_report_sha256"]:
        raise ValueError("Rapport de décision incompatible avec le paquet")
    m = metadata["metrics"]
    return f"""# Forge · fiche du paquet SIM

[Manifeste](evidence/C18/manifest.json) · [Fiche originale](evidence/C18/MODEL.md) · [Évaluation](REPORT.md)

**Identifiant du paquet** `{bundle}`

Le service estime l’écart d’alésage en fin de cycle. Il propose un contrôle, une correction ou une intervention à valider par un opérateur. Ce paquet sert à la démonstration sur données simulées. Aucune affiliation avec NTN, aucune donnée NTN.

| Composant | Valeur |
|---|---|
| Scénario | {metadata["config"]["scenario"]["name"]} |
| Régression | {m["regressor"]} |
| Erreur absolue moyenne sur les mesures de validation | {m["validation_mae_um"]:.4g} µm |
| Origine du score de non-conformité | {m["score_source"]} |
| Détecteur d’anomalies | {m["anomaly_method"]} |
| Seuil d’anomalie | {m["anomaly_threshold"]:.4g} |
| Pièces de calibration | {m["calibration_parts"]} |
| Couverture marginale visée | {m["target_coverage"]} |

## Conditions d’utilisation

Seules les mesures disponibles à la fin du cycle alimentent la prédiction. Un signal absent déclenche un contrôle en mode dégradé. Le score classe les pièces par risque et ne constitue pas une probabilité calibrée. La couverture peut baisser sous dérive.

Les [coûts sous dérive](evidence/C16/decision_drift.json) interdisent de conclure à un gain industriel. Avant tout essai en atelier, vérifier les capteurs, recalibrer les intervalles et comparer les recommandations à la pratique locale en observation seule.
"""


def cell(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(rows, columns):
    if not rows:
        raise ValueError("Tableau vide")

    fields = {key: key for row in rows for key in row}
    columns = [fields[key] for key in columns]

    def line(values):
        return "| " + " | ".join(map(cell, values)) + " |"

    return "\n".join(
        [
            line(columns),
            line(["---"] * len(columns)),
            *(line(row.get(c) for c in columns) for row in rows),
        ]
    )


def link(name):
    return f"[{FILES[name].split('/')[-1]}](evidence/{FILES[name]}.json)"


def render(docs):
    m = load(docs)

    def rows(name):
        return m[name]["table"]

    def find(name, key, value):
        (row,) = [r for r in rows(name) if r[key] == value]
        return row

    def comparison(name):
        return table(
            rows(name),
            [
                "politique",
                "coût /1000 pièces",
                "IC 95 %",
                "NC livrées /1000",
                "contrôles ajoutés /1000",
            ],
        )

    def interval(name):
        return table(
            rows(name),
            [
                "méthode",
                "pièces mesurées",
                "couverture mesurées",
                "IC 95 % couverture",
                "largeur moyenne (µm)",
            ],
        )

    costs = [find(name, "politique", "P2 Forge") for name in ("normal", "stress")]
    base = [find(name, "politique", "P0 pratique actuelle") for name in ("normal", "stress")]
    (unit,) = [key for key in costs[0] if key.startswith("coût /")]
    denominator = unit.split("/")[1].split()[0]
    if not (costs[0][unit] < base[0][unit] and costs[1][unit] > base[1][unit]):
        raise ValueError("Conclusion économique à réexaminer avant publication")
    paired = []
    for name, label in (("normal", "Démonstration"), ("stress", "Dérive")):
        (delta,) = [
            row
            for row in m[name]["paired_table"]
            if row["comparaison"] == "P2 Forge − P0 pratique actuelle"
        ]
        paired.append({"Scénario": label, **delta})
    mae = "MAE mesurées (µm)"
    selected = find("tabular", "modèle", "tabular (retenu)")
    trend = find("baseline", "modèle", "wear_trend")
    cnn = find("cnn", "modèle", "CNN + contexte")
    bosch = find("bosch", "méthode", "iforest (retenue)")
    alarms = m["drift"]["false_alarm_table"]
    (overall,) = [r for r in alarms if r["machine"] == "toutes machines"]
    latency = m["http"]
    charts = [
        {
            "Carte": key,
            "Validation": r["validation_alarm_rate"],
            "Hors défaut": r["monitored_false_alarm_rate"],
        }
        for key, r in m["baseline"]["spc"]["charts"].items()
    ]
    fr = f"""# Forge · qualité prédictive des cycles d’usinage

[Résumé anglais](REPORT_EN.md) · [Paquet évalué](MODEL_CARD.md) · Génération par `uv run forge report build`

**SIM · Sous dérive, Forge coûte plus cher que la pratique actuelle.** Pour {denominator} pièces, Forge coûte {costs[0][unit]} contre {base[0][unit]} pour la pratique actuelle dans le scénario de démonstration. Sous dérive, ces coûts passent à {costs[1][unit]} et {base[1][unit]}. Les gains et pertes sont simulés sous hypothèses de coûts. La politique doit rester en observation, sans piloter une machine.

Projet indépendant, sans affiliation avec NTN et sans donnée NTN.

## Que sait-on quand la pièce sort de la machine ?

Sur la ligne de [tournage simulée](SIMULATOR.md), le contrôle mesure une partie des pièces après usinage. Forge estime l’écart d’alésage dès la fin du cycle. Une mesure antérieure ne devient utilisable qu’à sa date de disponibilité. La vérité du simulateur reste réservée à l’évaluation.

Le [protocole](PROTOCOL.md) sépare les périodes d’entraînement, de validation, de calibration et de test. Le prétraitement est ajusté sur l’entraînement. La validation fixe modèles et seuils, la calibration fixe les quantiles conformes. Le test reste réservé au bilan. Les intervalles des scores prédictifs SIM utilisent un bootstrap par blocs temporels.

## SIM · Prédiction et contrôle

{link("baseline")} · {link("tabular")} · {link("cnn")}

La MAE est l’erreur absolue moyenne. La colonne « mesurées » porte sur les pièces contrôlées. La colonne « vérité » et son intervalle de confiance utilisent les cotes simulées de toutes les pièces du test. La PR-AUC évalue le classement des non-conformités sur la vérité simulée. Le score de risque reste non calibré. Les importances de variables ne prouvent aucune causalité.

{table(rows("cnn"), ["modèle", mae, "MAE vérité (µm)", "IC 95 % MAE", "PR-AUC vérité", "IC 95 % PR-AUC"])}

Le modèle tabulaire associe la régression {m["tabular"]["retained"]["regressor"]} à un score distinct. Le CNN avec contexte atteint une MAE mesurée de {cell(cnn[mae])} µm contre {cell(selected[mae])} µm pour le modèle tabulaire. Le choix reste fragile. Note du rapport — {m["tabular"]["retained"]["score_note"]}.

Les cartes SPC suivent les mesures reçues. Les colonnes donnent les fréquences d’alarme en validation et hors défaut.

{table(charts, ["Carte", "Validation", "Hors défaut"])}

## SIM · Incertitude et dérive

La couverture mesure la fraction des cotes mesurées contenues dans l’intervalle. Elle ne garantit rien pour une pièce individuelle.

**Démonstration** · {link("interval")}

{interval("interval")}

**Sous dérive** · {link("shift")}

{interval("shift")}

**Surveillance** · {link("drift")}

Les alertes déjà actives au début d’une dérive sont exclues du calcul de détection. Un tiret indique une estimation indisponible. Le nombre de fausses alertes hors dérive limite l’usage en atelier.

{table(rows("drift"), ["dérive", "exécutions retenues alerte", "détection alerte", "IC 95 % détection alerte", "délai médian alerte (min)"])}

{table(alarms, ["machine", "cycles sans dérive", "épisodes alerte", "épisodes / 1000 cycles (alerte)", "IC 95 % (alerte)"])}

## SIM · Décisions en boucle fermée

Chaque politique modifie la suite de la production. Les comparaisons utilisent les mêmes graines de simulation. NC désigne les pièces non conformes. La capacité de contrôle est supposée illimitée et la pièce reste isolée jusqu’au résultat.

**Démonstration** · {link("normal")}

{comparison("normal")}

**Sous dérive** · {link("stress")}

{comparison("stress")}

**Écart de coût entre Forge et la pratique actuelle**

Les paramètres ont été réglés sans dérive injectée. Une différence positive indique un surcoût. Les intervalles reposent sur les écarts appariés par graine.

{table(paired, ["Scénario", "Δ coût /1000 pièces", "IC 95 %", "graines où Forge coûte moins"])}

## BOSCH · Vibrations réelles de fraisage

[Fiche et attribution](data/BOSCH.md) · {link("index")} · {link("bosch")}

Les étiquettes concernent des processus entiers. Elles ne renseignent ni la cote des bagues SIM ni la cause d’une anomalie. Le test couvre une période postérieure à la validation. Le bootstrap par fichier peut sous-estimer l’incertitude si plusieurs fichiers proviennent de la même séance.

{table(rows("bosch"), ["méthode", "n", "anomalies", "PR-AUC", "rappel (seuil 1% FA)", "FA réalisées (seuil 1%)"])}

FA désigne les fausses alertes. Pour la méthode retenue, leur fréquence dépasse la cible sur la période de test. La méthode retenue en validation reste publiée même si l’autoencodeur obtient une meilleure PR-AUC en test.

## SIM · Latence du service

{link("http")} · Durées HTTP en boucle locale, journal SQLite compris. Mesures et événements sont envoyés hors chronométrage. Ces durées ne garantissent pas un délai en usine.

{table([{"Charge": k, **v} for k, v in latency.items()], ["Charge", *latency["sequential"]])}

## Avec des données NTN

Quelle cote ou combinaison de défauts définit le rebut ? À quelle fréquence contrôle-t-on les pièces et avec quel délai ? Quels capteurs restent disponibles en production ? Comment synchroniser les horloges et relier une pièce à son cycle, à sa plaquette et à sa mesure ? Combien coûte une pièce non conforme livrée ?

Je vérifierais les jointures et la répétabilité des contrôles avant de reconstruire les variables. Je réserverais des périodes et des machines inédites pour la validation finale. Je réestimerais les coûts et les seuils avec les régleurs, puis je mesurerais en observation seule les défauts manqués, la charge de contrôle et les fausses alertes avant toute décision de déploiement.
"""
    en = f"""# Forge · Predicting machining quality before inspection

[Technical report](REPORT.md) · [Model card](MODEL_CARD.md)

**Recommendation.** Keep Forge in shadow mode. In closed-loop simulation, the cost advantage over current practice reverses under drift. Both outcomes depend on assumed costs and unlimited inspection capacity. This independent project uses no NTN data and has no affiliation with NTN.

## SIM · What can be predicted at cycle end?

A simulated hard-turning line produces bearing rings. Only some bores are measured, and the results arrive late. Forge uses machine signals and measurements available when each cycle ends. Hidden simulator values are reserved for evaluation.

Training, validation, calibration and testing follow chronological order. Validation determines the model and alert thresholds. A separate calibration period determines prediction intervals. Coverage describes performance across parts and may fall under drift. The risk score ranks parts without claiming calibrated probabilities.

| Predictor | Mean absolute error on inspected parts (µm) |
|---|---|
| Wear trend | {cell(trend[mae])} |
| Selected tabular model | {cell(selected[mae])} |
| Convolutional network with context | {cell(cnn[mae])} |

The tabular model combines {m["tabular"]["retained"]["regressor"]} regression with a separate classifier. Its precision-recall area against simulated ground truth is {cell(selected["PR-AUC vérité"])}, with a block bootstrap interval of {selected["IC 95 % PR-AUC"]}. The monitoring system also raised {overall["épisodes alerte"]} alert episodes across {overall["cycles sans dérive"]} cycles outside injected drift periods.

## SIM · What happens when recommendations change production?

| Scenario | Current practice, cost per {denominator} parts | Forge, same unit |
|---|---|---|
| Demo | {base[0][unit]} | {costs[0][unit]} |
| Drift | {base[1][unit]} | {costs[1][unit]} |

A local HTTP benchmark including SQLite audit writes recorded a sequential median of {cell(latency["sequential"]["p50_ms"])} ms per cycle. It excludes measurement and event requests. Factory timing still needs validation.

## BOSCH · Anomaly detection on real milling signals

The later test period contains {bosch["anomalies"]} anomalous processes among {bosch["n"]} files. The isolation forest selected on validation achieved a precision-recall area of {bosch["PR-AUC"]} and a false alarm rate of {bosch["FA réalisées (seuil 1%)"]} at the stricter operating point. Brackets show file bootstrap intervals. Files from the same session may be correlated. The high false alarm rate limits transfer to new production periods. These labels describe vibration anomalies and cannot validate the SIM bore predictions.

Before a plant trial, verify part traceability, gauge delays, sensor coverage and inspection capacity. Agree on the cost of escaped defects with operators, then benchmark against local practice on held-out machines and shifts.
"""
    return {"REPORT.md": fr, "REPORT_EN.md": en, "MODEL_CARD.md": model_card(docs)}


def build(docs, check=False):
    changed = []
    for name, text in render(docs).items():
        path = docs / name
        expected = text.encode("utf-8")
        if not path.exists() or path.read_bytes() != expected:
            changed.append(name)
            if not check:
                path.write_bytes(expected)
    if check and changed:
        raise ValueError("Documents manquants ou périmés : " + ", ".join(changed))


def run(args):
    try:
        build(Path("docs"), args.check)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        print(f"forge report build : {error}", file=sys.stderr)
        return 1
    return 0


def register(commands):
    parser = commands.add_parser("build", help="générer les rapports techniques et la fiche modèle")
    parser.add_argument("--check", action="store_true", help="vérifier sans écrire")
    parser.set_defaults(func=run)
