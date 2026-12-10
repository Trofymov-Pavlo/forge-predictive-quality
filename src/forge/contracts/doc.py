"""Render docs/DATA_CONTRACT.md from the table contracts."""

from forge.contracts.schema import DTYPES, SCHEMA_VERSION, TABLES


def _bounds(column) -> str:
    if column.enum:
        return ", ".join(f"`{value}`" for value in column.enum)
    if column.min is None and column.max is None:
        return ""
    low = "−∞" if column.min is None else f"{column.min:g}"
    high = "+∞" if column.max is None else f"{column.max:g}"
    return f"[{low}, {high}]"


def render() -> str:
    lines = [
        "# Contrat des données curated",
        "",
        "<!-- Généré par `uv run forge contracts doc` depuis src/forge/contracts/schema.py. "
        "Ne pas modifier à la main. -->",
        "",
        f"Version du schéma : {SCHEMA_VERSION}. Horodatages `timestamp[us, UTC]` : un horodatage "
        "sans fuseau ou dans un autre fuseau est refusé. Colonnes inconnues refusées. "
        "NaN interdit hors colonnes nullables.",
    ]
    for table in TABLES.values():
        lines += ["", f"## {table.name}", "", table.description, ""]
        lines.append(f"Clé : `{', '.join(table.key)}`.")
        if table.unique:
            lines.append(f"Uniques : {', '.join(f'`{c}`' for c in table.unique)}.")
        for before, after in table.ordered_pairs:
            lines.append(f"Contrainte : `{before} ≤ {after}`.")
        if table.sim_only:
            lines.append(
                "SIM seulement. Ses colonnes de valeur n'apparaissent dans aucune autre table."
            )
        lines += [
            "",
            "| Colonne | Type Arrow | Unité | Nullable | Domaine | Description |",
            "|---|---|---|---|---|---|",
        ]
        for c in table.columns:
            lines.append(
                f"| {c.name} | `{DTYPES[c.dtype]}` | {c.unit} | {'oui' if c.nullable else 'non'} "
                f"| {_bounds(c)} | {c.description} |"
            )
    return "\n".join(lines) + "\n"
