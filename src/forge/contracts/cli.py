"""``forge contracts doc [--check]``: generate or check docs/DATA_CONTRACT.md."""

import sys
from pathlib import Path

from forge.contracts.doc import render

DEFAULT_OUTPUT = Path("docs/DATA_CONTRACT.md")


def _doc(args) -> int:
    content = render()
    path = Path(args.output)
    if args.check:
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current != content:
            print(f"{path} n'est pas à jour : lancer `forge contracts doc`", file=sys.stderr)
            return 1
        print(f"{path} à jour")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"{path} écrit")
    return 0


def register(subparsers):
    parser = subparsers.add_parser("contracts", help="contrats des tables")
    commands = parser.add_subparsers(dest="contracts_command", metavar="<action>", required=True)
    doc = commands.add_parser("doc", help="générer docs/DATA_CONTRACT.md")
    doc.add_argument("--check", action="store_true", help="échouer si le fichier diffère")
    doc.add_argument("--output", default=str(DEFAULT_OUTPUT))
    doc.set_defaults(func=_doc)
