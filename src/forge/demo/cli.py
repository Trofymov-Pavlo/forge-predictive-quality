"""forge demo : prepare the SIM bundle once, then serve API, dashboard and replay."""

import subprocess
import sys
import time
from pathlib import Path

import httpx

from forge.registry import IDENTIFIER, ROOT, promote, resolve
from forge.registry.train import train

CONFIG = "configs/train/demo.yaml"


def prepare(root: Path = ROOT, config: str = CONFIG) -> str:
    """Return the id of the promoted bundle, training one only if none exists."""
    current = root / "current"
    if current.is_file():
        return resolve("current", root).name
    bundles = (
        sorted(p for p in root.iterdir() if p.is_dir() and IDENTIFIER.fullmatch(p.name))
        if root.exists()
        else []
    )
    name = bundles[-1].name if bundles else train(config).name
    promote(name, root)
    return name


def wait_healthy(url: str, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}/health", timeout=2, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"le service {url} ne répond pas")


def run(args):
    try:
        bundle = prepare()
        print(f"paquet actif : {bundle}", flush=True)
        if args.prepare_only:
            return 0
        api = f"http://127.0.0.1:{args.api_port}"
        children = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "forge.serving.api:app",
                    "--host",
                    args.host,
                    "--port",
                    str(args.api_port),
                ]
            ),
        ]
        try:
            wait_healthy(api)
            children.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "streamlit",
                        "run",
                        "dashboard/app.py",
                        "--server.headless",
                        "true",
                        "--server.address",
                        args.host,
                        "--server.port",
                        str(args.dashboard_port),
                    ]
                )
            )
            print(f"tableau de bord : http://localhost:{args.dashboard_port}", flush=True)
            replay = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "forge.cli",
                    "replay",
                    "--scenario",
                    "configs/scenarios/demo.yaml",
                    "--api",
                    api,
                    "--mode",
                    "closed",
                    "--speed",
                    args.speed,
                ]
            )
            print(f"rejeu terminé (code {replay.returncode}) ; Ctrl-C pour arrêter", flush=True)
            for child in children:
                child.wait()
        except KeyboardInterrupt:
            pass
        finally:
            for child in children:
                child.terminate()
    except (OSError, ValueError, TimeoutError) as error:
        print(f"forge demo : {error}", file=sys.stderr)
        return 2
    return 0


def register(subparsers):
    parser = subparsers.add_parser("demo", help="démonstration SIM locale en une commande")
    parser.add_argument(
        "--prepare-only", action="store_true", help="entraîner et activer le paquet puis quitter"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--dashboard-port", type=int, default=8501)
    parser.add_argument("--speed", default="600x")
    parser.set_defaults(func=run)
