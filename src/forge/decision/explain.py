"""French operator explanations for C16. Run with python -m forge.decision.explain."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from time import perf_counter_ns

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from forge.decision import policy as p
from forge.features.metadata import CONTEXT, FEATURE_GROUPS, LAGGED, SIGNAL

AGE = "parts_since_tool_change"
ENERGY = "energy_since_tool_change_kj"
WEAR = (AGE, ENERGY, "minutes_since_tool_change")
GROUPS = {
    "plaquette": WEAR,
    "réglages et contexte": tuple(k for k in FEATURE_GROUPS[CONTEXT] if k not in WEAR),
    "signal": FEATURE_GROUPS[SIGNAL],
    "mesures antérieures": FEATURE_GROUPS[LAGGED],
}


@dataclass(frozen=True)
class Reason:
    code: str
    text: str


def _number(value, digits=1):
    return "indisponible" if pd.isna(value) else f"{value:.{digits}f}".replace(".", ",")


def explain(decision: p.Decision | p.DecisionRecord, features: p.DecisionContext) -> list[Reason]:
    """Describe the actual rule triggers without recomputing thresholds."""
    c = features
    interval = (
        f"intervalle prévu [{_number(c.lo_um)} à {_number(c.hi_um)}] µm "
        f"pour une tolérance de ±{_number(c.tolerance_um)} µm"
    )
    messages = {
        p.ACCEPT: f"Pièce acceptée, {interval}.",
        p.DEGRADED: f"Signal indisponible ou dégradé ({c.signal_status}). Contrôler la pièce.",
        p.UNCERTAIN: f"Conformité incertaine, {interval}.",
        p.OUT_OF_TOLERANCE: f"Non-conformité probable, {interval}.",
        p.RISKY_PART: f"Score de risque élevé sur cette pièce ({_number(c.p_nonconforming, 4)}).",
        p.GAUGE_FAILED: "Rugosité ou circularité mesurée hors spécification sur cette plaquette.",
        p.RISKY_INSERT: f"Score moyen élevé sur les {c.risk_parts} dernières pièces ({_number(c.mean_risk, 4)}).",
        p.ANOMALY: f"Vibration ou puissance anormale sur {c.anomaly_hits} cycles récents.",
        p.TREND: f"La tendance de {_number(c.slope_um_per_part, 3)} µm par pièce mène hors tolérance.",
        p.END_OF_LIFE: f"Limite de durée de vie atteinte après {c.parts_since_change} pièces.",
        p.ANOMALY_AND_DRIFT: f"Dérive en alerte et forte anomalie (score {_number(c.anomaly_score, 3)}). Arrêt de {_number(decision.stop_minutes)} min.",
        p.OFF_CENTRE: f"Écart moyen prévu de {_number(c.centre_um)} µm. Corriger de {_number(decision.offset_delta_um)} µm.",
    }
    codes = decision.reasons or decision.actions
    return [Reason(code, messages.get(code, f"Motif à vérifier ({code}).")) for code in codes]


class LocalEffects:
    """One batch of counterfactual predictions, keeping the machine fixed."""

    def __init__(self, frame: pd.DataFrame, predict: Callable[[pd.DataFrame], np.ndarray]):
        train = frame.loc[frame["partition"] == "train"]
        if train.empty:
            raise ValueError("Partition train vide")
        self.predict = predict
        self.columns = [name for names in GROUPS.values() for name in names]
        self.reference = train[self.columns].median().to_dict()

    def contributions(self, row: Mapping) -> dict[str, float]:
        """Actual prediction minus prediction with one group at train medians, in µm."""
        actual = {k: row[k] for k in [*self.columns, "machine_id"]}
        batch = [actual]
        for names in GROUPS.values():
            batch.append({**actual, **{k: self.reference[k] for k in names}})
        values = np.asarray(self.predict(pd.DataFrame(batch)), dtype=float)
        return dict(zip(GROUPS, (values[0] - values[1:]).tolist(), strict=True))

    def describe(self, row: Mapping) -> list[Reason]:
        effects = self.contributions(row)
        group = max(effects, key=lambda g: abs(effects[g]))
        reasons = []
        if abs(effects[group]) >= 0.05:
            reasons.append(
                Reason(
                    "sensibilite",
                    f"Effet local le plus marqué pour le groupe « {group} » "
                    f"({_number(effects[group])} µm par rapport aux médianes d’entraînement, non causal).",
                )
            )
        if row[AGE] > self.reference[AGE] and effects["plaquette"] <= -0.1:
            energy = ""
            if (
                self.reference[ENERGY] > 0
                and not row["missing_signal_cycles_since_tool_change"]
                and pd.notna(row[ENERGY])
            ):
                energy = f", énergie cumulée de {_number(row[ENERGY] / self.reference[ENERGY])} × la médiane"
            reasons.append(
                Reason(
                    "usure_possible",
                    f"Usure possible après {row[AGE]:.0f} pièces{energy}. "
                    f"Effet local des indicateurs de plaquette sur la cote prévue de {_number(effects['plaquette'])} µm (non causal).",
                )
            )
        return reasons


def _wear_dominates(truth, setpoint, coefficient):
    """Compare absolute bore terms. Unobserved hardness, chips and noise remain grouped."""
    wear = truth["vb_mm"] * coefficient
    insert, thermal = truth["insert_offset_um"], truth["thermal_um"]
    residual = truth["true_bore_dev_um"] - setpoint - wear - insert - thermal
    return abs(wear) > max(map(abs, (setpoint, insert, thermal, residual)))


def evaluate(models, frame, cycles=1200, seed=3017):
    """Replay the beginning of a fresh SIM run, with the C16 default policy."""
    from forge.config import load_scenario
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
    from forge.decision.runs import ForgePolicy
    from forge.models.tabular import _importance
    from forge.sim.line import LineSimulator

    scenario = load_scenario("configs/scenarios/demo.yaml")
    sim = LineSimulator(scenario, seed)
    params = p.DecisionParams()
    run = ForgePolicy(models, params, keep_records=True).new_run(scenario)
    local = LocalEffects(frame, models.quality.predict_point)
    counts = {"dominante": [0, 0], "autre": [0, 0]}
    examples = {}
    timings = []
    actions = []
    with threadpool_limits(limits=1):
        for _ in range(cycles):
            [output] = sim.step(actions)
            visible = replace(output, truth={})
            row = run.observe(visible)
            actions = run.act(visible, row, models.infer([row])[0])
            record = run.records[-1]
            context = p.DecisionContext(
                cycle_id=record.cycle_id,
                machine_id=record.machine_id,
                part_id=record.part_id,
                end_ts=record.decided_at,
                **record.inputs,
            )
            start = perf_counter_ns()
            reasons = explain(record, context) + local.describe(row)
            timings.append((perf_counter_ns() - start) / 1e6)
            cited = any(r.code == "usure_possible" for r in reasons)
            dominant = _wear_dominates(
                output.truth,
                output.cycle["setpoint_offset_um"],
                scenario.physics.wear.bore_um_per_mm,
            )
            bucket = counts["dominante" if dominant else "autre"]
            bucket[0] += 1
            bucket[1] += int(cited)
            key = ", ".join(record.actions) + (" (usure)" if cited else "")
            examples.setdefault(
                key, dict(cycle_id=record.cycle_id, phrases=[r.text for r in reasons])
            )
        importance = _importance(frame, models.quality)
    return ReportEnvelope(
        source=Source.SIM,
        seed=seed,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        data_sha256=models.data_sha256,
        config=dict(
            scenario=scenario.name,
            cycles=cycles,
            policy=params.model_dump(),
            training="configs/train/tabular.yaml",
            history="data/sim/demo",
            mention="Rang supérieur à la médiane train et effet local de la plaquette ≤ −0,1 µm.",
        ),
        partitions=dict(
            reference="train", importance="validation", concordance="rejeu indépendant"
        ),
        metrics=dict(
            importance_non_causale=importance,
            exemples=examples,
            latence_ms=dict(
                moyenne=np.mean(timings), p95=np.percentile(timings, 95), maximum=max(timings)
            ),
            usure={
                k: dict(cycles=n, mentions=m, taux=m / n if n else None)
                for k, (n, m) in counts.items()
            },
        ),
        limitations=[
            "SIM uniquement, une graine. Usure dominante si son effet absolu sur la cote dépasse séparément réglage, décalage de plaquette, thermique et résidu (dureté, ébréchure et bruit réunis).",
            "Indicateurs non causaux. Les substitutions de groupes peuvent produire des combinaisons rares. Les effets ne sont pas additifs.",
            "Temps de formulation et de calcul des effets locaux sur un fil, hors décision et entraînement.",
        ],
    )


if __name__ == "__main__":
    from forge.decision.models import fit_models, load_history
    from forge.models.tabular import load_train_config

    config = load_train_config("configs/train/tabular.yaml")
    models = fit_models(config.data, config)
    frame, _, _ = load_history(config.data)
    evaluate(models, frame).write("docs/evidence/C17/explanations.json")
