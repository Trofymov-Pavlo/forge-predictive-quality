"""``forge features build`` and ``forge features doc``."""

import sys
import time
from pathlib import Path

BEGIN, END = "<!-- BEGIN GENERATED: forge features doc -->", "<!-- END GENERATED -->"
DOC = Path("docs/FEATURES.md")


def _build(args) -> int:
    from forge.features.build import build_features

    started = time.perf_counter()
    try:
        features, metadata = build_features(args.data)
    except FileNotFoundError as error:
        print(f"{args.data}: {error}", file=sys.stderr)
        return 2
    elapsed = time.perf_counter() - started
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    features.to_parquet(out, index=False)
    metadata.to_frame().to_csv(out.with_suffix(".metadata.csv"), index=False)
    print(f"{len(features)} cycles, {len(metadata)} variables -> {out} ({elapsed:.1f} s)")
    return 0


def render(text: str) -> str:
    from forge.features.metadata import FeatureMetadata

    if BEGIN not in text or END not in text:
        raise ValueError(f"marqueurs {BEGIN} / {END} absents")
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{BEGIN}\n\n{FeatureMetadata().to_markdown()}\n{END}{tail}"


def _doc(args) -> int:
    path = Path(args.path)
    current = path.read_text(encoding="utf-8")
    expected = render(current)
    if args.check:
        if current != expected:
            print(f"{path} n'est pas à jour : lancer forge features doc", file=sys.stderr)
            return 1
        return 0
    path.write_text(expected, encoding="utf-8")
    return 0


def register(subparsers):
    parser = subparsers.add_parser("features", help="variables physiques par cycle")
    commands = parser.add_subparsers(dest="features_command", metavar="<action>", required=True)
    build = commands.add_parser("build", help="une ligne de variables par cycle")
    build.add_argument("--data", required=True, help="dossier curated/ (ou reference/)")
    build.add_argument("--out", required=True, help="fichier Parquet de sortie")
    build.set_defaults(func=_build)
    doc = commands.add_parser("doc", help="régénère le tableau de docs/FEATURES.md")
    doc.add_argument("--path", default=str(DOC))
    doc.add_argument("--check", action="store_true", help="échoue si le fichier n'est pas à jour")
    doc.set_defaults(func=_doc)
