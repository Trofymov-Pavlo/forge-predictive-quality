"""Tune the policies on tuning seeds, compare them on other seeds, write the report. Source: SIM.

``forge decide evaluate --scenario <yaml> --seeds N --out report.json``:

1. fit the models on the history run (``models.fit_models``);
2. tune every policy that has parameters on the tuning scenario and seeds, to
   the lowest mean hypothetical cost per 1000 parts (or reuse the parameters of
   an earlier report with ``--params``);
3. run every policy on the evaluation seeds of the given scenario;
4. report costs with bootstrap intervals over runs, paired differences against
   Forge, and the sensitivity of the ranking to each unit cost.

Every gain is **simulated under hypothetical costs**.
"""

import hashlib
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import yaml
from joblib import Parallel, delayed
from pydantic import Field, model_validator

from forge.config import Costs, Scenario, Strict, load_costs, load_scenario
from forge.decision.loop import COST_ITEMS, Outcome, cost_breakdown, run_closed_loop
from forge.decision.models import ForgeModels, fit_models, load_history
from forge.decision.policy import DecisionParams
from forge.decision.runs import ForgePolicy, Policy, PracticePolicy, SpcPolicy
from forge.evaluation.metrics import block_bootstrap_ci
from forge.models.baselines import TARGET
from forge.monitoring.spc import phase_one

PRACTICE = "P0 pratique actuelle"
PRACTICE_TUNED = "P0 réglée"
INSPECT_ALL = "P0 + contrôle 100 %"
INSPECT_ALL_TUNED = "P0 réglée + contrôle 100 %"
SPC = "P1 SPC (EWMA)"
FORGE = "P2 Forge"

GAINS = "Gains simulés sous hypothèses de coûts : aucun gain industriel n'est revendiqué."


class Tuning(Strict):
    scenario: str
    seeds: list[int] = Field(min_length=1)
    passes: int = Field(default=2, ge=1)


class Evaluation(Strict):
    first_seed: int


class DecisionConfig(Strict):
    history: str
    train_config: str
    costs: str
    tuning: Tuning
    evaluation: Evaluation
    n_boot: int = Field(default=1000, gt=0)
    forge_start: dict = Field(default_factory=dict)
    forge_grid: dict[str, list]
    tool_life_grid: list[int] = Field(min_length=1)
    spc_limit_grid: list[float] = Field(min_length=1)
    sensitivity_multipliers: list[float] = Field(min_length=1)

    @model_validator(mode="after")
    def _known_parameters(self):
        unknown = (set(self.forge_grid) | set(self.forge_start)) - set(DecisionParams.model_fields)
        if unknown:
            raise ValueError(f"paramètres de décision inconnus : {sorted(unknown)}")
        return self


def load_decision_config(path: str | Path) -> DecisionConfig:
    return DecisionConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def evaluation_seeds(config: DecisionConfig, count: int) -> list[int]:
    return list(range(config.evaluation.first_seed, config.evaluation.first_seed + count))


def check_seeds(tuning: Sequence[int], evaluated: Sequence[int]) -> None:
    """Parameters are never tuned on the seeds they are judged on."""
    common = sorted(set(tuning) & set(evaluated))
    if common:
        raise ValueError(f"graines de réglage et d'évaluation confondues : {common}")


# ====================================================================== tuning


def _mean_cost(results, costs: Costs) -> float:
    return float(np.mean([cost_breakdown(r.outcome, costs)["per_1000_parts"] for r in results]))


def _score(policy: Policy, scenario: Scenario, seeds, costs: Costs) -> float:
    return _mean_cost(run_closed_loop(policy, scenario, seeds), costs)


def _scores(policies, scenario, seeds, costs, n_jobs) -> list[float]:
    """Cost of each candidate policy, candidates side by side."""
    if n_jobs == 1 or len(policies) == 1:
        return [_score(p, scenario, seeds, costs) for p in policies]
    return Parallel(n_jobs=n_jobs)(delayed(_score)(p, scenario, seeds, costs) for p in policies)


def tune_one(name, values, make, scenario, seeds, costs, n_jobs, log) -> object:
    """Best of ``values`` for one reference policy (first on ties)."""
    scores = _scores([make(v) for v in values], scenario, seeds, costs, n_jobs)
    log += [
        {"politique": name, "passe": 1, "réglage": str(v), "coût /1000 pièces": s}
        for v, s in zip(values, scores, strict=True)
    ]
    return values[int(np.argmin(scores))]


