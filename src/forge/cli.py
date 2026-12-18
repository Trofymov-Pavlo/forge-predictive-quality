"""Command-line entry point ``forge``.

Registration convention
-----------------------
Each module that offers commands exposes ``register(subparsers)`` in
``forge/<module>/cli.py``. That function adds one sub-parser (for example
``datasets``) and sets ``func`` on every leaf parser::

    def register(subparsers):
        parser = subparsers.add_parser("datasets", help="...")
        parser.set_defaults(func=run)

A card adds exactly one line to ``REGISTRARS`` below, the dotted path of its
``cli`` module. Imports are lazy, so ``forge --version`` stays fast and a broken
module does not break the others' commands.
"""

import argparse
import importlib
import sys

from forge import __version__

REGISTRARS: list[str] = [
    "forge.contracts.cli",
    "forge.sim.cli",
    "forge.ingest.cli",
    "forge.evaluation.cli",
    "forge.features.cli",
    "forge.models.baselines",
    "forge.models.tabular",
    "forge.models.cnn",
    "forge.models.wear",
    "forge.models.export_onnx",
    "forge.models.conformal",
    "forge.monitoring.drift",
    "forge.datasets.cli",
    "forge.anomaly.cli",
    "forge.decision.evaluate",
    "forge.registry.cli",
    "forge.replay.cli",
    "forge.demo.cli",
]


def build_parser(registrars=REGISTRARS):
    parser = argparse.ArgumentParser(
        prog="forge", description="Qualité prédictive des cycles d'usinage."
    )
    parser.add_argument("--version", action="version", version=f"forge {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<commande>")
    for dotted in registrars:
        importlib.import_module(dotted).register(subparsers)
    return parser


def main(argv=None, registrars=REGISTRARS):
    parser = build_parser(registrars)
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0 if args.command is None else 2
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
