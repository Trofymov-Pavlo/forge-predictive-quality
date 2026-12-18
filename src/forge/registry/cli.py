"""Register the pipeline alongside the existing training subcommands."""

import json
import sys
import time
from pathlib import Path

import yaml

from forge.registry import IDENTIFIER, ROOT, Bundle, promote, resolve, verified
from forge.registry.train import train


def _run(args):
    try:
        if args.command == "train":
            if not args.config:
                raise ValueError("indiquer --config ou une sous-commande d'entraînement")
            started = time.perf_counter()
            path = train(args.config)
            print(f"{path} ({time.perf_counter() - started:.1f} s)")
            return 0
        root = args.root
        if args.action == "list":
            if root.exists():
                for path in sorted(root.iterdir()):
                    if path.is_dir() and IDENTIFIER.fullmatch(path.name):
                        print(path.name)
            return 0
        path = resolve(args.name, root)
        if args.action == "show":
            print(json.dumps(verified(path)[0], indent=2, ensure_ascii=False))
        elif args.action == "promote":
            promote(path.name, root)
            print(f"current → {path.name}")
        else:
            Bundle.load(path)
            print(f"{path.name} vérifié")
    except (OSError, ValueError, KeyError, yaml.YAMLError) as error:
        print(f"forge {args.command} : {error}", file=sys.stderr)
        return 2
    return 0


def register(subparsers):
    training = subparsers.choices["train"]
    training.train_commands.required = False
    training.add_argument("--config", help="pipeline complet (configs/train/demo.yaml)")
    training.set_defaults(func=_run)
    registry = subparsers.add_parser("registry", help="registre local des modèles SIM")
    registry.add_argument("--root", type=Path, default=ROOT)
    commands = registry.add_subparsers(dest="action", required=True)
    for action in ("list", "show", "verify", "promote"):
        command = commands.add_parser(action)
        if action != "list":
            command.add_argument("name", help="identifiant du paquet ou current")
        command.set_defaults(func=_run)
