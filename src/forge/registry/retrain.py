"""SIM only. Run python -m forge.registry.retrain with the C18 demo bundle active."""

import hashlib
import json
from collections import defaultdict, deque

import numpy as np
from sklearn.linear_model import Ridge

from forge.config import Costs, load_scenario
from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
from forge.decision.evaluate import _mean_ci, comparison_table
from forge.decision.loop import Outcome, cost_breakdown, run_closed_loop
from forge.decision.policy import DRIFT_ALERT
from forge.decision.runs import ForgePolicy, _ForgeRun
from forge.models.conformal import conformity_state
from forge.registry import current_bundle

TRAIN = 64
HOLDOUT = 32
NAME = "Forge avec correction réentraînée"


class Shadow:
    """A machine-local residual regressor. Compare predictions made before label arrival."""

    def __init__(self, train=TRAIN, holdout=HOLDOUT):
        if train < 2 or holdout < 1:
            raise ValueError("fenêtres insuffisantes")
        self.recent = deque(maxlen=train)
        self.holdout = holdout
        self.pending = {}
        self.champion = self.candidate = None
        self.trials = self.promotions = 0
        self.errors = []
        self.since_fit = 0

    def predict(self, cycle, point, age):
        x = (point, age / 100)

        def correction(model):
            return (
                0.0
                if model is None
                else float(model.intercept_ + model.coef_[0] * x[0] + model.coef_[1] * x[1])
            )

        shift = correction(self.champion)
        trial = None if self.candidate is None else (self.trials, shift, correction(self.candidate))
        self.pending[cycle] = (x, trial)
        return shift

    def alert(self):
        if self.candidate is not None or self.since_fit < self.recent.maxlen:
            return
        x, y = zip(*self.recent, strict=True)
        self.candidate = Ridge(alpha=1.0).fit(x, y)
        self.trials += 1
        self.since_fit = 0
        self.errors.clear()

    def measure(self, cycle, value):
        sample = self.pending.pop(cycle, None)
        if sample is None or value is None or not np.isfinite(value):
            return
        x, trial = sample
        residual = value - x[0]
        self.recent.append((x, residual))
        self.since_fit += 1
        if self.candidate is None or trial is None or trial[0] != self.trials:
            return
        self.errors.append((abs(residual - trial[1]), abs(residual - trial[2])))
        if len(self.errors) == self.holdout:
            old, new = np.mean(self.errors, axis=0)
            if np.isfinite([old, new]).all() and new < old:
                self.champion = self.candidate
                self.promotions += 1
            self.candidate = None


class AdaptiveRun(_ForgeRun):
    def __init__(self, scenario, policy):
        super().__init__(scenario, policy)
        self.shadow = defaultdict(Shadow)

    def record_measurement(self, machine_id, measurement):
        super().record_measurement(machine_id, measurement)
        if measurement["gauge_status"] == "ok":
            self.shadow[machine_id].measure(measurement["cycle_id"], measurement["bore_dev_um"])

    def context(self, output, row, inference):
        shadow = self.shadow[output.machine_id]
        shift = shadow.predict(
            output.cycle["cycle_id"],
            inference["pred_bore_um"],
            self.memory(output.machine_id).parts_since_change,
        )
        if shift:
            inference = dict(inference)
            for key in ("pred_bore_um", "lo_um", "hi_um"):
                inference[key] += shift
            inference["state"] = str(
                conformity_state(inference["lo_um"], inference["hi_um"], self.models.tolerance_um)
            )
        result = super().context(output, row, inference)
        if result.drift_state == DRIFT_ALERT:
            shadow.alert()
        self.reasons["shadow_trials"] = sum(s.trials for s in self.shadow.values())
        self.reasons["shadow_promotions"] = sum(s.promotions for s in self.shadow.values())
        return result


class AdaptivePolicy(ForgePolicy):
    def new_run(self, scenario):
        return AdaptiveRun(scenario, self)


def evaluate():
    bundle = current_bundle()
    reference = ReportEnvelope.read("docs/evidence/C16/decision_drift.json")
    config = reference.config
    scenario = load_scenario("configs/scenarios/drift.yaml")

    def digest(seeds):
        return hashlib.sha256(
            json.dumps([bundle.models.data_sha256, scenario.model_dump_json(), seeds]).encode()
        ).hexdigest()

    if (
        reference.source != Source.SIM
        or digest(config["seeds"]) != reference.data_sha256
        or bundle.params.model_dump() != config["forge"]
    ):
        raise ValueError("historique, scénario ou politique C16 incompatibles")
    seeds = config["seeds"][:4]
    costs = Costs(**config["costs"])
    outcomes = {}
    for name in ("P0 pratique actuelle", "P1 SPC (EWMA)", "P2 Forge"):
        runs = {r["seed"]: Outcome(**r) for r in reference.metrics["runs"] if r["policy"] == name}
        outcomes[name] = [runs[s] for s in seeds]
    results = run_closed_loop(
        AdaptivePolicy(bundle.models, bundle.params, name=NAME), scenario, seeds
    )
    outcomes[NAME] = [r.outcome for r in results]
    diff = [
        cost_breakdown(new, costs)["per_1000_parts"] - cost_breakdown(old, costs)["per_1000_parts"]
        for new, old in zip(outcomes[NAME], outcomes["P2 Forge"], strict=True)
    ]
    return ReportEnvelope(
        source=Source.SIM,
        seed=seeds[0],
        git_commit=current_git_commit(),
        versions=collect_versions(),
        data_sha256=digest(seeds),
        config={
            "scenario": scenario.name,
            "bundle": bundle.bundle_id,
            "reference": reference.data_sha256,
            "costs": config["costs"],
            "train": TRAIN,
            "holdout": HOLDOUT,
            "ridge_alpha": 1.0,
        },
        partitions={
            "seeds": seeds,
            "protocol": "Mesures reçues par machine, validation sur les cycles prédits après ajustement.",
        },
        metrics={
            "table": comparison_table(outcomes, costs, config["n_boot"], seeds[0]),
            "delta_cost_per_1000": _mean_ci(diff, config["n_boot"], seeds[0]),
            "runs": [
                r.outcome.to_dict()
                | {
                    "trials": r.reasons.get("shadow_trials", 0),
                    "promotions": r.reasons.get("shadow_promotions", 0),
                }
                for r in results
            ],
        },
        limitations=[
            "SIM, gains ou pertes simulés sous hypothèses de coûts. Références C16 figées sur les mêmes graines.",
            "Seule la correction de cote est réentraînée sur l’écart prédit et l’âge de plaquette. Le classifieur reste figé. La largeur des intervalles est conservée sans garantie de couverture.",
            "Promotion locale en mémoire sur baisse stricte de MAE mesurée, sans garantie de gain économique. Le registre actif reste inchangé.",
            "Bootstrap par exécution, peu de graines. Les décisions influencent les pièces contrôlées.",
        ],
    )


if __name__ == "__main__":
    evaluate().write("docs/evidence/C28/retrain.json")
