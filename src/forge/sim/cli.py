"""``forge sim generate --scenario <yaml> --out <dir>``."""

import json
import sys
from pathlib import Path

from forge.config import ConfigError, load_scenario


def _generate(args) -> int:
    from forge.sim.export import generate

    try:
        scenario = load_scenario(args.scenario)
        manifest = generate(scenario, Path(args.out), seed=args.seed)
    except (ConfigError, FileExistsError) as error:
        print(error, file=sys.stderr)
        return 2
    summary = {
        "source": manifest["source"],
        "scenario": manifest["scenario"],
        "seed": manifest["seed"],
        "cycles": manifest["counts"]["cycles"],
        "nonconforming_rate": round(manifest["quality"]["nonconforming_rate"], 4),
        "size_mb": round(manifest["sizes_bytes"]["total"] / 1e6, 1),
        "seconds": manifest["timings_s"]["total"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    print(f"écrit dans {args.out} (manifest.json)")
    return 0


def register(subparsers):
    parser = subparsers.add_parser("sim", help="simulateur de ligne (source SIM)")
    commands = parser.add_subparsers(dest="sim_command", metavar="<action>", required=True)
    generate = commands.add_parser("generate", help="générer raw/, reference/, truth/, manifest")
    generate.add_argument("--scenario", required=True, help="fichier YAML du scénario")
    generate.add_argument("--out", required=True, help="dossier de sortie, neuf")
    generate.add_argument("--seed", type=int, default=None, help="remplace la graine du scénario")
    generate.set_defaults(func=_generate)