def tune_forge(models, config, scenario, seeds, costs, n_jobs, log) -> DecisionParams:
    """Coordinate descent over ``forge_grid``; a value is kept only if it costs strictly less."""
    best = DecisionParams(**config.forge_start)
    seen: dict[str, float] = {}

    def key(params):
        return params.model_dump_json()

    def evaluate(candidates, passage, parameter):
        new = list({key(c): c for c in candidates if key(c) not in seen}.values())
        policies = [ForgePolicy(models, params) for params in new]
        for params, score in zip(
            new, _scores(policies, scenario, seeds, costs, n_jobs), strict=True
        ):
            seen[key(params)] = score
            value = getattr(params, parameter) if parameter else "départ"
            log.append(
                {
                    "politique": FORGE,
                    "passe": passage,
                    "réglage": f"{parameter or 'paramètres'}={value}",
                    "coût /1000 pièces": score,
                }
            )

    evaluate([best], 0, None)
    for passage in range(1, config.tuning.passes + 1):
        for parameter, values in config.forge_grid.items():
            candidates = [
                DecisionParams(**{**best.model_dump(), parameter: value}) for value in values
            ]
            evaluate(candidates, passage, parameter)
            winner = min(candidates, key=lambda c: seen[key(c)])
            if seen[key(winner)] < seen[key(best)]:
                best = winner
    return best


def history_phases(history: str | Path) -> dict:
    """SPC phase I per machine from the measured parts of the history's train partition."""
    frame, _, _ = load_history(history)
    train = frame[(frame["partition"] == "train") & frame[TARGET].notna()].sort_values("end_ts")
    return {machine: phase_one(group[TARGET]) for machine, group in train.groupby("machine_id")}


def tune(models: ForgeModels, config: DecisionConfig, phases, costs, n_jobs=1) -> dict:
    """Tuned settings of every policy, with the log of what was tried."""
    scenario, seeds = load_scenario(config.tuning.scenario), list(config.tuning.seeds)
    log: list = []
    reference = (scenario, seeds, costs, n_jobs, log)
    tool_life = tune_one(
        PRACTICE_TUNED,
        config.tool_life_grid,
        lambda v: PracticePolicy(tool_life=v),
        *reference,
    )
    tool_life_all = tune_one(
        INSPECT_ALL_TUNED,
        config.tool_life_grid,
        lambda v: PracticePolicy(tool_life=v, inspect_all=True),
        *reference,
    )
    limit = tune_one(SPC, config.spc_limit_grid, lambda v: SpcPolicy(phases, v), *reference)
    params = tune_forge(models, config, scenario, seeds, costs, n_jobs, log)
    return {
        "tool_life": tool_life,
        "tool_life_inspect_all": tool_life_all,
        "spc_limit": limit,
        "forge": params.model_dump(),
        "seeds": seeds,
        "scenario": scenario.name,
        "log": log,
    }


def policies(models: ForgeModels, phases, settings: dict) -> list[Policy]:
    return [
        PracticePolicy(name=PRACTICE),
        PracticePolicy(name=PRACTICE_TUNED, tool_life=settings["tool_life"]),
        PracticePolicy(name=INSPECT_ALL, inspect_all=True),
        PracticePolicy(
            name=INSPECT_ALL_TUNED,
            tool_life=settings["tool_life_inspect_all"],
            inspect_all=True,
        ),
        SpcPolicy(phases, settings["spc_limit"], name=SPC),
        ForgePolicy(models, DecisionParams(**settings["forge"]), name=FORGE),
    ]


# ====================================================================== tables


def _mean_ci(values, n_boot, seed) -> dict:
    values = np.asarray(values, dtype=float)
    blocks = np.arange(values.size)  # one block per run
    return block_bootstrap_ci(
        lambda v: float(np.mean(v)), {"v": values}, blocks, n_boot=n_boot, seed=seed
    )


def _interval(ci, digits=0) -> str:
    return f"[{ci['low']:.{digits}f} ; {ci['high']:.{digits}f}]"


def per_thousand(outcomes: Sequence[Outcome], count: str) -> float:
    return float(np.mean([1000.0 * getattr(o, count) / o.parts for o in outcomes]))


