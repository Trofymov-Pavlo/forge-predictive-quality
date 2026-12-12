"""``forge train anomaly --config <yaml>``: the configuration says which source."""

import sys
import time
from pathlib import Path

import yaml
from pydantic import ValidationError


def _run(args) -> int:
    from forge.anomaly import bosch, sim
    from forge.datasets.bosch import BoschError
    from forge.evaluation.reports import write_report

    started = time.perf_counter()
    try:
        document = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
        source = document.pop("source")
        name = f"anomaly_{source.lower()}"
        out = Path(args.out or f"artifacts/reports/{name}.json")
        models = Path(args.model_dir or out.parent.parent / "models" / name)
        if source == "BOSCH":
            config = bosch.BoschConfig.model_validate(document)
            report, detectors, scored = bosch.evaluate(config, args.data)
            for detector in detectors.values():
                if detector.name == "autoencoder":
                    detector.save(models)
                else:
                    detector.save(models / detector.method)
            models.mkdir(parents=True, exist_ok=True)
            scored.to_parquet(models / "scores.parquet", index=False)
            if args.figures:
                bosch.plot(scored, args.figures)
        elif source == "SIM":
            report, detector = sim.evaluate(sim.SimConfig.model_validate(document), args.data)
            detector.save(models)
        else:
            raise ValueError(f"source inconnue : {source}")
    except (OSError, KeyError, ValidationError, ValueError, BoschError) as error:
        print(f"forge train anomaly : {error}", file=sys.stderr)
        return 2
    write_report(report, out)
    print(f"{out} ({time.perf_counter() - started:.0f} s) ; artefacts : {models}")
    return 0


def register(subparsers):
    from forge.models.tabular import train_commands

    run = train_commands(subparsers).add_parser("anomaly", help="détection d'anomalies")
    run.add_argument("--config", required=True, help="configs/train/anomaly_*.yaml")
    run.add_argument(
        "--out", help="rapport JSON (défaut : artifacts/reports/anomaly_<source>.json)"
    )
    run.add_argument("--data", help="dossier des données ; remplace `data` de la configuration")
    run.add_argument("--model-dir", help="dossier des artefacts")
    run.add_argument("--figures", help="dossier des figures PNG (BOSCH ; extra dev)")
    run.set_defaults(func=_run)
