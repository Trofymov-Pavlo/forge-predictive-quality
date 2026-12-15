"""forge replay --scenario ... --api ... --mode open|closed --speed 60x."""

import argparse
import math
import sys
from pathlib import Path

import httpx

from forge.config import load_scenario
from forge.replay import replay


def speed(value):
    factor = float(value.removesuffix("x"))
    if factor <= 0 or not math.isfinite(factor):
        raise argparse.ArgumentTypeError("facteur positif fini requis")
    return factor


def execute(args):
    try:
        scenario = load_scenario(args.scenario)
        with httpx.Client(base_url=args.api, timeout=30, trust_env=False) as client:
            report = replay(
                scenario, client, mode=args.mode, speed=args.speed, wait_ack=args.wait_ack
            )
        dest = (
            args.out
            or Path("artifacts/reports")
            / f"replay_{scenario.name}_{args.mode}_{report.config['run_id']}.json"
        )
        report.write(dest)
        print(dest, report.metrics["outcome"])
    except KeyboardInterrupt:
        print("Rejeu interrompu.", file=sys.stderr)
        return 130
    except (ValueError, OSError, httpx.HTTPError) as error:
        print(f"forge replay : {error}", file=sys.stderr)
        return 2
    return 0


def register(subparsers):
    parser = subparsers.add_parser("replay", help="rejeu de production SIM")
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--mode", choices=("open", "closed"), required=True)
    parser.add_argument("--speed", type=speed, default=60.0)
    parser.add_argument(
        "--wait-ack", action="store_true", help="attendre la réponse opérateur en mode fermé"
    )
    parser.add_argument("--out", type=Path)
    parser.set_defaults(func=execute)
