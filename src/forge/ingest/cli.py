"""``forge ingest --raw <dir> --out <dir>``."""

import json
import sys

from forge.config import ConfigError


def _ingest(args) -> int:
    from forge.ingest.pipeline import ingest

    try:
        report = ingest(args.raw, args.out, args.mapping)
    except (ConfigError, FileNotFoundError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    metrics = report.metrics
    summary = {
        "source": report.source.value,
        "cycles": metrics["tables"]["cycles"],
        "measurements": metrics["tables"]["measurements"],
        "events": metrics["tables"]["events"],
        "rejected_by_reason": metrics["rejected_by_reason"],
        "seconds": metrics["elapsed_s"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    print(f"écrit dans {args.out} (data_quality.json, data_quality.md)")
    return 0


def register(subparsers):
    from forge.ingest.config import DEFAULT_MAPPING

    parser = subparsers.add_parser(
        "ingest", help="exports bruts -> tables curated + rapport qualité"
    )
    parser.add_argument("--raw", required=True, help="dossier raw/ (exports bruts)")
    parser.add_argument("--out", required=True, help="dossier curated/ de sortie")
    parser.add_argument("--mapping", default=str(DEFAULT_MAPPING), help="correspondances YAML")
    parser.set_defaults(func=_ingest)
