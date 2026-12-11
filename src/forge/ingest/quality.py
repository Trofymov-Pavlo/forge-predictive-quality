"""Data-quality report of an ingestion run: ``data_quality.json`` and ``.md``.

The JSON is a ``ReportEnvelope`` (provenance first); the Markdown is generated
from it, so every number it shows comes from the JSON.
"""

import hashlib
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from forge.contracts import ReportEnvelope, Source, collect_versions, current_git_commit

IDLE_GAP_MIN = 25.0  # idle longer than a pause inside a working day


def _raw_sha256(raw_files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name, sha in sorted(raw_files.items()):
        digest.update(f"{name}:{sha}\n".encode())
    return digest.hexdigest()


def _iso(ts) -> str:
    return pd.Timestamp(ts).isoformat()


def _machine_checks(cycles: pd.DataFrame, zone: ZoneInfo) -> dict:
    result = {}
    for machine, group in cycles.groupby("machine_id"):
        group = group.assign(no=group["cycle_id"].str.split("-").str[1].astype(int)).sort_values(
            "no"
        )
        duration = (group["end_ts"] - group["start_ts"]).dt.total_seconds()
        local_day = group["start_ts"].dt.tz_convert(zone).dt.date
        previous_end = group["end_ts"].shift()
        idle = (group["start_ts"] - previous_end).dt.total_seconds() / 60
        jumps = group["no"].diff()
        sequence_gaps = []
        for position in np.flatnonzero(jumps.to_numpy() > 1):
            before, after = group.iloc[position - 1], group.iloc[position]
            sequence_gaps.append(
                {
                    "after_cycle_id": before["cycle_id"],
                    "missing_counters": int(after["no"] - before["no"] - 1),
                    "from_utc": _iso(before["end_ts"]),
                    "to_utc": _iso(after["start_ts"]),
                }
            )
        same_day = local_day.eq(local_day.shift())
        long_idle = group[(idle > IDLE_GAP_MIN) & same_day & (jumps <= 1)]
        result[machine] = {
            "cycles": len(group),
            "first_counter": int(group["no"].iloc[0]),
            "last_counter": int(group["no"].iloc[-1]),
            "missing_counters": int(sum(g["missing_counters"] for g in sequence_gaps)),
            "sequence_gaps": sequence_gaps,
            "idle_gaps_over_25_min_same_day": [
                {"cycle_id": row.cycle_id, "start_utc": _iso(row.start_ts)}
                for row in long_idle.itertuples()
            ],
            "clock_anomalies": {
                "end_before_start": int((group["end_ts"] < group["start_ts"]).sum()),
                "start_not_increasing_with_counter": int(
                    (group["start_ts"].diff().dt.total_seconds() <= 0).sum()
                ),
                "overlap_with_previous_cycle": int((group["start_ts"] < previous_end).sum()),
                "duration_mismatch_over_1ms": int(
                    ((duration - group["cycle_time_s"]).abs() > 0.001).sum()
                ),
            },
        }
    return result


def _coverage(cycles: pd.DataFrame, measurements: pd.DataFrame, zone: ZoneInfo) -> dict:
    day = cycles["start_ts"].dt.tz_convert(zone).dt.strftime("%Y-%m-%d")
    measured = (
        cycles["cycle_id"].isin(set(measurements["cycle_id"])) if len(measurements) else False
    )
    table = (
        pd.DataFrame({"machine": cycles["machine_id"], "day": day, "measured": measured})
        .groupby(["machine", "day"])["measured"]
        .agg(["sum", "count"])
    )
    coverage: dict = {}
    for (machine, date), row in table.iterrows():
        coverage.setdefault(machine, {})[date] = {
            "cycles": int(row["count"]),
            "measured": int(row["sum"]),
            "fraction": round(float(row["sum"] / row["count"]), 4),
        }
    return coverage


def _delays(cycles: pd.DataFrame, measurements: pd.DataFrame) -> dict:
    if measurements.empty:
        return {"count": 0}
    end = measurements["cycle_id"].map(cycles.set_index("cycle_id")["end_ts"])
    minutes = (measurements["measured_ts"] - end).dt.total_seconds() / 60
    quantiles = np.percentile(minutes, [0, 5, 50, 95, 100])
    return {
        "count": int(minutes.size),
        "unit": "min",
        "min": round(float(quantiles[0]), 2),
        "p05": round(float(quantiles[1]), 2),
        "median": round(float(quantiles[2]), 2),
        "p95": round(float(quantiles[3]), 2),
        "max": round(float(quantiles[4]), 2),
        "negative": int((minutes < 0).sum()),
    }


def build_report(*, raw_files, mapping, tallies, cycles, measurements, events, zone, elapsed_s):
    sources = {t.source: t.as_dict() for t in tallies}
    rejected_total: dict[str, int] = {}
    for tally in tallies:
        for reason, count in tally.rejected.items():
            rejected_total[reason] = rejected_total.get(reason, 0) + count
    days = sorted(cycles["start_ts"].dt.tz_convert(zone).dt.strftime("%Y-%m-%d").unique())
    metrics = {
        "sources": sources,
        "rejected_by_reason": dict(sorted(rejected_total.items())),
        "rejected_identifiers": {
            t.source: {r: sorted(keys) for r, keys in sorted(t.rejected_keys.items())}
            for t in tallies
            if t.rejected_keys
        },
        "tables": {
            "cycles": len(cycles),
            "measurements": len(measurements),
            "measurements_gauge_rejected": int((measurements["gauge_status"] == "rejected").sum())
            if len(measurements)
            else 0,
            "events": len(events),
            "signal_status": {
                k: int(v) for k, v in cycles["signal_status"].value_counts().sort_index().items()
            },
        },
        "machines": _machine_checks(cycles, zone),
        "measurement_coverage": _coverage(cycles, measurements, zone),
        "measurement_delay": _delays(cycles, measurements),
        "elapsed_s": round(elapsed_s, 3),
    }
    return ReportEnvelope(
        source=Source.SIM,
        data_sha256=_raw_sha256(raw_files),
        seed=None,
        git_commit=current_git_commit(),
        versions=collect_versions(),
        config={"mapping": mapping.model_dump(mode="json"), "raw_files": raw_files},
        partitions={
            "local_days": days,
            "first_cycle_utc": _iso(cycles["start_ts"].min()),
            "last_cycle_utc": _iso(cycles["end_ts"].max()),
        },
        metrics=metrics,
        limitations=[
            "Données simulées (source SIM) : les défauts bruts sont injectés par le simulateur.",
            "Un cycle absent du journal machine (trou ou ligne tronquée) n'est pas reconstruit ; "
            "ses signaux et ses mesures sont rejetés avec un code raison.",
            "Seule une saturation ou un signal figé est détecté ; un capteur dérivant ne l'est pas ici.",
        ],
    )


def write_markdown(report: ReportEnvelope, path: Path):
    m = report.metrics
    lines = [
        "# Rapport qualité des données ingérées",
        "",
        f"Source : **{report.source.value}** · données `{report.data_sha256[:12]}` · commit "
        f"`{(report.git_commit or 'inconnu')[:12]}` · généré par `forge ingest`, depuis `data_quality.json`.",
        "",
        f"Jours locaux : {', '.join(report.partitions['local_days'])}.",
        "",
        "## Lignes par source",
        "",
        "| Source | Lues | Gardées | Doublons exacts supprimés | Rejets |",
        "|---|---:|---:|---:|---|",
    ]
    for source, stats in m["sources"].items():
        rejects = ", ".join(f"{k} : {v}" for k, v in stats["rejected"].items()) or "—"
        lines.append(
            f"| {source} | {stats['read']} | {stats['kept']} | {stats['duplicates_removed']} | {rejects} |"
        )
    lines += ["", "## Rejets par raison", "", "| Raison | Nombre |", "|---|---:|"]
    lines += [f"| `{k}` | {v} |" for k, v in m["rejected_by_reason"].items()] or ["| — | 0 |"]
    tables = m["tables"]
    status = ", ".join(f"{k} : {v}" for k, v in tables["signal_status"].items())
    lines += [
        "",
        "## Tables curated",
        "",
        f"- cycles : {tables['cycles']} ; statut des signaux : {status}",
        f"- mesures : {tables['measurements']} (dont {tables['measurements_gauge_rejected']} rejetées par la jauge, "
        "conservées et marquées)",
        f"- événements : {tables['events']}",
        "",
        "## Machines : trous et horloge",
        "",
        "| Machine | Cycles | Compteurs manquants | Trous de séquence | Arrêts > 25 min dans la journée | "
        "Anomalies d'horloge |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for machine, stats in m["machines"].items():
        clock = ", ".join(f"{k} : {v}" for k, v in stats["clock_anomalies"].items())
        lines.append(
            f"| {machine} | {stats['cycles']} | {stats['missing_counters']} | {len(stats['sequence_gaps'])} | "
            f"{len(stats['idle_gaps_over_25_min_same_day'])} | {clock} |"
        )
    delay = m["measurement_delay"]
    if delay.get("count"):
        lines += [
            "",
            "## Délai de mesure (disponibilité − fin de cycle)",
            "",
            f"{delay['count']} mesures : min {delay['min']} min, p5 {delay['p05']}, médiane {delay['median']}, "
            f"p95 {delay['p95']}, max {delay['max']} ; délais négatifs : {delay['negative']}.",
        ]
    lines += ["", "## Couverture de mesure par machine et par jour", ""]
    machines = sorted(m["measurement_coverage"])
    lines += ["| Jour | " + " | ".join(machines) + " |", "|---|" + "---:|" * len(machines)]
    for day in report.partitions["local_days"]:
        cells = []
        for machine in machines:
            cell = m["measurement_coverage"][machine].get(day)
            cells.append(f"{cell['measured']}/{cell['cycles']}" if cell else "—")
        lines.append(f"| {day} | " + " | ".join(cells) + " |")
    lines += ["", "## Limites", ""] + [f"- {item}" for item in report.limitations]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