def comparison_table(outcomes: dict, costs: Costs, n_boot: int, seed: int) -> list[dict]:
    rows = []
    for name, runs in outcomes.items():
        breakdowns = [cost_breakdown(o, costs) for o in runs]
        ci = _mean_ci([b["per_1000_parts"] for b in breakdowns], n_boot, seed)
        mean = {
            field: float(np.mean([getattr(o, field) for o in runs]))
            for field in ("parts", "tool_changes", "offset_corrections", "stops", "stop_minutes")
        }
        rows.append(
            {
                "politique": name,
                "coût /1000 pièces": round(ci["estimate"]),
                "IC 95 %": _interval(ci),
                "coût total": round(float(np.mean([b["total"] for b in breakdowns]))),
                "pièces": round(mean["parts"]),
                "NC produites /1000": round(per_thousand(runs, "nonconforming_produced"), 2),
                "NC livrées /1000": round(per_thousand(runs, "nonconforming_delivered"), 2),
                "rebuts /1000": round(per_thousand(runs, "scrapped"), 2),
                "contrôles ajoutés /1000": round(per_thousand(runs, "inspections_extra"), 1),
                "plaquettes": round(mean["tool_changes"], 1),
                "corrections": round(mean["offset_corrections"], 1),
                "arrêts": round(mean["stops"], 1),
                "arrêt (min)": round(mean["stop_minutes"]),
            }
        )
    return rows


def paired_table(outcomes: dict, costs: Costs, n_boot: int, seed: int) -> list[dict]:
    """Forge minus each other policy, run by run (same seed, common random numbers)."""
    forge = np.asarray([cost_breakdown(o, costs)["per_1000_parts"] for o in outcomes[FORGE]])
    rows = []
    for name, runs in outcomes.items():
        if name == FORGE:
            continue
        other = np.asarray([cost_breakdown(o, costs)["per_1000_parts"] for o in runs])
        ci = _mean_ci(forge - other, n_boot, seed)
        rows.append(
            {
                "comparaison": f"{FORGE} − {name}",
                "Δ coût /1000 pièces": round(ci["estimate"]),
                "IC 95 %": _interval(ci),
                "graines où Forge coûte moins": f"{int((forge < other).sum())}/{forge.size}",
            }
        )
    return rows


def sensitivity_table(outcomes: dict, costs: Costs, multipliers: Sequence[float]) -> list[dict]:
    """One unit cost multiplied at a time; the policies and their settings stay the same."""
    rows = []
    for item, _ in COST_ITEMS:
        for factor in multipliers:
            changed = costs.model_copy(update={item: getattr(costs, item) * factor})
            means = {
                name: float(np.mean([cost_breakdown(o, changed)["per_1000_parts"] for o in runs]))
                for name, runs in outcomes.items()
            }
            best = min((n for n in means if n != FORGE), key=means.get)
            rows.append(
                {
                    "coût modifié": item,
                    "facteur": factor,
                    "coût unitaire": getattr(changed, item),
                    "Forge /1000": round(means[FORGE]),
                    "meilleure référence": best,
                    "référence /1000": round(means[best]),
                    "Δ Forge − référence": round(means[FORGE] - means[best]),
                    "Forge meilleur": "oui" if means[FORGE] < means[best] else "non",
                }
            )
    return rows


def breakeven(sensitivity: Sequence[dict]) -> list[dict]:
    """For each unit cost, the factors at which Forge stops being the cheapest."""
    rows = []
    for item, _ in COST_ITEMS:
        lines = [r for r in sensitivity if r["coût modifié"] == item]
        lost = [r for r in lines if r["Forge meilleur"] == "non"]
        rows.append(
            {
                "coût modifié": item,
                "facteurs essayés": ", ".join(f"{r['facteur']:g}" for r in lines),
                "Forge n'est plus le moins cher pour": ", ".join(
                    f"×{r['facteur']:g} ({r['meilleure référence']})" for r in lost
                )
                or "aucun facteur essayé",
            }
        )
    return rows


# ====================================================================== report


