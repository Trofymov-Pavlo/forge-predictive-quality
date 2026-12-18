"""Export the SIM CNN separately from the immutable C18 decision bundle."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch

from forge.contracts import (
    ReportEnvelope,
    Source,
    collect_versions,
    current_git_commit,
    fingerprint,
)
from forge.evaluation.splits import bounds_from_manifest, temporal_split
from forge.features.build import _signals_by_cycle, build_features, load_tables
from forge.models.baselines import _data_sha256
from forge.models.cnn import PREDICTIONS, CNNQualityModel, _latency
from forge.registry import Bundle, digest, resolve
from forge.serving.onnx_backend import INPUTS, load_backend

OPSET = 18
LIMIT = 1e-4


def export(checkpoint, folder, bundle_id):
    import onnx

    model = CNNQualityModel.load(checkpoint)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(checkpoint / "cnn.pt", folder / "cnn.pt")
    samples = tuple(torch.zeros(2, 1, count) for _, count in model.config.windows.values())
    args = (*samples, torch.ones(2, 2), torch.zeros(2, len(model.context_columns) * 2))
    names = ["bore", "logit"]
    torch.onnx.export(
        model.network,
        args,
        folder / "cnn.onnx",
        opset_version=OPSET,
        dynamo=False,
        input_names=list(INPUTS),
        output_names=names,
        dynamic_axes={key: {0: "batch"} for key in (*INPUTS, *names)},
    )
    onnx.checker.check_model(str(folder / "cnn.onnx"))
    metadata = {
        "bundle_id": bundle_id,
        "quality": model.quality,
        "config": model.config.model_dump(),
        "context_columns": model.context_columns,
        "context_stats": model.context_stats,
        "signal_stats": model.signal_stats,
        "opset": OPSET,
        "sha256": {name: digest((folder / name).read_bytes()) for name in ("cnn.pt", "cnn.onnx")},
    }
    (folder / "metadata.json").write_text(json.dumps(metadata, allow_nan=False, indent=2) + "\n")
    return metadata


def parity(expected, actual):
    if expected.empty or not expected.cycle_id.equals(actual.cycle_id):
        raise ValueError("cycles de test absents ou désalignés")
    errors = {
        key: float(np.max(np.abs(expected[key].to_numpy() - actual[key].to_numpy())))
        for key in PREDICTIONS
    }
    if not all(np.isfinite(v) and v < LIMIT for v in errors.values()):
        raise ValueError(f"parité insuffisante : {errors}")
    return errors


def test_partition(data, bundle):
    manifest = json.loads((data / "manifest.json").read_bytes())
    tables = load_tables(data / "curated")
    history = _data_sha256(data, manifest)
    original = ReportEnvelope.read("docs/evidence/C11/cnn_demo.json")
    hashes = original.config["data_hashes"]
    if (
        original.source != Source.SIM
        or history != bundle.models.data_sha256
        or history != hashes["curated_tables_without_signals"]
        or fingerprint(tables["signals"], "signals") != hashes["signals"]
        or manifest["splits"] != original.partitions
    ):
        raise ValueError("données ou partitions incompatibles avec C11 et le paquet")
    features, _ = build_features(tables)
    mask = temporal_split(features.end_ts, bounds_from_manifest(manifest)).to_numpy() == "test"
    frame = features.loc[mask].copy()
    signals = _signals_by_cycle(tables["signals"])
    frame["signals"] = [signals.get(key, {}) for key in frame.cycle_id]
    return frame, original


def run(args):
    bundle = Bundle.load(resolve(args.bundle))
    frame, original = test_partition(args.data, bundle)
    target = Path("artifacts/onnx") / bundle.bundle_id
    target.parent.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(1)
    with TemporaryDirectory(dir=target.parent) as temp:
        folder = Path(temp)
        metadata = export(args.checkpoint, folder, bundle.bundle_id)
        if (
            metadata["quality"] != original.config["quality"]
            or metadata["config"]["seed"] != original.seed
        ):
            raise ValueError("checkpoint différent de la configuration C11")
        models = {name: load_backend(folder, name) for name in ("torch", "onnxruntime")}
        errors = parity(*(model.predict(frame) for model in models.values()))
        rows = []
        for name, model in models.items():
            latency = _latency(model, frame, original.metrics["latency"]["cycles"])
            file = "cnn.pt" if name == "torch" else "cnn.onnx"
            rows.append(
                {
                    "backend": name,
                    "octets": (folder / file).stat().st_size,
                    "p50_ms": latency["p50_ms"],
                    "p95_ms": latency["p95_ms"],
                    "écart cote max (µm)": 0 if name == "torch" else errors[PREDICTIONS[0]],
                    "écart score max": 0 if name == "torch" else errors[PREDICTIONS[1]],
                }
            )
        report = ReportEnvelope(
            source=Source.SIM,
            seed=original.seed,
            git_commit=current_git_commit(),
            versions=collect_versions(),
            data_sha256=original.data_sha256,
            config={
                "bundle_id": bundle.bundle_id,
                "opset": OPSET,
                "sha256": metadata["sha256"],
                "batch": "dynamic",
                "limit": LIMIT,
                "cpu": latency["cpu"],
                "threads": 1,
            },
            partitions=original.partitions,
            metrics={"table": rows, "test_cycles": len(frame), "latency_cycles": latency["cycles"]},
            limitations=[
                "SIM uniquement. CNN en observation, sans modification de la décision tabulaire. Le score reste non calibré.",
                "Latence CPU un cycle à la fois, normalisation et sortie incluses, hors calcul des variables, SQLite et HTTP.",
                "Le checkpoint PyTorch contient aussi les statistiques et l’historique. La taille ONNX ne comprend que le graphe et les poids.",
                "Le GBM reste sous scikit-learn. Une conversion avec skl2onnx demanderait une étude de parité distincte.",
            ],
        )
        target.mkdir(exist_ok=True)
        for file in ("cnn.pt", "cnn.onnx", "metadata.json"):
            (folder / file).replace(target / file)
        report.write(args.out)
        print(args.out, rows)


def register(subparsers):
    commands = subparsers.add_parser("export").add_subparsers(required=True)
    parser = commands.add_parser("onnx", help="CNN SIM en observation")
    parser.add_argument("--bundle", default="current")
    parser.add_argument("--data", type=Path, default=Path("data/sim/demo"))
    parser.add_argument("--checkpoint", type=Path, default=Path("artifacts/models/cnn_demo"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/reports/onnx_parity.json"))
    parser.set_defaults(func=run)
