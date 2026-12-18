"""Generate the local API reference from FastAPI's OpenAPI schema."""

from pathlib import Path

from forge.serving.api import create_app


def describe(schema):
    if "anyOf" in schema:
        return " ou ".join(map(describe, schema["anyOf"]))
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "enum" in schema:
        return ", ".join(schema["enum"])
    if "items" in schema:
        return f"liste de {describe(schema['items'])}"
    return schema.get("format", schema.get("type", "objet"))


def render():
    spec = create_app(None).openapi()
    lines = [
        "# API Forge · qualité prédictive SIM",
        "",
        "Généré par `uv run python -m forge.serving.doc` depuis OpenAPI.",
        "",
        "Service local sans authentification. Démarrer un seul processus avec "
        "`uv run uvicorn forge.serving.api:app --host 127.0.0.1 --port 8000`.",
        "Chaque démarrage crée une session en mémoire et charge le paquet actif. "
        "Le journal SQLite en ajout seul se trouve dans `artifacts/audit.sqlite`.",
        "",
        "Envoyer les messages par machine dans l’ordre UTC. À instant égal, envoyer "
        "les mesures, puis le cycle terminé, puis les événements. Une mesure doit référencer "
        "un cycle et une pièce de la session. Une décision accepte un seul acquittement.",
        "",
        "Les voies utilisent les fréquences du scénario actif. Une voie absente ou nulle "
        "entraîne le statut `missing` et un contrôle. Les variables indisponibles valent `null`. "
        "La réponse contient les estimations dans `decision.inputs` et les actions et motifs "
        "dans `decision.actions` et `decision.reasons`. La latence interne exclut le journal et le transport.",
        "",
        "Le rejeu envoie les en-têtes `X-Forge-Run` (UUID) et `X-Forge-Sequence` "
        "(entier à partir de zéro). Une répétition identique retrouve la réponse enregistrée. "
        "Un contenu différent pour le même numéro ou une rupture de séquence donne 409. "
        "Après redémarrage, utiliser le même paquet et le même fichier SQLite.",
        "",
        "Pour une décision, GET sur la route d’acquittement renvoie `accepted: null` "
        "pendant l’attente, puis la réponse booléenne et le nom de l’opérateur.",
        "",
        "| Route | Entrée | Réponse | Codes |",
        "|---|---|---|---|",
    ]
    for path, methods in spec["paths"].items():
        for method, operation in methods.items():
            responses = operation["responses"]
            body = operation.get("requestBody", {}).get("content", {}).get("application/json", {})
            output = responses["200"]["content"]["application/json"]["schema"]
            lines.append(
                f"| `{method.upper()} {path}` | {describe(body['schema']) if body else '—'} | {describe(output)} | {', '.join(responses)} |"
            )
    lines.extend(
        [
            "",
            "Une requête invalide reçoit 422, un conflit d’ordre ou un doublon 409, une décision inconnue 404 et un modèle indisponible 503.",
        ]
    )
    for name, schema in spec["components"]["schemas"].items():
        if name in ("HTTPValidationError", "ValidationError"):
            continue
        lines.extend(
            [
                "",
                f"## {name}",
                "",
                "| Champ | Type | Obligatoire | Contraintes |",
                "|---|---|---|---|",
            ]
        )
        for field, info in schema["properties"].items():
            required = "oui" if field in schema.get("required", []) else "non"
            bounds = [
                f"{k} {v}"
                for part in [info, *info.get("anyOf", [])]
                for k, v in part.items()
                if k
                in {
                    "minimum",
                    "maximum",
                    "exclusiveMinimum",
                    "minItems",
                    "maxItems",
                    "minLength",
                    "maxLength",
                }
            ]
            lines.append(f"| `{field}` | {describe(info)} | {required} | {', '.join(bounds)} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    Path("docs/API.md").write_text(render(), encoding="utf-8")