def evaluate(
    config: DecisionConfig,
    scenario_path: str | Path,
    n_seeds: int,
    settings: dict | None = None,
    n_jobs: int = 1,
):
    """Returns the ``ReportEnvelope`` of one scenario."""
    from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit
    from forge.models.tabular import load_train_config

    started = time.perf_counter()
    scenario, costs = load_scenario(scenario_path), load_costs(config.costs)
    seeds = evaluation_seeds(config, n_seeds)
    check_seeds(settings["seeds"] if settings else config.tuning.seeds, seeds)
    models = fit_models(config.history, load_train_config(config.train_config))
    phases = history_phases(config.history)
    if settings is None:
        settings = tune(models, config, phases, costs, n_jobs)

    outcomes, reasons = {}, Counter()
    for policy in policies(models, phases, settings):
        results = run_closed_loop(policy, scenario, seeds, n_jobs=n_jobs)
        outcomes[policy.name] = [r.outcome for r in results]
        for result in results:
            reasons.update(result.reasons)

    sensitivity = sensitivity_table(outcomes, costs, config.sensitivity_multipliers)
    forge_parts = sum(o.parts for o in outcomes[FORGE])
    digest = hashlib.sha256(
        json.dumps([models.data_sha256, scenario.model_dump_json(), seeds]).encode()
    ).hexdigest()
    return ReportEnvelope(
        source=Source.SIM,
        data_sha256=digest,
        seed=seeds[0],
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={
            "scenario": scenario.name,
            "seeds": seeds,
            "history": config.history,
            "history_sha256": models.data_sha256,
            "model_version": models.version,
            "costs": costs.model_dump(),
            "tuning_scenario": settings["scenario"],
            "tuning_seeds": settings["seeds"],
            "tool_life": settings["tool_life"],
            "tool_life_inspect_all": settings["tool_life_inspect_all"],
            "spc_limit": settings["spc_limit"],
            "forge": settings["forge"],
            "forge_grid": config.forge_grid,
            "n_boot": config.n_boot,
            "bootstrap_blocks": "exécution (graine)",
            "note": GAINS,
        },
        partitions={
            "réglage": {"scénario": settings["scenario"], "graines": settings["seeds"]},
            "évaluation": {"scénario": scenario.name, "graines": seeds},
        },
        metrics={
            "table": comparison_table(outcomes, costs, config.n_boot, seeds[0]),
            "paired_table": paired_table(outcomes, costs, config.n_boot, seeds[0]),
            "sensitivity_table": sensitivity,
            "breakeven_table": breakeven(sensitivity),
            "reason_table": [
                {"raison": reason, "pour 1000 pièces": round(1000.0 * count / forge_parts, 2)}
                for reason, count in reasons.most_common()
            ],
            "tuning_table": settings["log"],
            "settings": {k: v for k, v in settings.items() if k != "log"},
            "runs": [o.to_dict() for runs in outcomes.values() for o in runs],
            "elapsed_seconds": time.perf_counter() - started,
        },
        limitations=[
            GAINS,
            "Évaluation sur vérité simulée (SIM) : la boucle fermée n'existe que dans le "
            "simulateur, dont les défauts ont la signature que le modèle apprend.",
            "Coûts hypothétiques, non réglés. La sensibilité change un coût à la fois et garde "
            "les politiques et leurs paramètres : ni Forge ni les références ne sont re-réglés.",
            "Capacité de contrôle illimitée et pièce isolée jusqu'à son résultat : ni la "
            "charge du poste de contrôle ni la logistique ne sont modélisées.",
            "Un arrêt avec appel du régleur ne répare rien dans le simulateur : seul le "
            "changement de plaquette qui l'accompagne agit. L'arrêt n'y a qu'un coût.",
            "Nombres aléatoires communs pour l'usure, les lots et le bruit de procédé ; le bruit "
            "de jauge dépend du nombre de mesures déjà faites, donc de la politique.",
            f"{len(seeds)} exécutions : intervalles bootstrap par exécution, indicatifs.",
            "Paramètres réglés sur un scénario sans dérive injectée, par descente par coordonnée "
            "(pas de recherche exhaustive) ; les références n'ont qu'un réglage chacune.",
            "p_nonconforming est un score de rang : son seuil est réglé, pas calculé à partir "
            "des coûts.",
        ],
    )


# ====================================================================== figure

COMPONENT_LABELS = {
    "escaped_nonconforming": "pièces non conformes livrées",
    "scrap": "rebuts",
    "inspection": "contrôles ajoutés",
    "tool_change": "plaquettes",
    "stop_per_min": "arrêts",
    "offset_correction": "corrections d'offset",
}
# Categorical slots 1-6 of the validated reference palette, in their fixed order.
COMPONENT_COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17")


