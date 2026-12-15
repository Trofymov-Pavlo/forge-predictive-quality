"""Reproducible C16 training, packaging and local registration."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import joblib
import yaml
from threadpoolctl import threadpool_limits

from forge.config import Strict, load_scenario
from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
from forge.decision.models import fit_models
from forge.decision.policy import DecisionParams
from forge.ingest.pipeline import ingest
from forge.models.tabular import load_train_config
from forge.monitoring.drift import DriftConfig
from forge.registry import ROOT, VERSION, Bundle, digest, identifier
from forge.sim.export import config_sha256, generate
from forge.sim.line import split_bounds


class PipelineConfig(Strict):
    scenario: Path
    history: Path
    tabular: Path
    decision_report: Path
    registry: Path = ROOT
    drift: DriftConfig | None = None


@contextmanager
def _prepare(history, scenario):
    history.parent.mkdir(parents=True, exist_ok=True)
    if not history.exists() or not any(history.iterdir()):
        with TemporaryDirectory(dir=history.parent) as temp:
            stage = Path(temp) / "simulation"
            generate(scenario, stage)
            try:
                stage.rename(history)
            except OSError:
                if not (history / "manifest.json").is_file():
                    raise
    manifest = json.loads((history / "manifest.json").read_text())
    if (
        manifest["source"] != "SIM"
        or manifest["config_sha256"] != config_sha256(scenario)
        or manifest["config"] != scenario.model_dump(mode="json")
        or manifest["seed"] != scenario.seed
        or manifest["splits"] != split_bounds(scenario)
    ):
        raise ValueError(f"{history} : scénario incompatible")
    hashes = {
        str(path.relative_to(history)): digest(path.read_bytes())
        for path in (history / "raw").rglob("*")
        if path.is_file()
    }
    if hashes != manifest["raw_files"]:
        raise ValueError("empreintes des exports bruts incompatibles")
    # Fit from an isolated ingestion so simultaneous runs never share writable partitions.
    with TemporaryDirectory(dir=history.parent) as temp:
        snapshot = Path(temp)
        (snapshot / "manifest.json").write_text(json.dumps(manifest))
        ingest(history / "raw", snapshot / "curated")
        yield manifest, snapshot


def _card(metadata):
    metrics = metadata["metrics"]
    return f"""# Forge · métrologie virtuelle · SIM

Scénario **{metadata["config"]["scenario"]["name"]}**, graine d'entraînement {metadata["seed"]}.
Code `{metadata["git_commit"]}`. Données simulées, sans affiliation ni données NTN.

Le modèle estime la cote à la fin du cycle. La décision utilise aussi un intervalle
conforme par machine, la détection d'anomalies et le suivi de dérive.

| Indicateur | Valeur |
|---|---|
| Régression retenue sur validation | {metrics["regressor"]} |
| MAE sur pièces mesurées de validation | {metrics["validation_mae_um"]:.4f} µm |
| Pièces mesurées de calibration | {metrics["calibration_parts"]} |
| Couverture cible | {metrics["target_coverage"]:.0%} |
| Seuil d'anomalie | {metrics["anomaly_threshold"]:.6g} |

Le score de non-conformité sert au classement. La couverture peut diminuer sous dérive.
Les paramètres de décision proviennent du rapport SIM `{metadata["decision_report"]}`.
Les coûts sont hypothétiques et les actions demandent une validation en atelier.
"""


def train(config_path: str | Path) -> Path:
    config = PipelineConfig.model_validate(yaml.safe_load(Path(config_path).read_text()))
    scenario = load_scenario(config.scenario)
    tabular = load_train_config(config.tabular)
    report_bytes = config.decision_report.read_bytes()
    report = ReportEnvelope.model_validate_json(report_bytes)
    if report.source != Source.SIM:
        raise ValueError("rapport de décision SIM requis")
    params = DecisionParams.model_validate(report.metrics["settings"]["forge"])
    drift = config.drift or DriftConfig(seed=tabular.seed)
    with _prepare(config.history, scenario) as (history, snapshot), threadpool_limits(limits=1):
        models = fit_models(snapshot, tabular, seed=tabular.seed, drift_config=drift)
    if models.quality.skipped_candidates:
        raise ValueError(
            "grille incomplète : augmenter time_budget_s pour un entraînement reproductible"
        )
    family = models.quality.regressor_name
    metadata = {
        "schema_version": VERSION,
        "source": "SIM",
        "created_at": datetime.now(UTC).isoformat(),
        "git_commit": current_git_commit(),
        "versions": collect_versions(),
        "seed": tabular.seed,
        "data_sha256": models.data_sha256,
        "simulator_version": history["simulator_version"],
        "raw_sha256": identifier(history["raw_files"]),
        "partitions": history["splits"],
        "decision_report": config.decision_report.name,
        "decision_report_sha256": digest(report_bytes),
        "config": {
            "scenario": history["config"],
            "tabular": {**tabular.model_dump(), "data": str(config.history)},
            "decision": params.model_dump(),
            "drift": drift.model_dump(mode="json"),
        },
        "metrics": {
            "regressor": family,
            "score_source": models.quality.score_source,
            "anomaly_method": models.anomaly.method,
            "conformal_quantiles_um": models.conformal.group_quantiles,
            "validation_mae_um": models.quality.validation_mae[family],
            "calibration_parts": len(models.conformal.scores),
            "target_coverage": models.conformal.coverage,
            "anomaly_threshold": models.anomaly_threshold,
        },
    }
    root = config.registry
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as temp:
        stage = Path(temp)
        joblib.dump(models, stage / "models.joblib", compress=3)
        (stage / "MODEL.md").write_text(_card(metadata))
        metadata["files"] = {p.name: digest(p.read_bytes()) for p in stage.iterdir()}
        name = identifier(metadata)
        package = stage / name
        package.mkdir()
        for filename in metadata["files"]:
            (stage / filename).rename(package / filename)
        (package / "manifest.json").write_text(
            json.dumps(dict(metadata, bundle_id=name), indent=2, ensure_ascii=False) + "\n"
        )
        Bundle.load(package)
        package.rename(root / name)
    return root / name