def plot_costs(report, path: str | Path) -> Path:
    """Mean cost per 1000 parts of each policy, stacked by item, with the total's interval."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ink, muted, grid = "#191919", "#666666", "#e6e6e6"
    costs = Costs(**report.config["costs"])
    runs = [Outcome(**record) for record in report.metrics["runs"]]
    names = [row["politique"] for row in report.metrics["table"]]
    parts = {
        name: {
            item: float(
                np.mean(
                    [
                        1000.0 * cost_breakdown(o, costs)[item] / o.parts
                        for o in runs
                        if o.policy == name
                    ]
                )
            )
            for item, _ in COST_ITEMS
        }
        for name in names
    }
    figure, axes = plt.subplots(figsize=(10, 4.6), dpi=130)
    positions = np.arange(len(names))[::-1]
    left = np.zeros(len(names))
    for (item, _), color in zip(COST_ITEMS, COMPONENT_COLORS, strict=True):
        widths = np.array([parts[name][item] for name in names])
        axes.barh(
            positions,
            widths,
            left=left,
            height=0.62,
            color=color,
            edgecolor="white",
            linewidth=1.2,
            label=COMPONENT_LABELS[item],
        )
        left += widths
    limit = 0.0
    for position, row in zip(positions, report.metrics["table"], strict=True):
        low, high = (float(v) for v in row["IC 95 %"].strip("[]").split(";"))
        total = row["coût /1000 pièces"]
        axes.plot([low, high], [position, position], color=ink, linewidth=1.2)
        label = f"{total:,.0f}".replace(",", " ")
        axes.annotate(
            label,
            (max(high, total), position),
            xytext=(6, 0),
            textcoords="offset points",
            va="center",
            color=ink,
            fontsize=9,
        )
        limit = max(limit, high, total)
    axes.set_yticks(positions, names)
    axes.set_xlim(0, limit * 1.1)
    axes.set_xlabel("coût hypothétique pour 1000 pièces (EUR)", color=muted)
    axes.xaxis.grid(True, color=grid, linewidth=0.8)
    axes.set_axisbelow(True)
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(grid)
    axes.tick_params(colors=muted, length=0)
    for text in axes.get_yticklabels():
        text.set_color(ink)
    axes.legend(
        frameon=False, fontsize=8.5, ncols=3, loc="upper center", bbox_to_anchor=(0.45, -0.16)
    )
    figure.suptitle(
        f"SIM · scénario {report.config['scenario']} · {len(report.config['seeds'])} graines · "
        "gains simulés sous hypothèses de coûts",
        color=ink,
        fontsize=10,
        x=0.01,
        ha="left",
    )
    figure.tight_layout()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path)
    plt.close(figure)
    return path


# ====================================================================== CLI


def _cli_evaluate(args) -> int:
    from pydantic import ValidationError

    from forge.evaluation.reports import read_report, write_report

    started = time.perf_counter()
    try:
        config = load_decision_config(args.config)
        settings = None
        if args.params:
            earlier = read_report(args.params)
            settings = {**earlier.metrics["settings"], "log": earlier.metrics["tuning_table"]}
        report = evaluate(config, args.scenario, args.seeds, settings, n_jobs=args.jobs)
    except FileNotFoundError as error:
        print(
            f"{error}\nL'historique se génère avec `forge sim generate --scenario "
            "configs/scenarios/demo.yaml --out data/sim/demo` puis `forge ingest --raw "
            "data/sim/demo/raw --out data/sim/demo/curated`.",
            file=sys.stderr,
        )
        return 2
    except (ValueError, ValidationError) as error:
        print(str(error), file=sys.stderr)
        return 2
    write_report(report, args.out)
    figure = plot_costs(report, args.figure or Path(args.out).with_suffix(".png"))
    print(f"{args.out} {figure} ({time.perf_counter() - started:.0f} s)")
    return 0


def register(subparsers):
    parser = subparsers.add_parser("decide", help="décision sous coûts hypothétiques (SIM)")
    commands = parser.add_subparsers(dest="decide_command", metavar="<action>", required=True)
    run = commands.add_parser("evaluate", help="boucle fermée : réglage, comparaison, sensibilité")
    run.add_argument("--scenario", required=True, help="scénario YAML évalué")
    run.add_argument("--seeds", type=int, default=20, help="nombre de graines d'évaluation")
    run.add_argument("--out", required=True, help="rapport JSON (ReportEnvelope)")
    run.add_argument("--figure", help="figure PNG (défaut : à côté du rapport)")
    run.add_argument("--config", default="configs/train/decision.yaml")
    run.add_argument("--params", help="rapport précédent dont reprendre les paramètres réglés")
    run.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    run.set_defaults(func=_cli_evaluate)
